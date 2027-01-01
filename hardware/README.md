# Solar microgrid meter (ESP32): hardware

The firmware is `esp32-meter/esp32-meter.ino`. It measures solar input and battery-to-load power once per second and
switches two loads. The battery rules run on the ESP32, so it keeps protecting the loads when the laptop is unplugged.
The page at `http://127.0.0.1:8000/energy` (started with `./run.sh`) connects to it over USB with Web Serial.

## Parts

| Qty | Part | Use |
|---|---|---|
| 1 | ESP32 dev board (ESP32-WROOM-32 DevKit, USB with CP210x or CH340) | controller, USB serial to the laptop |
| 2 | INA219 current/voltage breakout (0.1 Ω shunt) | 0x40 = solar input, 0x41 = battery → load |
| 2 | D4184 MOSFET switch module | low-side switches for the two loads |
| 1 | Small solar panel (5–6 V) + 1-cell Li-ion charger module (e.g. TP4056 with protection) | solar input, battery charging |
| 1 | 1-cell Li-ion / LiPo battery (3.7 V nominal) | storage |
| 1 | LED + series resistor (or a small LED module) | CRITICAL load |
| 1 | Small DC fan (motor runs from about 3.3–5 V) | FLEXIBLE load |
| – | Breadboard, jumper wires, a solder bridge for INA219 #2 | |

On the second INA219, bridge the **A0** pads so its address becomes **0x41**. Leave the first at the default 0x40.

## Wiring

| From | To | Note |
|---|---|---|
| ESP32 3V3 | both INA219 VCC | logic supply |
| ESP32 GND | both INA219 GND | common ground (see below) |
| ESP32 GPIO21 (SDA) | both INA219 SDA | I2C bus |
| ESP32 GPIO22 (SCL) | both INA219 SCL | I2C bus |
| Solar panel + | INA219 0x40 VIN+ | solar current flows through the 0x40 shunt |
| INA219 0x40 VIN- | charger IN+ | |
| Solar panel − | charger IN− | |
| Charger BAT+ / OUT+ | INA219 0x41 VIN+ | battery side; firmware reads battery V here |
| INA219 0x41 VIN- | LED load + and fan + | all load current flows through the 0x41 shunt |
| LED load − | D4184 #1 OUT− (load −) | |
| Fan − | D4184 #2 OUT− (load −) | |
| D4184 #1 and #2 power in (VIN+ / VIN−) | battery + / battery − | module supply, if your board has these terminals |
| ESP32 GPIO26 | D4184 #1 TRIG / PWM (SIG) | CRITICAL (LED): HIGH = on |
| ESP32 GPIO27 | D4184 #2 TRIG / PWM (SIG) | FLEXIBLE (fan): HIGH = on |
| ESP32 GND | D4184 #1 and #2 GND (signal −) | |
| ESP32 USB | laptop | power + serial at 115200 baud |

**Ground note:** all grounds are common at the **battery minus**: ESP32 GND, both INA219 GND, both D4184 GND / load −
returns, and the charger output −. Without a common ground the INA219 bus voltages and the MOSFET gate signals have no
shared reference, and the readings are wrong.

The D4184 switches the load's negative side (low side), so the INA219 0x41 shunt stays on the positive side, between
the battery and both loads.

## Battery rules (in the firmware)

- battery below 3.5 V: FLEXIBLE off
- battery below 3.3 V: CRITICAL off too
- loads come back on only above 3.7 V

A plan from the page (`{"plan":"hold_flexible_off"}` or `{"plan":"allow_flexible"}`) is followed, but the battery
thresholds always win. If the 0x41 sensor is missing, the firmware cannot check the battery: it keeps CRITICAL on, turns
FLEXIBLE off, and reports `battV: null`.

## Serial format

One JSON line per second, 115200 baud:

```json
{"ts":123000,"solarV":5.120,"solarmA":84.0,"solarmW":430.0,"battV":3.912,"loadmA":61.0,"loadmW":238.0,"critical":true,"flexible":true,"reason":"battery ok: both loads on"}
```

`ts` is milliseconds since the ESP32 booted (it has no clock). The page adds the laptop receive time (`rx`). A sensor
that did not answer at boot is reported as `null`, never as a made-up number.

## Arduino IDE setup

1. Install Arduino IDE 2.x.
2. **Settings → Additional boards manager URLs**: add
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`.
3. **Tools → Board → Boards Manager**: install **esp32 by Espressif Systems**.
4. **Tools → Manage Libraries**: install **Adafruit INA219** (also installs Adafruit BusIO).
5. Open `hardware/esp32-meter/esp32-meter.ino`. Select **Tools → Board → ESP32 Dev Module** and the USB port.
6. Upload. Open **Serial Monitor** at **115200** baud to check that one JSON line arrives each second. Close the Serial
   Monitor before you click **Connect device** on the page (only one program can hold the port).
7. Start the app with `./run.sh`, open `http://127.0.0.1:8000/energy` in **Chrome or Edge** (Web Serial), click
   **Connect device** and pick the ESP32 port.

## macOS USB driver

Boards with a **CP210x** USB chip (Silicon Labs) usually work on current macOS without a driver. If no
`/dev/cu.SLAB_USBtoUART` or `/dev/cu.usbserial-*` port appears, install the Silicon Labs CP210x VCP driver. Boards with
a **CH340/CH341** chip (WCH) show as `/dev/cu.wchusbserial*` or `/dev/cu.usbserial-*`; on older macOS versions install the
WCH CH34x driver, then allow it in **System Settings → Privacy & Security**. Use a USB data cable, not a charge-only cable.

## Page settings

`config/energy.json` holds the venue latitude/longitude for the Open-Meteo forecast (null until you set it: no forecast
and no plan are used until then) and the assumptions the page shows as assumptions: the "little sun" threshold and the
voltage-to-% curve used for the battery estimate.
