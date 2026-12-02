"""controller.py — RGB LED State Machine Controller."""

from __future__ import annotations

import logging
import threading
import time

from src.config import config
from src.devices.led.colors import LEDColor
from src.devices.led.driver import LEDHardwareDriver

logger = logging.getLogger(__name__)


class RGBLedController:
    """Shows the highest-ranking state: Magenta (cloud not answering, upload retrying or lost)
    > Red (weighing) > Blue (weighment recorded) > Yellow (offline)
    > Cyan (queued weighments waiting to be sent) > Green (ready)."""

    def __init__(self, driver: LEDHardwareDriver | None = None) -> None:
        self.driver = driver or LEDHardwareDriver()
        self._current_color = LEDColor.OFF
        self._is_active_session = False
        self._is_retrying = False
        self._is_online = True
        self._has_pending = False
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    @property
    def current_color(self) -> LEDColor:
        return self._current_color

    @property
    def is_online(self) -> bool:
        return self._is_online

    def _apply_color(self, color: LEDColor) -> None:
        self._current_color = color
        self.driver.set_rgb(*color.value)

    def _refresh(self) -> None:
        if self._is_retrying:
            color = LEDColor.MAGENTA
        elif self._is_active_session:
            color = LEDColor.RED
        elif self._timer is not None:
            color = LEDColor.BLUE
        elif not self._is_online:
            color = LEDColor.YELLOW
        elif self._has_pending:
            color = LEDColor.CYAN
        else:
            color = LEDColor.GREEN
        self._apply_color(color)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def startup_test(self, delay: float = 1.0) -> None:
        """Cycles Green -> Red -> Blue (delay seconds each), then resets to idle."""
        logger.info(f"[LED] Starting hardware sequence: Green -> Red -> Blue ({delay}s each)...")
        for color in (LEDColor.GREEN, LEDColor.RED, LEDColor.BLUE):
            with self._lock:
                self._apply_color(color)
            time.sleep(delay)
        self.set_idle()

    def set_idle(self) -> None:
        """Ends the Red state when scale returns to zero; a running Blue pulse finishes first."""
        with self._lock:
            self._is_active_session = False
            self._is_retrying = False
            self._refresh()

    def set_network_status(self, is_online: bool) -> None:
        """Updates network status. When offline, turns Yellow immediately (unless weighing continues offline)."""
        with self._lock:
            self._is_online = is_online
            if not is_online:
                self._is_retrying = False  # yellow (or the offline session's red) explains it better
            if not is_online and not (config.offline_queue_enabled and self._is_active_session):
                self._is_active_session = False
                self._cancel_timer()
            self._refresh()

    def set_pending(self, has_pending: bool) -> None:
        """Cyan while the outbox holds weighments the cloud has not accepted yet."""
        with self._lock:
            self._has_pending = has_pending
            self._refresh()

    def set_active(self) -> None:
        """Sets LED to Red when vehicle weight detected (only when online, or when queueing offline)."""
        with self._lock:
            self._is_active_session = self._is_online or config.offline_queue_enabled
            self._is_retrying = False
            if self._is_active_session:
                self._cancel_timer()
            self._refresh()

    def set_upload_retrying(self) -> None:
        """Magenta: the cloud did not answer and the upload is being retried.

        Stays until the weighment is recorded (Blue) or, if it is lost, until the truck leaves.
        """
        with self._lock:
            if self._is_online:
                self._is_retrying = True
                self._refresh()

    def trigger_recorded(self, duration: float = 10.0) -> None:
        """Turns LED Blue for duration (seconds): the weighment is uploaded, or safely queued."""
        with self._lock:
            self._is_active_session = False
            self._is_retrying = False
            self._cancel_timer()
            timer = threading.Timer(duration, lambda: self._on_success_timeout(timer))
            timer.daemon = True
            self._timer = timer
            timer.start()
            self._refresh()

    def _on_success_timeout(self, timer: threading.Timer) -> None:
        with self._lock:
            if self._timer is not timer:  # a newer Blue pulse replaced this one while it waited for the lock
                return
            self._timer = None
            self._refresh()

    def cleanup(self) -> None:
        """Cancels timers and turns off LED."""
        with self._lock:
            self._cancel_timer()
            self._apply_color(LEDColor.OFF)
        self.driver.close()
