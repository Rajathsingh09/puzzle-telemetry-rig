# Puzzle Telemetry Rig

A visitor walks past a puzzle. A second visitor stops and moves a piece. A minute later a friend takes over. **How many games was that, and whose time should the exhibit record?**

![Illustration of the puzzle rig with a board camera, two distance sensors and a handoff button](docs/figures/puzzle-rig.svg)

**One game, two attempts, one running clock** if the players signal the handoff. The passerby can register as a separate approach. The rig observes what happens at the board without trying to identify the players.

[Try the software](#try-it-without-a-pi) · [Build the rig](docs/setup.md) · [Wiring](docs/wiring.md) · [Bench checklist](docs/bench-check.md)

## Why a stopwatch fell short

The first build paired one ultrasonic sensor with a button and a four-digit timer. It could time a game when someone pressed the button. But what if a visitor simply started playing? What if the next person finished the puzzle?

The second build added a sensor to cover more of the table. That helped with presence, but standing near a puzzle tells us very little about playing it. The current build gives the camera a narrow job. It watches the **white pieces on the brown board** for movement and checks the shape they make.

## One game, step by step

![Timeline of approach, start, a player handoff and finish. Side paths show a pass-by and a walkaway.](docs/figures/one-game.svg)

| Moment on the gallery floor | Decision in the rig |
|---|---|
| Someone pauses at the table | Either sensor can open an approach after 1 second within 80 cm. Ten seconds clear closes an unplayed approach. |
| They start moving pieces | The camera looks for sustained movement spanning at least 1.4 seconds on a visible, incomplete puzzle. A short press can also start the clock. |
| A friend takes over | Hold the button for 2 seconds and release. The rig saves the first attempt and keeps the group clock running. |
| They finish the T | Press for a check or leave the solution stable for 3 seconds. Automatic starts pause for 10 seconds after a solve so the board can be reset. |
| They leave mid-game | After 30 seconds with nobody in range and no board activity, the rig records a walkaway and subtracts the waiting period. Active play can continue past 10 minutes. |

## How the camera decides

A large white object can be a sleeve, a sheet of paper or the T itself. Picking the biggest white region would let the wrong object decide the result.

![Three synthetic verification examples showing a rotated T, a T with a larger rectangle, and a lopsided T that fails the overlap test](docs/figures/vision-check.svg)

OpenCV isolates white regions, skips objects cut off by the frame and compares each candidate with a solved reference. A rotated T can pass even when a larger white rectangle sits beside it.

**The third example explains why the extra check matters.** The lopsided T has the right area and its contour score of 0.0743 passes the 0.15 cutoff. But its silhouette overlaps the reference by only **83%**, below the required **85%**. The clock keeps running.

The illustrations trace three [synthetic test frames](tests/test_verify.py). The percentages are overlap scores from those frames. They measure how closely each shape fits the reference. Field accuracy still depends on lighting, camera position and a clear view of the pieces.

## What happens to the data

The Raspberry Pi 4 runs the dashboard and game logic locally. An SH1106 OLED shows the timer and feedback. The operator can see the camera, sensor readings and game state in a browser on the Pi.

| Engineering question | Where to look |
|---|---|
| Which pins, thresholds and timers control the rig? | [Configuration](src/config.yaml) · [Wiring](docs/wiring.md) |
| What starts a game and what counts as solved? | [Motion detector](src/vision/activity.py) · [Shape verifier](src/vision/verify.py) |
| How do the sensor readings, button and display agree? | [Dashboard and game logic](src/tools/live_dashboard.py) · [OLED](src/display/oled.py) |
| What survives a restart? | The [SQLite journal](src/datalog/journal.py) saves the outcome and final attempt together, marks unfinished games as interrupted on restart and retries failed CSV exports. |
| Which games belong in the analysis? | The [funnel](src/datalog/funnel.py) matches approaches to sessions, tracks handoffs and separates unresolved outcomes. |

An approach is an encounter. A group may register once, a returning person may register again and a handoff depends on someone holding the button. **These counts cannot tell you how many unique people visited.**

## Try it without a Pi

Run the software tests with Python 3.11 or newer in a fresh virtual environment. The tests use simulated inputs and temporary records.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The reviewed build passed **79 software tests**. For a physical build, follow the [Pi setup guide](docs/setup.md), then try the [gallery scenarios](docs/bench-check.md) under real lighting. The 80 cm range is a starting point for calibration.

## Data boundaries

The dashboard shows a live view. An operator can save a solved-board reference locally. Timing, distance and game records remain on the machine. Keep the camera aimed at the board, restrict access to the dashboard and set a retention policy for your installation.

This repository includes the code, illustrations and synthetic tests. It excludes field records, camera captures, operational backups and site connection details.
