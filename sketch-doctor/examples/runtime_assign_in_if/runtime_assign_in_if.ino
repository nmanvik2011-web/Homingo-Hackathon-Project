const int BUTTON = 2;
const int LED = 13;
int state = LOW;

void setup() {
  pinMode(BUTTON, INPUT_PULLUP);
  pinMode(LED, OUTPUT);
}

void loop() {
  state = digitalRead(BUTTON);
  if (state = LOW) {
    digitalWrite(LED, HIGH);
  } else {
    digitalWrite(LED, LOW);
  }
}
