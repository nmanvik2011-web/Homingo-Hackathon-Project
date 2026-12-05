char command[16];

void setup() {
  Serial.begin(9600);
  pinMode(LED_BUILTIN, OUTPUT);
}

void loop() {
  if (Serial.available()) {
    int n = Serial.readBytesUntil('\n', command, sizeof(command) - 1);
    command[n] = '\0';
    if (command == "on") {
      digitalWrite(LED_BUILTIN, HIGH);
    }
  }
}
