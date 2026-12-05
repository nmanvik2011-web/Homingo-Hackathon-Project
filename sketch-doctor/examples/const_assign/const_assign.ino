const int LED = 13;
const int blinkCount = 3;

void setup() {
  pinMode(LED, OUTPUT);
}

void loop() {
  for (int i = 0; i < blinkCount; i++) {
    digitalWrite(LED, HIGH);
    delay(200);
    digitalWrite(LED, LOW);
    delay(200);
  }
  blinkCount = 5;
  delay(2000);
}
