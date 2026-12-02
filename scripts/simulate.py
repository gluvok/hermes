"""simulate.py — Runs whole weighment cycles without hardware and checks the LED and the cloud entry.

    uv run python scripts/simulate.py              every scenario, sped up
    uv run python scripts/simulate.py offline-queue -v
    uv run python scripts/simulate.py --realtime   production timings (10 s stability, 4 s / 8 s back-off)

The scale, cameras, Argus and the Janus cloud are replaced by one local HTTP server and a weight
feeder. Everything between them is the real code: UART packet parser, stability machine, session,
upload client, outbox and LED controller. Each scenario runs in its own process, because
HERMES_OFFLINE_QUEUE and BASE_URL are read once, when the config is built.
"""
from __future__ import annotations

import argparse
import email
import email.policy
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest.mock import patch

from loguru import logger

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLATE = "MH12AB1234"
TRUCK_KG = 26500


@dataclass(frozen=True)
class Scenario:
    summary: str
    queue: bool  # HERMES_OFFLINE_QUEUE
    leds: tuple[str, ...]  # every colour the LED shows, in order
    entries: tuple[str | None, ...]  # vehicle_number of each entry the cloud accepts (None: field omitted)
    lost: int = 0  # weighments counted in cloud.unsent_weighments


SCENARIOS = {
    "online": Scenario(
        "Truck weighed, plate read, upload accepted", False, ("GREEN", "RED", "BLUE", "GREEN"), (PLATE,)
    ),
    "no-plate": Scenario(
        "Argus reads no plate: the entry is sent with vehicle_number null (field omitted)",
        False, ("GREEN", "RED", "BLUE", "GREEN"), (None,),
    ),
    "server-down": Scenario(
        "Cloud answers 503, queue off: retries run out and the weighment is lost",
        False, ("GREEN", "RED", "MAGENTA", "GREEN"), (), lost=1,
    ),
    "server-down-queue": Scenario(
        "Cloud answers 503, queue on: queued, the truck is released, sent once the cloud is back",
        True, ("GREEN", "RED", "MAGENTA", "BLUE", "CYAN", "GREEN"), (PLATE,),
    ),
    "offline": Scenario(
        "Wi-Fi down, queue off: weighing is blocked", False, ("GREEN", "YELLOW", "GREEN"), ()
    ),
    "offline-queue": Scenario(
        "Wi-Fi down, queue on: weighed offline, queued, sent when Wi-Fi returns",
        True, ("GREEN", "YELLOW", "RED", "BLUE", "YELLOW", "CYAN", "GREEN"), (PLATE,),
    ),
}


@dataclass
class World:
    """The simulated surroundings: what the cloud and Argus answer, and what the cloud received."""

    cloud_up: bool = True
    plate: str | None = PLATE
    entries: list[dict[str, object]] = field(default_factory=list)
    jpeg: bytes = b""


