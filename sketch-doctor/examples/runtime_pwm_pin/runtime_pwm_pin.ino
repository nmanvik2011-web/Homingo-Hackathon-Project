const int FAN = 8;

void setup() {
  pinMode(FAN, OUTPUT);
}

void loop() {
  for (int speed = 0; speed <= 255; speed += 5) {
    analogWrite(FAN, speed);
    delay(30);
  }
}
