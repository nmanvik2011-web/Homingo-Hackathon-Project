import shutil
import subprocess

import pytest

from sketch_doctor import simulate
from sketch_doctor.simulate import check_expectations
from sketch_doctor.tools import ToolContext, simulate_sketch

RESULT = {"ok": True, "serial": "ready\r\nready\r\n",
          "pins": {"13": {"transitions": 9, "high_ms": 2000, "low_ms": 2000, "duty": 0.5, "period_ms": 1000.0}}}


def test_expectations_pass_when_the_behaviour_matches():
    expect = {"serial_contains": ["ready"], "serial_occurrences": {"ready": [1, 3]},
              "pins": {"13": {"period_ms": [950, 1050], "duty": [0.4, 0.6], "transitions": [6, 20],
                              "high_ms": [1500, 2500]}}}
    assert check_expectations(RESULT, expect) == []


def test_each_kind_of_mismatch_is_reported():
    expect = {"serial_contains": ["hello"], "serial_occurrences": {"ready": [1, 1]},
              "pins": {"13": {"period_ms": [100, 200]}, "9": {"duty": [0.1, 0.2]}}}
    problems = check_expectations(RESULT, expect)
    assert len(problems) == 4
    assert any("hello" in p for p in problems) and any("2 times" in p for p in problems)
    assert any("period" in p for p in problems) and any("pin 9 never changed" in p for p in problems)


def test_a_missing_measurement_counts_as_a_problem():
    result = {"ok": True, "serial": "", "pins": {"13": {"transitions": 1, "duty": None, "period_ms": None}}}
    assert check_expectations(result, {"pins": {"13": {"duty": [0.4, 0.6]}}})


def test_availability_needs_a_supported_board_node_and_the_package(monkeypatch, tmp_path):
    monkeypatch.setattr(simulate, "SIM_DIR", tmp_path)
    (tmp_path / "node_modules" / "avr8js").mkdir(parents=True)
    monkeypatch.setattr(simulate.shutil, "which", lambda name: "/usr/bin/node")
    assert simulate.available("arduino:avr:uno") and simulate.available("arduino:avr:nano:cpu=atmega328")
    assert not simulate.available("arduino:avr:mega") and not simulate.available("arduino:esp32:esp32")
    monkeypatch.setattr(simulate.shutil, "which", lambda name: None)
    assert not simulate.available("arduino:avr:uno")
    shutil.rmtree(tmp_path / "node_modules")
    monkeypatch.setattr(simulate.shutil, "which", lambda name: "/usr/bin/node")
    assert not simulate.available("arduino:avr:uno")


def test_run_hex_reports_crashes_timeouts_and_garbage(monkeypatch, tmp_path):
    def fake(stdout="", stderr="", rc=0, boom=None):
        def run(cmd, **kwargs):
            if boom:
                raise boom
            return subprocess.CompletedProcess(cmd, rc, stdout, stderr)
        return run

    hexfile = tmp_path / "x.hex"
    monkeypatch.setattr(simulate.subprocess, "run", fake(stdout='{"ok": true, "serial": "hi", "pins": {}}'))
    assert simulate.run_hex(hexfile, {})["serial"] == "hi"
    monkeypatch.setattr(simulate.subprocess, "run", fake(stderr="Error: boom\n", rc=1))
    assert "crashed" in simulate.run_hex(hexfile, {})["error"]
    monkeypatch.setattr(simulate.subprocess, "run", fake(stdout="not json"))
    assert "unexpected" in simulate.run_hex(hexfile, {})["error"]
    monkeypatch.setattr(simulate.subprocess, "run", fake(boom=subprocess.TimeoutExpired("node", 1)))
    assert "longer than" in simulate.run_hex(hexfile, {})["error"]


# ---- the tests below run real firmware in the real emulator; they skip when it isn't installed ----

def run_source(tmp_path, source, **spec):
    work = tmp_path / "sketch"
    work.mkdir()
    (work / "sketch.ino").write_text(source, encoding="utf-8")
    return simulate_sketch(ToolContext(workdir=work, fqbn="arduino:avr:uno"), **spec)


def test_blink_timing_and_serial_output_are_exact(real_simulator, tmp_path):
    result = run_source(tmp_path, """void setup() { pinMode(LED_BUILTIN, OUTPUT); Serial.begin(9600); Serial.println("ready"); }
void loop() { digitalWrite(LED_BUILTIN, HIGH); delay(500); digitalWrite(LED_BUILTIN, LOW); delay(500); }
""", seconds=3)
    pin = result["pins"]["13"]
    assert result["serial"] == "ready\r\n"
    assert pin["period_ms"] == pytest.approx(1000, abs=5) and pin["duty"] == pytest.approx(0.5, abs=0.02)


def test_pwm_duty_and_frequency(real_simulator, tmp_path):
    result = run_source(tmp_path, "void setup() { pinMode(9, OUTPUT); analogWrite(9, 64); }\nvoid loop() {}\n", seconds=1)
    pin = result["pins"]["9"]
    assert pin["duty"] == pytest.approx(0.25, abs=0.02) and pin["frequency_hz"] == pytest.approx(490, abs=10)


def test_button_presses_and_pull_ups(real_simulator, tmp_path):
    result = run_source(tmp_path, """void setup() { pinMode(2, INPUT_PULLUP); pinMode(13, OUTPUT); }
void loop() { digitalWrite(13, !digitalRead(2)); }
""", seconds=2, inputs=[{"pin": 2, "level": 0, "at_ms": 500}, {"pin": 2, "level": 1, "at_ms": 1500}])
    assert result["pins"]["13"]["high_ms"] == pytest.approx(1000, abs=20)  # lit only while pressed


def test_analog_input_voltage(real_simulator, tmp_path):
    result = run_source(tmp_path, "void setup() { Serial.begin(9600); }\nvoid loop() { Serial.println(analogRead(A0)); delay(500); }\n",
                        seconds=1.2, analog={"A0": 2.5})
    assert result["serial"].startswith("512")


def test_a_pin_that_was_never_set_as_output_is_called_out(real_simulator, tmp_path):
    result = run_source(tmp_path, "void setup() {}\nvoid loop() { digitalWrite(8, HIGH); delay(200); digitalWrite(8, LOW); delay(200); }\n",
                        seconds=1)
    assert "pinMode" in result["pins"]["8"]["note"] and result["pins"]["8"]["duty"] is None


def test_i2c_without_a_device_does_not_hang(real_simulator, tmp_path):
    result = run_source(tmp_path, """#include <Wire.h>
void setup() { Serial.begin(9600); Wire.begin(); Wire.beginTransmission(0x27); Wire.write(0);
  Serial.println(Wire.endTransmission()); }
void loop() {}
""", seconds=1)
    assert result["serial"].strip() == "2"  # address not acknowledged


def test_a_sketch_that_does_not_compile_cannot_be_simulated(real_simulator, tmp_path):
    result = run_source(tmp_path, "void setup() {\n")
    assert result["ok"] is False and "does not compile" in result["error"]
