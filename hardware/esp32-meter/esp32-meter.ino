// Q-Shield Atlas · solar microgrid meter + load controller (ESP32, Arduino core).
//
// Two INA219 on I2C (SDA GPIO21, SCL GPIO22):
//   0x40 = solar input (panel -> charger)
//   0x41 = battery -> load (A0 bridged); its bus voltage is the battery voltage
// Two loads on D4184 MOSFET modules (gate HIGH = load on):
//   GPIO26 = CRITICAL (LED), GPIO27 = FLEXIBLE (small fan)
//
// The battery rules run HERE, so the loads stay protected with the laptop unplugged:
//   battery < 3.5 V -> FLEXIBLE off
//   battery < 3.3 V -> CRITICAL off too
//   loads come back on only above 3.7 V (hysteresis)
// A plan from the laptop ("hold flexible off" / "allow flexible") is followed, but the battery thresholds always win.
//
// Serial (USB, 115200 baud):
//   out: one JSON line per second
//        {"ts":<ms since boot>,"solarV":..,"solarmA":..,"solarmW":..,"battV":..,"loadmA":..,"loadmW":..,
//         "critical":true|false,"flexible":true|false,"reason":"..."}
//        A missing sensor is reported as null, never as a made-up number.
//   in:  one JSON command per line
//        {"plan":"hold_flexible_off"}  or  {"plan":"allow_flexible"}
//        answered with {"ack":"plan","plan":"..."} (or {"error":"..."} for anything else)

#include <Wire.h>
#include <Adafruit_INA219.h>

const int PIN_SDA = 21, PIN_SCL = 22;
const int PIN_CRITICAL = 26, PIN_FLEXIBLE = 27;
const float V_FLEX_OFF = 3.5f;   // below: FLEXIBLE off
const float V_CRIT_OFF = 3.3f;   // below: CRITICAL off too
const float V_RESTORE = 3.7f;    // above: loads may come back on
const unsigned long PERIOD_MS = 1000;

Adafruit_INA219 inaSolar(0x40);
Adafruit_INA219 inaLoad(0x41);
bool haveSolar = false, haveLoad = false;

bool critOk = false, flexOk = false;  // what the battery allows (with hysteresis)
bool firstReading = true;
bool planHold = false;                // laptop plan: hold FLEXIBLE off
bool critical = false, flexible = false;
String reason = "booting";
String rx;
unsigned long lastMs = 0;

void applyOutputs() {
  digitalWrite(PIN_CRITICAL, critical ? HIGH : LOW);
  digitalWrite(PIN_FLEXIBLE, flexible ? HIGH : LOW);
}

// Battery rules first, then the plan. Sets critical / flexible / reason.
void decide(bool battKnown, float battV) {
  if (!battKnown) {
    // No battery reading: the thresholds cannot be checked. Keep the critical load on, shed the flexible one.
    critOk = true; flexOk = false;
    critical = true; flexible = false;
    reason = "battery sensor 0x41 missing: flexible off, critical kept on";
    return;
  }
  if (firstReading) {  // at boot there is no history: start from the plain thresholds
    critOk = battV >= V_CRIT_OFF;
    flexOk = battV >= V_FLEX_OFF;
    firstReading = false;
  }
  if (battV < V_CRIT_OFF) { critOk = false; flexOk = false; }
  else if (battV < V_FLEX_OFF) { flexOk = false; }
  if (battV > V_RESTORE) { critOk = true; flexOk = true; }

  critical = critOk;
  flexible = flexOk && !planHold;

  if (!critOk) reason = "battery below 3.3 V: critical and flexible off (back on above 3.7 V)";
  else if (!flexOk && battV < V_FLEX_OFF) reason = "battery below 3.5 V: flexible off (back on above 3.7 V)";
  else if (!flexOk) reason = "waiting for battery above 3.7 V before flexible comes back";
  else if (planHold) reason = "plan from laptop: hold flexible off";
  else reason = "battery ok: both loads on";
}

void printNum(const char* key, bool ok, float v, int digits) {
  Serial.print('"'); Serial.print(key); Serial.print("\":");
  if (ok) Serial.print(v, digits); else Serial.print("null");
  Serial.print(',');
}

void report(unsigned long now, float sV, float sI, float sP, float bV, float lI, float lP) {
  Serial.print("{\"ts\":"); Serial.print(now); Serial.print(',');
  printNum("solarV", haveSolar, sV, 3);
  printNum("solarmA", haveSolar, sI, 1);
  printNum("solarmW", haveSolar, sP, 1);
  printNum("battV", haveLoad, bV, 3);
  printNum("loadmA", haveLoad, lI, 1);
  printNum("loadmW", haveLoad, lP, 1);
  Serial.print("\"critical\":"); Serial.print(critical ? "true" : "false");
  Serial.print(",\"flexible\":"); Serial.print(flexible ? "true" : "false");
  Serial.print(",\"reason\":\""); Serial.print(reason); Serial.println("\"}");
}

void handleCommand(const String& line) {
  if (line.indexOf("\"plan\"") < 0) { Serial.println("{\"error\":\"unknown command\"}"); return; }
  if (line.indexOf("hold_flexible_off") >= 0) planHold = true;
  else if (line.indexOf("allow_flexible") >= 0) planHold = false;
  else { Serial.println("{\"error\":\"unknown plan\"}"); return; }
  Serial.print("{\"ack\":\"plan\",\"plan\":\"");
  Serial.print(planHold ? "hold_flexible_off" : "allow_flexible");
  Serial.println("\"}");
}

void setup() {
  pinMode(PIN_CRITICAL, OUTPUT);
  pinMode(PIN_FLEXIBLE, OUTPUT);
  applyOutputs();  // both off until the first reading
  Serial.begin(115200);
  Wire.begin(PIN_SDA, PIN_SCL);
  haveSolar = inaSolar.begin();
  haveLoad = inaLoad.begin();
  if (!haveSolar) Serial.println("{\"error\":\"INA219 0x40 (solar) not found\"}");
  if (!haveLoad) Serial.println("{\"error\":\"INA219 0x41 (battery/load) not found\"}");
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') { if (rx.length()) handleCommand(rx); rx = ""; }
    else if (rx.length() < 200) rx += c;
  }
  unsigned long now = millis();
  if (now - lastMs < PERIOD_MS) return;
  lastMs = now;

  float sV = 0, sI = 0, sP = 0, bV = 0, lI = 0, lP = 0;
  if (haveSolar) {
    sV = inaSolar.getBusVoltage_V() + inaSolar.getShuntVoltage_mV() / 1000.0f;
    sI = inaSolar.getCurrent_mA();
    sP = inaSolar.getPower_mW();
  }
  if (haveLoad) {
    bV = inaLoad.getBusVoltage_V() + inaLoad.getShuntVoltage_mV() / 1000.0f;  // VIN+ = battery side of the shunt
    lI = inaLoad.getCurrent_mA();
    lP = inaLoad.getPower_mW();
  }
  decide(haveLoad, bV);
  applyOutputs();
  report(now, sV, sI, sP, bV, lI, lP);
}
