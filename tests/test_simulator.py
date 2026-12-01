"""test_simulator.py — Every simulated weighment cycle shows the expected LEDs and cloud entries."""
from __future__ import annotations

import subprocess
import sys


def test_all_simulated_weighment_cycles_pass() -> None:
    run = subprocess.run(
        [sys.executable, "scripts/simulate.py"], check=False, capture_output=True, text=True, timeout=180
    )
    assert run.returncode == 0, run.stdout + run.stderr
