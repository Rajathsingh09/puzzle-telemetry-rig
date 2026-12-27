# Wiring Reference — Puzzle Telemetry Rig (Phase 1)

Dual ultrasonic sensors · SH1106 OLED · Board camera

This is the current wiring reference. Code uses BCM GPIO numbers; connections below use physical header pin numbers. Both ultrasonic sensors are enabled.

## 1. Complete connections

| Device terminal | Pi physical pin | BCM / supply | Connection |
|---|---:|---|---|
| Sensor 1 VCC | 2 | 5 V | Direct |
| Sensor 1 GND | 6 | GND | Direct |
| Sensor 1 TRIG | 16 | GPIO23 | Direct |
| Sensor 1 ECHO | 18 | GPIO24 | Through its divider in §3 |
| Sensor 2 VCC | 4 | 5 V | Direct |
| Sensor 2 GND | 9 | GND | Direct |
| Sensor 2 TRIG | 11 | GPIO17 | Direct |
| Sensor 2 ECHO | 13 | GPIO27 | Through its divider in §3 |
| Limit switch NO | 26 | GPIO7 | Internal pull-up enabled |
| Limit switch COM | 20 | GND | NC remains disconnected |
| 1.3-inch SH1106 OLED VCC | 1 or 17 | 3.3 V | Never power the I2C pull-ups from 5 V |
| 1.3-inch SH1106 OLED GND | 6 or 14 | GND | Common ground |
| 1.3-inch SH1106 OLED SDA | 3 | GPIO2 / SDA1 | I2C bus 1, detected at `0x3C` |
| 1.3-inch SH1106 OLED SCL | 5 | GPIO3 / SCL1 | I2C bus 1 |
| Two-pin LED socket + | 1 | 3.3 V | Through 330 Ω resistor |
| Two-pin LED socket − | 6 | GND | Direct; LED always on |
| USB webcam | USB-A | USB | Camera index 0 |

The simple LED socket is independent and has no GPIO-controlled behavior. Do not connect the old TM1637 CLK/DIO wires to physical pins 16/18; those pins now operate Sensor 1.

### Sensor coverage geometry and calibration

The sensor centres are 23 inches / 58.42 cm apart. The required visitor zone is 30 inches / 76.20 cm wide, leaving about 3.5 inches / 8.89 cm of desired coverage outside each sensor. Aim both sensors inward so their acoustic cones overlap near the centre, but treat detection as `Sensor 1 OR Sensor 2`; requiring both would create side blind spots.

The configured `approach_cm: 80` remains provisional. At every accepted START press, the runtime stores the latest S1/S2 distances plus the mean and median nearest-sensor distance from the preceding five seconds. After at least ten real sessions, run:

```bash
cd ~/phase_1
.venv/bin/python src/tools/recommend_sensor_range.py data/sessions.csv
```

The command reports the observed distribution and a conservative starting threshold. Confirm it by standing at left, centre, and right positions before changing `approach_cm`; the recommendation never edits configuration automatically.

## 2. Header orientation

Reference view from above the Pi header, oriented with pin 1 at upper left. When looking from underneath with the pin-1 end still at the top, left and right are mirrored. Identify the socket contact that actually mates with Pi pin 1 before numbering solder pads. Printed perfboard row numbers are not Pi pin numbers.

```text
ODD physical pins                  EVEN physical pins
 1  3.3 V: LED resistor               2  5 V: Sensor 1 VCC
 3  GPIO2: OLED SDA                  4  5 V: Sensor 2 VCC
 5  GPIO3: OLED SCL                  6  GND: Sensor 1 + LED/OLED
 7  unused                           8  unused
 9  GND: Sensor 2                   10  unused
11  GPIO17: Sensor 2 TRIG           12  unused
13  GPIO27: Sensor 2 divided ECHO   14  unused
15  unused                          16  GPIO23: Sensor 1 TRIG
17  3.3 V: OLED VCC                 18  GPIO24: Sensor 1 divided ECHO
19  unused                          20  GND: switch COM
21  unused                          22  unused
23  unused                          24  unused
25  unused                          26  GPIO7: switch NO
27  unused                          28  unused
29  unused                          30  unused
31  unused                          32  unused
33  unused                          34  GND: sensor + divider
35  unused                          36  unused
37  unused                          38  unused
39  unused                          40  unused
```