def _serve(world: World) -> str:
    """Starts the stand-in for the cameras, Argus and the Janus cloud; returns its base URL."""

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # a camera snapshot
            self._reply(200, world.jpeg, "image/jpeg")

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path == "/recognize":  # Argus: no plate means an empty result list
                results = [{"plate": world.plate, "vehicle_box": [40, 30, 280, 210]}] if world.plate else []
                self._reply(200, json.dumps({"results": results, "human_count": 0}).encode())
                return
            time.sleep(0.1)  # a little latency, like the real cloud
            if not world.cloud_up:
                self._reply(503, b'{"error":"down"}')
                return
            head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
            message = email.message_from_bytes(head + body, policy=email.policy.HTTP)
            parts = list(message.iter_parts())
            form = {p.get_param("name", header="content-disposition"): p for p in parts if not p.get_filename()}
            world.entries.append({
                "vehicle_number": form["vehicle_number"].get_content() if "vehicle_number" in form else None,
                "weight": form["weight"].get_content(),
                "images": [p.get_filename() for p in parts if p.get_filename() and p.get_param("name", header="content-disposition") == "images"],
                "idempotency_key": self.headers.get("Idempotency-Key"),
            })
            self._reply(201, json.dumps({"data": {"entry_id": len(world.entries)}}).encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def _configure_hermes(base: str, world: World, realtime: bool) -> None:
    """Points Hermes at the stand-in services and, unless realtime, shortens its timings."""
    from PIL import Image

    from src.config import client_config, config, constants
    from src.config.runtime import RuntimeConfig
    from src.core.outbox import drain, store
    from src.core.session import anpr_sampling, manager
    from src.integrations.janus import client

    buf = io.BytesIO()
    Image.effect_noise((320, 240), 64).convert("RGB").save(buf, "JPEG")
    world.jpeg = buf.getvalue()

    # Keep the simulation out of data/hermes.db.
    db = os.path.join(tempfile.mkdtemp(prefix="hermes-sim-"), "hermes.db")
    config.runtime = RuntimeConfig(db)
    patch.object(store, "get_config_db_path", lambda _override=None: db).start()
    client_config.ANPR_SERVER_URL = f"{base}/recognize"
    client_config.ANPR_CAMERA_URLS = [f"{base}/cam/anpr_1.jpg"]
    client_config.AUXILIARY_CAMERA_URLS = [f"{base}/cam/aux_1.jpg"]
    if realtime:
        return
    client_config.STABILITY_DURATION = 1.0
    manager.POST_STABILITY_DURATION = 0.5
    anpr_sampling.POST_STABILITY_DURATION = 0.5
    anpr_sampling.ANPR_CAPTURE_INTERVAL = 0.2
    constants.LED_CLOUD_SUCCESS_DURATION = 1.0
    drain.OUTBOX_DRAIN_INTERVAL_S = 0.5
    client._RETRY = client._RETRY.new(backoff_factor=0.1)


class LedRecorder:
    """Stands in for the GPIO driver and keeps every colour change with its time."""

    def __init__(self) -> None:
        self.start = time.monotonic()
        self.changes: list[tuple[float, str]] = []

    def set_rgb(self, red: int, green: int, blue: int) -> None:
        from src.devices.led import LEDColor

        name = LEDColor((red, green, blue)).name
        if not self.changes or self.changes[-1][1] != name:
            self.changes.append((time.monotonic() - self.start, name))
            print(f"  {self.changes[-1][0]:6.1f}s  LED {name}", flush=True)

    def close(self) -> None:
        pass


def _led_recorder() -> Any:
    """A LedRecorder the controller accepts as its driver. Built late: Hermes is imported only after the env is set."""
    from src.devices.led import LEDHardwareDriver

    class Recorder(LedRecorder, LEDHardwareDriver):  # LedRecorder.__init__ wins, so no GPIO pin is opened
        pass

    return Recorder()


@dataclass
class Sim:
    """What a scenario drives (the weight, the network, the cloud) and what it waits on."""

    world: World
    leds: LedRecorder
    realtime: bool
    weight: int = 0

    def start_feeder(self) -> None:
        """The indicator streams a packet every 50 ms, through the real parser."""
        from src.devices.scale import handle_scale_char

        def feed() -> None:
            while True:
                handle_scale_char(f"{self.weight:05d}MN\r")
                time.sleep(0.05)

        threading.Thread(target=feed, daemon=True).start()

    def wait(self, what: str, done: Callable[[], bool]) -> None:
        deadline = time.monotonic() + (120 if self.realtime else 20)
        while not done():
            if time.monotonic() > deadline:
                raise TimeoutError(f"timed out waiting for {what}")
            time.sleep(0.02)

    def led(self, colour: str) -> None:
        self.wait(f"LED {colour}", lambda: self.leds.changes[-1][1] == colour)

    def step(self, text: str) -> None:
        print(f"  {time.monotonic() - self.leds.start:6.1f}s  {text}", flush=True)

    def network(self, online: bool) -> None:
        from src.devices.wifi.watchdog import notify_network_status

        notify_network_status(online)


def _play_online(sim: Sim) -> None:
    sim.step(f"truck drives on: {TRUCK_KG} kg")
    sim.weight = TRUCK_KG
    sim.led("BLUE")
    sim.step("truck leaves")
    sim.weight = 0
    sim.led("GREEN")


def _play_no_plate(sim: Sim) -> None:
    sim.world.plate = None
    _play_online(sim)


def _play_server_down(sim: Sim) -> None:
    from src.core.telemetry import get_unsent_weighment_count

    sim.world.cloud_up = False
    sim.step(f"cloud goes down; truck drives on: {TRUCK_KG} kg")
    sim.weight = TRUCK_KG
    sim.led("MAGENTA")
    sim.wait("the retries to run out", lambda: get_unsent_weighment_count() == 1)
    sim.step("retries used up, weighment lost; truck leaves")
    sim.weight = 0
    sim.led("GREEN")


def _play_server_down_queue(sim: Sim) -> None:
    sim.world.cloud_up = False
    sim.step(f"cloud goes down; truck drives on: {TRUCK_KG} kg")
    sim.weight = TRUCK_KG
    sim.led("MAGENTA")
    sim.led("BLUE")
    sim.step("queued, truck released; truck leaves")
    sim.weight = 0
    sim.led("CYAN")
    sim.step("cloud comes back")
    sim.world.cloud_up = True
    sim.led("GREEN")


def _play_offline(sim: Sim) -> None:
    sim.step("Wi-Fi drops")
    sim.network(False)
    sim.led("YELLOW")
    sim.step(f"truck drives on: {TRUCK_KG} kg (ignored)")
    sim.weight = TRUCK_KG
    time.sleep(20 if sim.realtime else 3)
    sim.weight = 0
    sim.step("truck leaves; Wi-Fi returns")
    sim.network(True)
    sim.led("GREEN")


def _play_offline_queue(sim: Sim) -> None:
    sim.step("Wi-Fi drops")
    sim.network(False)
    sim.led("YELLOW")
    sim.step(f"truck drives on: {TRUCK_KG} kg")
    sim.weight = TRUCK_KG
    sim.led("BLUE")
    sim.step("queued, truck released; truck leaves")
    sim.weight = 0
    sim.led("YELLOW")
    sim.step("Wi-Fi returns")
    sim.network(True)
    sim.led("GREEN")


PLAYS: dict[str, Callable[[Sim], None]] = {
    "online": _play_online,
    "no-plate": _play_no_plate,
    "server-down": _play_server_down,
    "server-down-queue": _play_server_down_queue,
    "offline": _play_offline,
    "offline-queue": _play_offline_queue,
}


def _check_result(scenario: Scenario, sim: Sim) -> bool:
    from src.core.telemetry import get_unsent_weighment_count

    for entry in sim.world.entries:
        print(f"          cloud received {entry}")
    got = (
        tuple(colour for _, colour in sim.leds.changes),
        tuple(e["vehicle_number"] for e in sim.world.entries),
        get_unsent_weighment_count(),
    )
    want = (scenario.leds, scenario.entries, scenario.lost)
    if got != want:
        print(f"  FAIL  expected (LEDs, entries, lost) {want}\n        got                        {got}")
        return False
    print("  PASS")
    return True


def _run(name: str, realtime: bool) -> bool:
    """Plays one scenario in this process. The environment must be set before Hermes is imported."""
    scenario = SCENARIOS[name]
    world = World()
    base = _serve(world)
    os.environ.update(
        BASE_URL=base, DEVICE_KEY="simulator-device-key", HERMES_OFFLINE_QUEUE="1" if scenario.queue else "0",
        SUPERADMIN_PASS="simulator", HERMES_HOTSPOT_PASS="simulator",
    )
    sys.path.insert(0, REPO)  # import Hermes only now: it reads the environment at import
    _configure_hermes(base, world, realtime)

    from src.core import outbox
    from src.core.telemetry import get_outbox_pending
    from src.devices import led_controller

    leds = _led_recorder()
    sim = Sim(world, leds, realtime)
    led_controller.driver = leds
    led_controller.set_idle()
    if scenario.queue:
        outbox.start_outbox_drain()
    sim.start_feeder()

    try:
        PLAYS[name](sim)
        sim.wait("the queue to empty", lambda: get_outbox_pending() == 0)
    except TimeoutError as exc:
        print(f"  FAIL  {exc}")
        return False
    return _check_result(scenario, sim)


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate weighment cycles without hardware.")
    parser.add_argument("scenarios", nargs="*", metavar="scenario", help=f"default: all of {', '.join(SCENARIOS)}")
    parser.add_argument("--realtime", action="store_true", help="use production timings instead of sped-up ones")
    parser.add_argument("-v", "--verbose", action="store_true", help="show Hermes's own log")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.child:
        logger.remove()
        logger.add(sys.stderr, level="INFO" if args.verbose else "CRITICAL", format="          {message}")
        return 0 if _run(args.child, args.realtime) else 1

    if unknown := [s for s in args.scenarios if s not in SCENARIOS]:
        parser.error(f"unknown scenario: {', '.join(unknown)}")
    failed = []
    for name in args.scenarios or SCENARIOS:
        print(f"\n{name}: {SCENARIOS[name].summary} (HERMES_OFFLINE_QUEUE={'1' if SCENARIOS[name].queue else 'off'})", flush=True)
        flags = [f for f, on in (("--realtime", args.realtime), ("--verbose", args.verbose)) if on]
        if subprocess.run([sys.executable, __file__, "--child", name, *flags], check=False).returncode != 0:
            failed.append(name)
    print(f"\n{len(failed)} failed: {', '.join(failed)}" if failed else "\nAll scenarios passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
