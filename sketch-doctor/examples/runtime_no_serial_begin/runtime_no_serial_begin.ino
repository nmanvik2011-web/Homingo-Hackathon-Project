const int SENSOR = A0;

void setup() {
}

void loop() {
  int value = analogRead(SENSOR);
  Serial.println(value);
  delay(500);
}
