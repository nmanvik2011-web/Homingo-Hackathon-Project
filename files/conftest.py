# Besides making pytest add the project root to sys.path (so tests can import the
# sketch_doctor package without installing it), this file offers fixtures for tests
# that need the real toolchain. Those tests skip themselves when it isn't installed.
import shutil
import subprocess

import pytest


@pytest.fixture(scope="session")
def real_toolchain():
    if shutil.which("arduino-cli") is None:
        pytest.skip("needs arduino-cli")
    try:
        out = subprocess.run(["arduino-cli", "core", "list"], capture_output=True,
                             encoding="utf-8", errors="replace", timeout=60).stdout
    except Exception:
        out = ""
    if "arduino:avr" not in out:
        pytest.skip("needs the arduino:avr core")


@pytest.fixture(scope="session")
def real_simulator(real_toolchain):
    from sketch_doctor import simulate
    if not simulate.available("arduino:avr:uno"):
        pytest.skip("needs Node.js and the avr8js package (run npm install in sketch_doctor/sim)")
