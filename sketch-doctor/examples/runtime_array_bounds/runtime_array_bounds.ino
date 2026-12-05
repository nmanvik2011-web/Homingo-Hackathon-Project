int readings[5];

void setup() {
  Serial.begin(9600);
}

void loop() {
  for (int i = 0; i < 5; i++) {
    readings[i] = analogRead(A0);
  }
  readings[5] = 0;
  Serial.println(readings[0]);
  delay(500);
}
