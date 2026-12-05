const int LED = 13;
int lastToggle = 0;

void setup() {
  pinMode(LED, OUTPUT);
}

void loop() {
  if (millis() - lastToggle > 1000) {
    digitalWrite(LED, !digitalRead(LED));
    lastToggle = millis();
  }
}