“Unused” means not connected by this project; it does not imply every pin is a general-purpose signal pin. Physical pin 27 is not Sensor 2's GPIO27; physical pin 13 is GPIO27.

## 3. HC-SR04 Echo dividers

```text
Each Sensor ECHO ---[2.2 kΩ]---●---- Pi Echo GPIO
                               |
                            [3.3 kΩ]
                               |
                               +---- physical 34 / GND
```

At each junction, join the end of the 2.2 kΩ resistor, the end of the 3.3 kΩ resistor, and the wire to that sensor's Echo GPIO. S1 goes to GPIO24 / physical 18; S2 goes to GPIO27 / physical 13. At a nominal 5 V Echo, the divider produces 5 × 3.3 / (2.2 + 3.3) = 3.0 V. Never connect a 5 V Echo output directly to a GPIO.

This replaces earlier diagram values. A 2.2 kΩ series resistor with 4.7 kΩ to ground produces about 3.4 V at 5 V and is not the specified divider. Measure resistor values before assembly.

Power off before soldering or rewiring. With the Pi and modules disconnected, verify each intended connection and check for accidental bridges between supply, ground, and signal pads.

## 4. Limit switch

```text
NO  -------------------- physical 26 / GPIO7
COM -------------------- physical 20 / GND
NC  -------------------- disconnected
```

Software uses an internal pull-up and 0.05 s debounce. Released = HIGH/open; pressed = LOW/connected to GND. The action is chosen on release: a short press starts/checks the puzzle, while a hold of at least two seconds records a player handoff and keeps the group timer running.

Physical pin 26 is also SPI0 CE1 (GPIO7). Do not assign it to an active SPI device while it is used as the switch input.

## 5. Display and LED

The old four-digit TM1637 connection is retired. Its former CLK/DIO pins, physical 16/18, are required by Sensor 1. The active replacement is the SH1106 OLED on the Pi's dedicated I2C pins 3/5.

```text
OLED VCC -> physical 1 or 17 (3.3 V)
OLED GND -> physical 6 or 14 (GND)
OLED SDA -> physical 3 (GPIO2 / SDA1)
OLED SCL -> physical 5 (GPIO3 / SCL1)
```

```text
physical 1 / 3.3 V ---[330 Ω]--- LED +
physical 6 / GND --------------- LED −
```

The LED's long leg is normally the anode (+); verify the component's markings if its legs have been cut. This indicator stays on while the 3.3 V rail is powered. The two-pin socket cannot substitute for the TM1637's four connections.

## 6. Live verification and diagnostics

Use the running dashboard first; it owns the GPIO pins. Do not start a second GPIO test process alongside it.

- Confirm diagnostics show Sensor 1 TRIG GPIO23 / ECHO GPIO24.
- Confirm diagnostics show Sensor 2 TRIG GPIO17 / ECHO GPIO27.
- Press and release the switch: recent events should show both transitions.
- During timing, hold the switch for at least two seconds and release it: recent events should show `HANDOFF`, the OLED should show `NEXT PLAYER`, attempt number should increment, and the group time must not reset.
- With an incomplete puzzle, start timing and make two unsuccessful stop attempts, separated by at least three seconds. Each should show NOT DONE briefly and then the advancing timer.
- A new check increments session feedback_revision even if its result matches the previous check. Browser preview and physical display use the same renderer.
- Verify Sensor 1 against a flat target 20–50 cm away. An out_of_range result is not a passing distance test.
- The dashboard display preview and the SH1106 OLED are driven by the same session state.

For an isolated hardware test, stop puzzle-dashboard.service first, and restart it when finished. Test both sensors against a flat target 20–50 cm away.
