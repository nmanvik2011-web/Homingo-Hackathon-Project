void setup() {
  Wire.begin();
  Serial.begin(9600);
}

void loop() {
  Wire.beginTransmission(0x27);
  Wire.write(0);
  Wire.endTransmission();
  delay(1000);
}
