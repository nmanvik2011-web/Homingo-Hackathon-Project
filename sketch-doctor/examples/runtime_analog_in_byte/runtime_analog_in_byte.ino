void setup() {
  Serial.begin(9600);
}

void loop() {
  byte level = analogRead(A0);
  Serial.println(level);
  delay(250);
}
