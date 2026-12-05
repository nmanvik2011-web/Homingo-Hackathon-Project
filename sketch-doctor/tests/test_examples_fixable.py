"""Real-compiler tests: every example must be broken as designed AND have a fix that works.

They skip themselves when arduino-cli or the arduino:avr core isn't installed. The two
missing-library examples are left out because fixing them needs a third-party library;
`python -m sketch_doctor.check` covers them."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from sketch_doctor import agent
from sketch_doctor.simulate import check_expectations
from sketch_doctor.tools import ToolContext, compile_sketch, lint_sketch, simulate_sketch

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
FQBN = "arduino:avr:uno"


def _avr_core_available() -> bool:
    if shutil.which("arduino-cli") is None:
        return False
    try:
        out = subprocess.run(["arduino-cli", "core", "list"], capture_output=True,
                             encoding="utf-8", errors="replace", timeout=60).stdout
    except Exception:
        return False
    return "arduino:avr" in out


pytestmark = pytest.mark.skipif(not _avr_core_available(), reason="needs arduino-cli with the arduino:avr core")

# Minimal edits that make each example compile and lint clean.
FIXES = {
    "broken_blink": [("pinMode(LED_PIN, OUTPUT)\n", "pinMode(LED_PIN, OUTPUT);\n"),
                     ("const int LED_PIN = 13;\n", "const int LED_PIN = 13;\nconst int blinkDelay = 500;\n")],
    "const_assign": [("const int blinkCount = 3;", "int blinkCount = 3;")],
    "duplicate_loop": [('\nvoid loop() {\n  Serial.println("tock");\n  delay(1000);\n}\n', "")],
    "missing_brace": [("    digitalWrite(LED, LOW);\n  }\n", "    digitalWrite(LED, LOW);\n  }\n}\n")],
    "missing_include": [("SoftwareSerial bluetooth(10, 11);", "#include <SoftwareSerial.h>\n\nSoftwareSerial bluetooth(10, 11);")],
    "missing_setup": [("void loop() {\n  pinMode(LED, OUTPUT);\n", "void setup() {\n  pinMode(LED, OUTPUT);\n}\n\nvoid loop() {\n")],
    "misspelled_function": [("digitalWrit(", "digitalWrite(")],
    "undeclared_var": [("  sensorValue = analogRead(A0);", "  int sensorValue = analogRead(A0);")],
    "wrong_args": [("analogWrite(MOTOR_PIN);", "analogWrite(MOTOR_PIN, 255);")],
    "wrong_type": [("int reading = String(analogRead(A0));", "int reading = analogRead(A0);")],
    "runtime_array_bounds": [("  readings[5] = 0;\n", "")],
    "runtime_assign_in_if": [("if (state = LOW)", "if (state == LOW)")],
    "runtime_millis_int": [("int lastToggle = 0;", "unsigned long lastToggle = 0;")],
    "runtime_no_serial_begin": [("void setup() {\n}", "void setup() {\n  Serial.begin(9600);\n}")],
    "runtime_pin_not_output": [("void setup() {\n}", "void setup() {\n  pinMode(LED, OUTPUT);\n}")],
    "runtime_pwm_pin": [("const int FAN = 8;", "const int FAN = 9;")],
    "misspelled_constant": [("LED_BULTIN", "LED_BUILTIN")],
    "wire_without_include": [("void setup() {\n  Wire.begin();", "#include <Wire.h>\n\nvoid setup() {\n  Wire.begin();")],
    "wrong_method_name": [("Serial.printn(", "Serial.println(")],
    "too_many_initializers": [("int readings[3] = {1, 2, 3, 4};", "int readings[4] = {1, 2, 3, 4};")],
    "runtime_stray_semicolon": [("== LOW);\n  {", "== LOW)\n  {")],
    "runtime_delay_overflow": [("HIGH);\n  delay(60 * 1000);", "HIGH);\n  delay(60UL * 1000);"),
                               ("LOW);\n  delay(60 * 1000);", "LOW);\n  delay(60UL * 1000);")],
    "runtime_analog_in_byte": [("byte level = analogRead(A0);", "int level = analogRead(A0);")],
    "runtime_string_compare": [('if (command == "on")', 'if (strcmp(command, "on") == 0)')],
}


@pytest.mark.parametrize("name", sorted(FIXES))
def test_example_is_broken_as_designed_and_has_a_working_fix(name, tmp_path):
    work = tmp_path / name
    shutil.copytree(EXAMPLES / name, work)
    ctx = ToolContext(workdir=work, fqbn=FQBN)

    compiled, linted = compile_sketch(ctx), lint_sketch(ctx)
    if name.startswith("runtime_"):
        assert compiled["ok"] and linted["findings"], "runtime examples must compile but trigger lint"
    else:
        assert not compiled["ok"], f"{name} compiles, so it is not broken on the real compiler"

    ino = work / f"{name}.ino"
    text = ino.read_text(encoding="utf-8")
    for old, new in FIXES[name]:
        assert old in text, f"the fix no longer matches {name}: {old!r}"
        text = text.replace(old, new, 1)
    ino.write_text(text, encoding="utf-8")

    compiled, linted = compile_sketch(ctx), lint_sketch(ctx)
    assert compiled["ok"], compiled["output"]
    assert linted["ok"], linted["findings"]


def test_agent_loop_end_to_end_with_the_real_compiler(tmp_path, monkeypatch):
    work = tmp_path / "undeclared_var"
    shutil.copytree(EXAMPLES / "undeclared_var", work)
    old, new = FIXES["undeclared_var"][0]

    def tool_use(i, name, **inp):
        return SimpleNamespace(type="tool_use", id=i, name=name, input=inp)

    script = [
        [tool_use("1", "replace_in_file", path="undeclared_var.ino", old_str=old, new_str=new)],
        [tool_use("2", "compile_sketch")],
        [tool_use("3", "lint_sketch")],
        [SimpleNamespace(type="text", text="Declared the variable.")],
    ]

    class ScriptedModel:
        def __init__(self, **kwargs):
            self.messages, self.i = self, 0

        def create(self, **kwargs):
            reply = script[self.i]
            self.i += 1
            return SimpleNamespace(content=reply, usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    monkeypatch.setattr(agent, "Anthropic", ScriptedModel)
    events = []
    res = agent.run_agent(work, FQBN, on_event=events.append, log=lambda *_: None)
    names = [e["name"] for e in events if e["type"] == "tool"]
    assert res["fixed"] is True
    assert names == ["initial_check", "replace_in_file", "compile_sketch", "lint_sketch", "final_check"]
    assert events[0]["ok"] is False and "sensorValue" in events[0]["detail"]


BEHAVIOR_FIXES = {
    "behavior_blink_too_fast": [("HIGH);\n  delay(100);", "HIGH);\n  delay(500);"), ("LOW);\n  delay(100);", "LOW);\n  delay(500);")],
    "behavior_wrong_led_pin": [("const int LED = 8;", "const int LED = 9;")],
    "behavior_button_inverted": [("digitalRead(BUTTON));", "!digitalRead(BUTTON));")],
    "behavior_serial_repeats": [("void setup() {\n  Serial.begin(9600);\n}", 'void setup() {\n  Serial.begin(9600);\n  Serial.println("ready");\n}'),
                                ('void loop() {\n  Serial.println("ready");\n  delay(500);\n}', "void loop() {\n  delay(500);\n}")],
    "behavior_pwm_too_dim": [("analogWrite(LED, 64);", "analogWrite(LED, 191);")],
    "behavior_analog_units": [("Serial.println(raw);", "Serial.println(raw * 5.0 / 1023.0);")],
}


@pytest.mark.parametrize("name", sorted(BEHAVIOR_FIXES))
def test_behaviour_example_misbehaves_in_the_simulator_and_the_fix_cures_it(name, tmp_path, real_simulator):
    src = EXAMPLES / name
    expect = json.loads((src / "expect.json").read_text(encoding="utf-8"))
    assert (src / "hint.txt").read_text(encoding="utf-8").strip(), "every behaviour example needs a symptom"
    work = tmp_path / name
    shutil.copytree(src, work, ignore=shutil.ignore_patterns("hint.txt", "expect.json"))
    ctx = ToolContext(workdir=work, fqbn=FQBN)

    assert compile_sketch(ctx)["ok"] and lint_sketch(ctx)["ok"], "behaviour examples compile and lint clean"
    assert check_expectations(simulate_sketch(ctx, **expect["simulate"]), expect), "it should misbehave"

    ino = work / f"{name}.ino"
    text = ino.read_text(encoding="utf-8")
    for old, new in BEHAVIOR_FIXES[name]:
        assert old in text, f"the fix no longer matches {name}: {old!r}"
        text = text.replace(old, new, 1)
    ino.write_text(text, encoding="utf-8")

    assert compile_sketch(ctx)["ok"] and lint_sketch(ctx)["ok"]
    assert check_expectations(simulate_sketch(ctx, **expect["simulate"]), expect) == []
