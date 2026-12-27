# Build and calibrate the rig

[Case study](../README.md) · [Pin map](wiring.md) · [Bench checklist](bench-check.md)

## Pick a starting point

For software only, follow the [workstation test instructions](../README.md#try-it-without-a-pi). To see the verification tests by name, run `python -m pytest tests/test_verify.py -v`. This uses synthetic frames. You can test game logic without opening a webcam or connecting GPIO.

For a working exhibit, use a Raspberry Pi 4 with Raspberry Pi OS and Python 3.11 or newer, a USB webcam, two HC-SR04 sensors with individual echo dividers, a normally open switch and an SH1106 128 × 64 I²C OLED. Use a fixed brown board and white T-puzzle pieces. The overhead frame must include the entire playing area.

## Prepare the Pi

1. Read the [wiring reference](wiring.md) before connecting hardware. Disconnect power before wiring. Verify each Echo divider and check for shorts.
2. Enable I²C under **Interface Options** in `sudo raspi-config`. Keep SPI disabled when using GPIO7 for the switch. Confirm the correct camera index and the OLED bus and address in [config.yaml](../src/config.yaml).
3. Use a dedicated directory under your Pi user's home with no spaces in its path. The example below assumes a fresh install. If a dashboard already runs here, back up the data and service configuration before replacing anything.

```sh
git clone https://github.com/Rajathsingh09/puzzle-telemetry-rig.git ~/phase_1
cd ~/phase_1
sudo usermod -aG i2c "$(id -un)"
```

Log out and back in so the group change takes effect. From the normal desktop account run the installer via sudo.

```sh
cd ~/phase_1
sudo bash deploy/install-on-pi.sh
```

The [installer](../deploy/install-on-pi.sh) installs the Pi GPIO and OpenCV packages, creates a virtual environment with access to system packages, adds the user to the GPIO and video groups, changes ownership of this directory and installs and starts `puzzle-dashboard.service`. It writes the actual account and directory into the unit. The [example unit](../deploy/puzzle-dashboard.service) shows its structure. No browser autostart is required.

## Verify and calibrate

```sh
systemctl status puzzle-dashboard.service --no-pager
curl -fsS http://127.0.0.1:8000/api/status | python3 -m json.tool
```

1. Open [the local dashboard](http://127.0.0.1:8000/) on the Pi. Keep it bound to loopback. It provides a camera feed and calibration controls. Do not expose this port to the internet.
2. Confirm both distance readings and the switch transitions. If the camera fails, check the device index, permissions and whether another process owns it. If the display is blank, check I²C, device address and group membership.
3. Fit the entire solved T in the frame under normal exhibit lighting. Remove hands and other objects, then select **Save solved T reference**. Use **Check current puzzle** on a solved and a scrambled board. Repeat calibration after changing the camera angle, lighting or puzzle.
4. Follow the [bench checklist](bench-check.md) before counting visitor sessions. A responding HTTP endpoint alone cannot verify the hardware.

## Operate and inspect

The service runs [live_dashboard.py](../src/tools/live_dashboard.py) from the project root. The old `src/main.py` is a legacy stub. Keep only one process in control of the hardware. After a configuration edit run `sudo systemctl restart puzzle-dashboard.service` between games.

```sh
journalctl -u puzzle-dashboard.service -n 50 --no-pager
cd ~/phase_1
.venv/bin/python src/datalog/funnel.py data
```

The local `data/` directory holds the SQLite journal, exports, calibration and reference files. The funnel reads a database snapshot when available and supports CSV inputs. A restart marks interrupted games for analysis. It cannot recreate missing play time. Keep test data separate from field observations.

For an optional fullscreen view on a Pi desktop, edit the path in the [autostart template](../deploy/puzzle-kiosk.desktop) to match the real home directory. Install Chromium, then place the adjusted file in `~/.config/autostart/`. The [launcher](../deploy/kiosk-launch.sh) waits for the local dashboard. This view contains operator controls.
