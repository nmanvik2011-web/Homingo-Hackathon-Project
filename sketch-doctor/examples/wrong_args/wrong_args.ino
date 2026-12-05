const int MOTOR_PIN = 9;

void setup() {
  pinMode(MOTOR_PIN, OUTPUT);
}

void loop() {
  analogWrite(MOTOR_PIN);
  delay(1000);
  analogWrite(MOTOR_PIN, 0);
  delay(1000);
}
