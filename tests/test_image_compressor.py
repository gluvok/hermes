import io
import unittest

from PIL import Image, ImageDraw

from src.config.constants import ANPR_CAPTURE_INTERVAL, POST_STABILITY_DURATION
from src.core.session import WeighbridgeSessionManager
from src.core.stability import ScaleStabilityMachine, ScaleState
from src.services.image_compressor import compress_image_bytes, crop_image_bytes


def _jpeg(size: tuple[int, int], text: str = "") -> bytes:
    """Q100 JPEG of a black frame with optional white text (stand-in for a camera snapshot)."""
    img = Image.new("RGB", size, (128, 128, 128) if not text else (0, 0, 0))
    if text:
        ImageDraw.Draw(img).text((size[0] // 8, size[1] // 2), text, fill=(255, 255, 255), font_size=size[1] // 10)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=100)
    return buf.getvalue()


class TestImageCompressor(unittest.TestCase):
    def test_compress_none_or_empty(self):
        self.assertIsNone(compress_image_bytes(None))
        self.assertIsNone(compress_image_bytes(b""))

    def test_compress_corrupt_bytes_returns_original(self):
        corrupt = b"not_an_image_stream"
        res = compress_image_bytes(corrupt)
        self.assertEqual(res, corrupt)

    def test_compress_4k_image_downscaled_to_1920(self):
        raw_bytes = _jpeg((3840, 2160), "RJ45CX3690")

        compressed = compress_image_bytes(raw_bytes, max_dim=1920, quality=85)
        self.assertIsNotNone(compressed)
        assert compressed is not None

        self.assertEqual(Image.open(io.BytesIO(compressed)).size, (1920, 1080))
        self.assertLess(len(compressed), len(raw_bytes))

    def test_compress_1080p_image_dimensions_preserved(self):
        raw_bytes = _jpeg((1920, 1080), "PLATE")

        compressed = compress_image_bytes(raw_bytes, max_dim=1920, quality=85)
        self.assertIsNotNone(compressed)
        assert compressed is not None

        self.assertEqual(Image.open(io.BytesIO(compressed)).size, (1920, 1080))

    def test_compress_always_runs_for_small_image(self):
        raw_bytes = _jpeg((200, 200))

        # Should still run compression with quality=75 and produce smaller payload
        compressed = compress_image_bytes(raw_bytes, quality=75)
        self.assertIsNotNone(compressed)
        assert compressed is not None
        self.assertLess(len(compressed), len(raw_bytes))

    def test_compress_applies_exif_orientation(self):
        img = Image.new("RGB", (400, 200), (10, 20, 30))
        exif = Image.Exif()
        exif[0x0112] = 6  # Orientation: rotate 90 CW -> displayed as 200x400
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=95, exif=exif.tobytes())
        compressed = compress_image_bytes(buf.getvalue())
        assert compressed is not None
        self.assertEqual(Image.open(io.BytesIO(compressed)).size, (200, 400))


def _split_jpeg(size: tuple[int, int] = (200, 100), exif: bytes | None = None) -> bytes:
    """Left half red, right half blue, so a crop can be checked by position as well as size."""
    img = Image.new("RGB", size, (255, 0, 0))
    ImageDraw.Draw(img).rectangle((size[0] // 2, 0, size[0], size[1]), fill=(0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95, **({"exif": exif} if exif else {}))
    return buf.getvalue()


class TestCropImageBytes(unittest.TestCase):
    def test_crop_to_box_keeps_only_that_region(self):
        cropped = crop_image_bytes(_split_jpeg(), [120, 10, 180, 70])
        assert cropped is not None

        out = Image.open(io.BytesIO(cropped))
        self.assertEqual(out.size, (60, 60))
        pixel = out.convert("RGB").getpixel((30, 30))
        assert isinstance(pixel, tuple)
        r, _g, b = pixel
        self.assertGreater(b, 200)  # right half of the source is blue
        self.assertLess(r, 60)

    def test_crop_rounds_float_coordinates(self):
        cropped = crop_image_bytes(_split_jpeg(), (10.4, 20.6, 110.4, 80.6))
        assert cropped is not None
        self.assertEqual(Image.open(io.BytesIO(cropped)).size, (100, 60))

    def test_crop_clamps_out_of_bounds_box_to_the_image(self):
        cropped = crop_image_bytes(_split_jpeg(), [-50, -25, 250, 80])
        assert cropped is not None
        self.assertEqual(Image.open(io.BytesIO(cropped)).size, (200, 80))

    def test_crop_none_or_empty_image_returns_unchanged(self):
        self.assertIsNone(crop_image_bytes(None, [0, 0, 10, 10]))
        self.assertEqual(crop_image_bytes(b"", [0, 0, 10, 10]), b"")

    def test_crop_corrupt_image_returns_unchanged(self):
        corrupt = b"not_an_image"
        self.assertEqual(crop_image_bytes(corrupt, [0, 0, 10, 10]), corrupt)

    def test_crop_missing_or_invalid_box_returns_original_bytes(self):
        raw = _split_jpeg()
        invalid_boxes: list = [
            None,
            [10, 20, 30],
            [10, 20, 30, 40, 50],
            [float("nan"), 0, 50, 50],
            [0, float("inf"), 50, 50],
            [0, 0, float("-inf"), 50],
            ["0", "0", "50", "50"],
            [True, 0, 50, 50],
            "1234",
        ]
        for box in invalid_boxes:
            with self.subTest(box=box):
                self.assertEqual(crop_image_bytes(raw, box), raw)

    def test_crop_degenerate_or_outside_box_returns_original_bytes(self):
        raw = _split_jpeg()
        degenerate_boxes = [
            [50, 10, 50, 60],
            [80, 10, 20, 60],
            [10, 50, 60, 50],
            [10, 80, 60, 20],
            [250, 10, 300, 50],
            [-50, -50, -10, -10],
        ]
        for box in degenerate_boxes:
            with self.subTest(box=box):
                self.assertEqual(crop_image_bytes(raw, box), raw)

    def test_crop_uses_raw_pixel_coordinates_not_exif_orientation(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # displayed rotated; Argus boxes are still in the raw 400x200 space
        raw = _split_jpeg((400, 200), exif=exif.tobytes())

        cropped = crop_image_bytes(raw, [0, 0, 400, 200])
        assert cropped is not None
        self.assertEqual(Image.open(io.BytesIO(cropped)).size, (400, 200))


class TestMidStabilityAndShortPostStability(unittest.TestCase):
    def setUp(self):
        self.sm = WeighbridgeSessionManager()
        self.machine = ScaleStabilityMachine()

    def tearDown(self):
        self.sm.reset_session()
        self.machine.reset()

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
