const int LED = 13;

void loop() {
  pinMode(LED, OUTPUT);
  digitalWrite(LED, HIGH);
  delay(300);
  digitalWrite(LED, LOW);
  delay(300);
}
