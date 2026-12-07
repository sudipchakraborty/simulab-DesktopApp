#if defined(ARDUINO_AVR_MEGA2560)
constexpr uint8_t inputPin = A15;
#elif defined(ARDUINO_AVR_NANO)
constexpr uint8_t inputPin = A7;
#else
constexpr uint8_t inputPin = A0;
#endif

void setup() {
  Serial.begin(115200);
  Serial.print("AVCC=");
  Serial.println(analogRead(inputPin));
  analogReference(EXTERNAL);
  Serial.print("AREF=");
  Serial.println(analogRead(inputPin));
  Serial.print("ground=");
  Serial.println(analogRead(A1));
}

void loop() {}
