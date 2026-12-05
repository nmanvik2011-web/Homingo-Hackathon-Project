from pathlib import Path

import pytest

from sketch_doctor.lint import lint

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def rules(src, fqbn="arduino:avr:uno"):
    return [f["rule"] for f in lint(src, fqbn)]


def test_serial_needs_begin():
    bad = "void setup() {}\nvoid loop() { Serial.println(1); }\n"
    assert rules(bad) == ["serial-not-begun"]
    assert rules(bad.replace("void setup() {}", "void setup() { Serial.begin(9600); }")) == []


def test_comments_and_strings_are_ignored():
    src = '// Serial.println(1);\nvoid setup() {}\nvoid loop() { const char* s = "Serial.println(2)"; }\n'
    assert rules(src) == []


def test_line_numbers_survive_comment_stripping():
    assert lint("/* one\ntwo */\nvoid loop() { Serial.println(1); }\n")[0]["line"] == 3


def test_pin_must_be_configured_before_digitalwrite():
    src = "const int LED = 8;\nvoid setup() {}\nvoid loop() { digitalWrite(LED, HIGH); }\n"
    assert rules(src) == ["pin-not-output"]
    assert rules(src.replace("void setup() {}", "void setup() { pinMode(LED, OUTPUT); }")) == []


def test_pin_rule_stays_silent_when_pins_are_computed():
    src = ("int pins[2] = {2, 3};\n"
           "void setup() { for (int i = 0; i < 2; i++) pinMode(pins[i], OUTPUT); }\n"
           "void loop() { digitalWrite(2, HIGH); }\n")
    assert rules(src) == []


def test_assignment_in_condition():
    assert rules("void loop() { if (x = 1) {} }") == ["assign-in-condition"]
    assert rules("void loop() { if (x == 1) {} if (x != 1) {} if (x <= 1) {} }") == []


def test_millis_stored_in_small_int():
    bad = "int last = 0;\nvoid loop() { last = millis(); }\n"
    assert rules(bad) == ["millis-in-small-int"]
    assert rules(bad.replace("int last", "unsigned long last")) == []


def test_analogwrite_needs_pwm_pin_on_known_boards_only():
    src = "void loop() { analogWrite(8, 100); analogWrite(9, 100); }\n"
    assert rules(src) == ["pwm-on-non-pwm-pin"]
    assert rules(src, "arduino:esp32:esp32") == []  # unknown board: stay silent
    assert rules(src, "arduino:avr:nano:cpu=atmega328") == ["pwm-on-non-pwm-pin"]  # options are ignored


def test_array_index_out_of_bounds():
    found = lint("int a[3];\nvoid loop() { a[0] = 1; a[3] = 2; }\n")
    assert [f["rule"] for f in found] == ["array-out-of-bounds"] and found[0]["line"] == 2


def test_runtime_examples_trigger_exactly_their_rule():
    expected = {
        "runtime_no_serial_begin": "serial-not-begun", "runtime_pin_not_output": "pin-not-output",
        "runtime_assign_in_if": "assign-in-condition", "runtime_millis_int": "millis-in-small-int",
        "runtime_pwm_pin": "pwm-on-non-pwm-pin", "runtime_array_bounds": "array-out-of-bounds",
        "runtime_stray_semicolon": "empty-if-body", "runtime_delay_overflow": "delay-int-overflow",
        "runtime_analog_in_byte": "analogread-in-byte", "runtime_string_compare": "string-compare-by-pointer",
    }
    for name, rule in expected.items():
        found = rules((EXAMPLES / name / f"{name}.ino").read_text(encoding="utf-8"))
        assert set(found) == {rule}, name  # one rule, possibly on several lines


def test_compile_error_examples_have_no_lint_noise():
    for d in sorted(EXAMPLES.iterdir()):
        if d.is_dir() and not d.name.startswith("runtime_"):
            assert rules((d / f"{d.name}.ino").read_text(encoding="utf-8")) == [], d.name


