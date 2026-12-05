void setup() {
  Serial.begin(9600);
}

void loop() {
  int reading = String(analogRead(A0));
  Serial.println(reading);
  delay(200);
}
