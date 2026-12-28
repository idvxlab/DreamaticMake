// UNO R3, 28BYJ-48 5 V, ULN2003. Serial Monitor: 115200 baud.
const byte coils[] = {__DRIVE_PINS__}; // IN1 .. IN4
const byte pattern[] = {1, 3, 2, 6, 4, 12, 8, 9};
const int halfStepLimit = __STEP_LIMIT__;
const unsigned long intervalMs = 8;
int positionSteps = 0, targetSteps = 0, phase = 0, leftMark = 0, rightMark = 0;
bool referenced = false, hasLeft = false, hasRight = false;
byte tripStage = 0;
unsigned long lastStep = 0;

void idleCoils() {
  for (byte i = 0; i < 4; i++) digitalWrite(coils[i], LOW);
}

void invalidate() {
  targetSteps = positionSteps;
  tripStage = 0;
  referenced = hasLeft = hasRight = false;
  idleCoils();
}

void setup() {
  for (byte pin : coils) pinMode(pin, OUTPUT);
  idleCoils();
  Serial.begin(115200);
  Serial.println(F("ALIGN CENTER, then Z. Jog +/- or </>. Record L and R; G runs one cycle. ! stops."));
}

void command(char c) {
  if (c == '!') {
    invalidate();
    Serial.println(F("STOP. Re-align and Z."));
    return;
  }
  if (positionSteps != targetSteps || tripStage) return;
  if (c == 'Z') {
    invalidate();
    positionSteps = targetSteps = 0;
    referenced = true;
    Serial.println(F("Zero saved in RAM."));
    return;
  }
  if (!referenced) return;
  switch (c) {
    case '+': targetSteps = min(positionSteps + 8, halfStepLimit); break;
    case '-': targetSteps = max(positionSteps - 8, -halfStepLimit); break;
    case '>': targetSteps = min(positionSteps + 1, halfStepLimit); break;
    case '<': targetSteps = max(positionSteps - 1, -halfStepLimit); break;
    case 'L': leftMark = positionSteps; hasLeft = true; Serial.println(F("L recorded.")); break;
    case 'R': rightMark = positionSteps; hasRight = true; Serial.println(F("R recorded.")); break;
    case 'G':
      if (hasLeft && hasRight && ((leftMark < 0 && rightMark > 0) || (leftMark > 0 && rightMark < 0))) {
        tripStage = 1;
        targetSteps = leftMark;
      } else Serial.println(F("Calibrate opposite measured endpoints first."));
      break;
  }
}

void loop() {
  while (Serial.available()) command(Serial.read());
  if (positionSteps == targetSteps) {
    if (tripStage == 1) { targetSteps = rightMark; tripStage = 2; }
    else if (tripStage == 2) { targetSteps = leftMark; tripStage = 3; }
    else {
      if (tripStage == 3) Serial.println(F("DONE"));
      tripStage = 0;
      idleCoils();
      return;
    }
  }
  if (millis() - lastStep < intervalMs) return;
  lastStep = millis();
  int dir = targetSteps > positionSteps ? 1 : -1;
  phase = (phase + dir + 8) % 8;
  for (byte i = 0; i < 4; i++) digitalWrite(coils[i], bitRead(pattern[phase], i));
  positionSteps += dir;
}