CORRECT_SKETCHES = {
    "blink": "void setup() { pinMode(LED_BUILTIN, OUTPUT); }\n"
             "void loop() { digitalWrite(LED_BUILTIN, HIGH); delay(1000); digitalWrite(LED_BUILTIN, LOW); delay(1000); }\n",
    "ultrasonic": """const int trigPin = 9;
const int echoPin = 10;
long duration;
int distance;
void setup() {
  pinMode(trigPin, OUTPUT);
  pinMode(echoPin, INPUT);
  Serial.begin(9600);
}
void loop() {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);
  duration = pulseIn(echoPin, HIGH);
  distance = duration * 0.034 / 2;
  Serial.println(distance);
  delay(100);
}
""",
    "motor_driver": """#define ENA 5
#define IN1 7
#define IN2 8
void setup() {
  pinMode(ENA, OUTPUT);
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
}
void forward(int speed) {
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  analogWrite(ENA, speed);
}
void loop() { forward(200); delay(2000); }
""",
    "debounce_and_millis": """const int LED = 13;
const int BUTTON = 2;
unsigned long lastToggle = 0;
unsigned long lastDebounce = 0;
int buttonState;
int lastButtonState = HIGH;
void setup() { pinMode(LED, OUTPUT); pinMode(BUTTON, INPUT_PULLUP); }
void loop() {
  int reading = digitalRead(BUTTON);
  if (reading != lastButtonState) { lastDebounce = millis(); }
  if ((millis() - lastDebounce) > 50 && reading != buttonState) { buttonState = reading; }
  lastButtonState = reading;
  if (millis() - lastToggle >= 500) {
    lastToggle = millis();
    digitalWrite(LED, !digitalRead(LED));
  }
}
""",
    "servo_and_seconds": """#include <Servo.h>
Servo myservo;
int pos = 0;
int seconds = 0;
void setup() { myservo.attach(9); Serial.begin(115200); }
void loop() {
  for (pos = 0; pos <= 180; pos += 1) { myservo.write(pos); delay(15); }
  seconds = millis() / 1000;
  Serial.println(seconds);
}
""",
    "pin_array": """const int ledPins[] = {2, 3, 4, 5};
int values[4];
void setup() {
  for (int i = 0; i < 4; i++) { pinMode(ledPins[i], OUTPUT); }
}
void loop() {
  for (int i = 0; i < 4; i++) { values[i] = i; digitalWrite(ledPins[i], HIGH); }
  digitalWrite(2, LOW);
}
""",
    "assign_function_result": "void setup() { Serial.begin(9600); }\n"
                              "void loop() { int n; if (n = Serial.available()) { Serial.read(); } }\n",
}


CORRECT_SKETCHES.update({
    "busy_wait_and_safe_delay": """const int BUTTON = 2;
void setup() { pinMode(BUTTON, INPUT_PULLUP); Serial.begin(9600); }
void loop() {
  while (digitalRead(BUTTON) == HIGH);
  Serial.println("pressed");
  delay(60UL * 1000);
  delay(2 * 1000);
}
""",
    "text_commands": """char command[16];
void setup() { Serial.begin(9600); pinMode(LED_BUILTIN, OUTPUT); }
void loop() {
  if (Serial.available()) {
    int n = Serial.readBytesUntil('\\n', command, sizeof(command) - 1);
    command[n] = '\\0';
    if (strcmp(command, "on") == 0) { digitalWrite(LED_BUILTIN, HIGH); }
  }
}
""",
    "scaled_analog": "void setup() { Serial.begin(9600); }\n"
                     "void loop() { int a = analogRead(A0); byte b = analogRead(A0) / 4; Serial.println(a + b); }\n",
})


@pytest.mark.parametrize("name", sorted(CORRECT_SKETCHES))
def test_correct_sketches_are_lint_clean(name):
    assert lint(CORRECT_SKETCHES[name]) == [], name


def test_assigning_a_plain_value_in_a_condition_is_still_flagged():
    assert [f["rule"] for f in lint("int s;\nvoid loop() { if (s = LOW) {} }\n")] == ["assign-in-condition"]


def test_other_source_files_count_as_context():
    sketch = "void setup() {}\nvoid loop() { Serial.println(1); digitalWrite(LED, HIGH); }\n"
    header = "#define LED 8\nvoid init() { pinMode(LED, OUTPUT); Serial.begin(9600); }\n"
    assert {f["rule"] for f in lint(sketch)} == {"serial-not-begun"}  # LED unknown: stays silent
    assert lint(sketch, extra=header) == []


def test_pwm_pins_on_other_avr_boards():
    assert rules("void loop() { analogWrite(8, 1); analogWrite(44, 1); }\n", "arduino:avr:mega") == []
    assert rules("void loop() { analogWrite(20, 1); }\n", "arduino:avr:mega") == ["pwm-on-non-pwm-pin"]
    assert rules("void loop() { analogWrite(13, 1); }\n", "arduino:avr:leonardo") == []
    assert rules("void loop() { analogWrite(13, 1); }\n", "arduino:avr:uno") == ["pwm-on-non-pwm-pin"]


def test_empty_if_body():
    assert rules("void loop() { if (digitalRead(2) == LOW); { x(); } }") == ["empty-if-body"]
    assert rules("void loop() { while (digitalRead(2) == LOW); }") == []  # busy-wait loops are fine
    assert rules("void loop() { if (a) { b(); } }") == []


def test_delay_int_overflow_only_on_16_bit_boards():
    src = "void loop() { delay(60 * 1000); delay(60UL * 1000); delay(2 * 1000); delay(60000); }"
    found = lint(src)
    assert [f["rule"] for f in found] == ["delay-int-overflow"] and "60UL * 1000" in found[0]["message"]
    assert lint(src, "arduino:esp32:esp32") == []


def test_analogread_into_a_byte():
    assert rules("void loop() { byte v = analogRead(A0); }") == ["analogread-in-byte"]
    assert rules("void loop() { int v = analogRead(A0); byte w = analogRead(A0) / 4; }") == []


def test_comparing_text_with_equals():
    assert rules('char cmd[8];\nvoid loop() { if (cmd == "on") {} }\n') == ["string-compare-by-pointer"]
    assert rules('char cmd[8];\nvoid loop() { if (strcmp(cmd, "on") == 0) {} }\n') == []
    assert rules("int n;\nvoid loop() { if (n == 5) {} }\n") == []
