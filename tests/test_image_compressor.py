import io
import unittest

from PIL import Image, ImageDraw

from src.config.constants import ANPR_CAPTURE_INTERVAL, POST_STABILITY_DURATION
from src.core.session import WeighbridgeSessionManager
from src.core.stability import ScaleStabilityMachine, ScaleState
from src.services.image_compressor import crop_box, crop_jpeg

W, H = 2560, 1440


def _split_png(size: tuple[int, int] = (200, 100)) -> bytes:
    """Lossless frame, left half red, right half blue, so a crop can be checked by position as well as size."""
    img = Image.new("RGB", size, (255, 0, 0))
    ImageDraw.Draw(img).rectangle((size[0] // 2, 0, size[0], size[1]), fill=(0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _rgb(img: Image.Image, xy: tuple[int, int]) -> tuple[int, int, int]:
    pixel = img.convert("RGB").getpixel(xy)
    assert isinstance(pixel, tuple)
    return pixel[0], pixel[1], pixel[2]


class TestCropBox(unittest.TestCase):
    def assertSixteenByNine(self, region):
        x1, y1, x2, y2 = region
        self.assertEqual((x2 - x1) * 9, (y2 - y1) * 16)

    def test_tall_box_takes_its_height_centred(self):
        region = crop_box((1000, 200, 1200, 1000), 0, W, H)
        self.assertEqual(region, (388, 199, 1812, 1000))
        self.assertSixteenByNine(region)

    def test_wide_box_takes_its_width_centred(self):
        self.assertEqual(crop_box((800, 600, 1600, 800), 0, W, H), (800, 475, 1600, 925))

    def test_padding_is_added_on_every_side_before_the_ratio(self):
        region = crop_box((800, 600, 1600, 800), 80, W, H)
        self.assertEqual(region, (720, 430, 1680, 970))
        self.assertSixteenByNine(region)

    def test_region_shifts_to_stay_inside_the_frame(self):
        region = crop_box((0, 0, 100, 450), 0, W, H)
        self.assertEqual(region, (0, 0, 800, 450))

    def test_region_larger_than_frame_spills_past_it_instead_of_cutting(self):
        x1, y1, x2, y2 = crop_box((100, 100, 2500, 1300), 100, W, H)
        self.assertEqual((x2 - x1, y2 - y1), (2608, 1467))
        self.assertLessEqual(x1, 100)
        self.assertGreaterEqual(x2, 2500)
        self.assertLess(y1, 0)
        self.assertGreaterEqual(y2, H)

    def test_no_box_or_degenerate_box_gives_largest_centred_16_9(self):
        for box in (None, (50, 10, 50, 60), (3000, 10, 3100, 50)):
            with self.subTest(box=box):
                self.assertEqual(crop_box(box, 200, W, H), (0, 0, W, H))

    def test_no_box_on_a_4_3_frame_is_a_centred_band(self):
        self.assertEqual(crop_box(None, 0, 1600, 1200), (0, 150, 1600, 1050))


class TestCropJpeg(unittest.TestCase):
    def test_crop_is_16_9_jpeg_of_the_boxed_region(self):
        out = crop_jpeg(_split_png(), (120, 10, 180, 70))
        assert out is not None
        self.assertEqual(out[:2], b"\xff\xd8")
        img = Image.open(io.BytesIO(out))
        self.assertEqual(img.size, (112, 63))
        r, _g, b = _rgb(img, (60, 30))
        self.assertGreater(b, 200)  # right half of the source is blue
        self.assertLess(r, 60)

    def test_full_resolution_is_kept(self):
        out = crop_jpeg(_split_png((W, H)), (1000, 200, 1200, 1000))
        assert out is not None
        self.assertEqual(Image.open(io.BytesIO(out)).size, (1424, 801))

    def test_region_past_the_frame_is_filled_black(self):
        out = crop_jpeg(_split_png((200, 100)), (0, 0, 200, 100))
        assert out is not None
        img = Image.open(io.BytesIO(out))
        self.assertEqual(img.size, (208, 117))
        self.assertLess(max(_rgb(img, (104, 2))), 30)  # above the frame
        self.assertGreater(_rgb(img, (30, 58))[0], 200)  # frame itself, left half red

    def test_no_box_gives_largest_centred_16_9(self):
        out = crop_jpeg(_split_png((W, H)))
        assert out is not None
        self.assertEqual(Image.open(io.BytesIO(out)).size, (W, H))

    def test_none_empty_or_corrupt_input_returned_unchanged(self):
        self.assertIsNone(crop_jpeg(None))
        self.assertEqual(crop_jpeg(b""), b"")
        self.assertEqual(crop_jpeg(b"not_an_image", (0, 0, 10, 10)), b"not_an_image")

    def test_crop_uses_raw_pixel_coordinates_not_exif_orientation(self):
        img = Image.new("RGB", (400, 200), (10, 20, 30))
        exif = Image.Exif()
        exif[0x0112] = 6  # displayed rotated; Argus boxes are still in the raw 400x200 space
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=95, exif=exif.tobytes())
        out = crop_jpeg(buf.getvalue(), (0, 0, 400, 200))
        assert out is not None
        self.assertEqual(Image.open(io.BytesIO(out)).size, (400, 225))


class TestMidStabilityAndShortPostStability(unittest.TestCase):
    def setUp(self):
        self.sm = WeighbridgeSessionManager()
        self.machine = ScaleStabilityMachine()

    def tearDown(self):
        self.sm.reset_session()

    def test_post_stability_duration_is_5_seconds(self):
        self.assertEqual(POST_STABILITY_DURATION, 5.0)

    def test_anpr_capture_interval_is_1_second(self):
        self.assertEqual(ANPR_CAPTURE_INTERVAL, 1.0)

    def test_mid_stability_triggers_at_half_duration(self):
        self.machine.state = ScaleState.SCALE_STABILIZING
        self.machine._current_stable_candidate = 25000.0
        self.machine._candidate_start_time = 1000.0
        self.machine._mid_stability_triggered = False

        # At t = 1004.0 (elapsed = 4.0s < 5.0s halfway): should not trigger
        self.machine._evaluate_stability_window(25000.5, 1004.0)
        self.assertFalse(self.machine._mid_stability_triggered)
        self.assertEqual(self.machine.state, ScaleState.SCALE_STABILIZING)

        # At t = 1005.1 (elapsed = 5.1s >= 5.0s halfway): should trigger
        self.machine._evaluate_stability_window(25000.5, 1005.1)
        self.assertTrue(self.machine._mid_stability_triggered)
        self.assertEqual(self.machine.state, ScaleState.SCALE_STABILIZING)

        # At t = 1010.1 (elapsed = 10.1s >= 10.0s stability confirmed): stable recorded
        self.machine._evaluate_stability_window(25000.5, 1010.1)
        self.assertEqual(self.machine.state, ScaleState.SCALE_STABLE_RECORDED)

    def test_weight_shift_resets_mid_stability_trigger(self):
        self.machine.state = ScaleState.SCALE_STABILIZING
        self.machine._current_stable_candidate = 25000.0
        self.machine._candidate_start_time = 1000.0
        self.machine._mid_stability_triggered = True

        # Weight shifts by 50 kg (> 2.0 kg tolerance)
        self.machine._evaluate_stability_window(25050.0, 1007.0)
        self.assertFalse(self.machine._mid_stability_triggered)
        self.assertEqual(self.machine._current_stable_candidate, 25050.0)
