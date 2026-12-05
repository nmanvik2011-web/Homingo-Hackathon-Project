"""Run compiled Uno/Nano firmware in an emulator (avr8js) so the agent can check behaviour, not just builds."""
import json
import shutil
import subprocess
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent / "sim"
SUPPORTED_BOARDS = ("arduino:avr:uno", "arduino:avr:nano")


def available(fqbn: str) -> bool:
    """True when this board can be simulated and Node.js plus the emulator package are installed."""
    board = ":".join(fqbn.split(":")[:3])
    return board in SUPPORTED_BOARDS and shutil.which("node") is not None and (SIM_DIR / "node_modules" / "avr8js").is_dir()


def run_hex(hex_path: Path, spec: dict, timeout: int = 60) -> dict:
    try:
        r = subprocess.run(["node", str(SIM_DIR / "sim.js"), str(hex_path), json.dumps(spec)],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"The simulation took longer than {timeout} seconds."}
    if r.returncode != 0:
        last = (r.stderr.strip().splitlines() or ["unknown error"])[-1]
        return {"ok": False, "error": f"The simulator crashed: {last[:200]}"}
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "The simulator printed something unexpected: " + r.stdout[:200]}


def check_expectations(result: dict, expect: dict) -> list:
    """Compare a simulation result with expected behaviour. An empty list means it behaves as expected.

    expect = {"serial_contains": ["ready"], "serial_occurrences": {"ready": [1, 1]},
              "pins": {"13": {"period_ms": [950, 1050], "high_ms": [400, 600], "duty": [0.7, 0.8],
                              "transitions": [6, 20]}}}   (every range is [min, max])"""
    problems = []
    serial = result.get("serial", "")
    for text in expect.get("serial_contains", []):
        if text not in serial:
            problems.append(f"Serial output never contained {text!r} (it was {serial[:60]!r})")
    for text, (low, high) in expect.get("serial_occurrences", {}).items():
        count = serial.count(text)
        if not low <= count <= high:
            problems.append(f"{text!r} appeared {count} times in the Serial output, expected {low}-{high}")
    for pin, wanted in expect.get("pins", {}).items():
        got = result.get("pins", {}).get(str(pin))
        if got is None:
            problems.append(f"pin {pin} never changed, but it should have")
            continue
        for key, label in (("transitions", "transitions"), ("high_ms", "time high (ms)"),
                           ("duty", "duty cycle"), ("period_ms", "period (ms)")):
            if key in wanted:
                low, high = wanted[key]
                value = got.get(key)
                if value is None or not low <= value <= high:
                    problems.append(f"pin {pin} {label} was {value}, expected {low}-{high}")
    return problems
