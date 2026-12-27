# Puzzle Telemetry Rig

A visitor walks past a puzzle. A second visitor stops and moves a piece. A minute later a friend takes over. **How many games was that, and whose time should the exhibit record?**

[![The proposal follows four moments in the exhibit, from approach to start, play and outcome.](docs/figures/interaction.png)](docs/field/puzzle-rig-project-proposal-2026-11-11.pdf)

**One game, two attempts, one running clock** if the players signal the handoff. The passerby can register as a separate approach. The rig observes what happens at the board without trying to identify the players.

[Architecture](#system-architecture-and-data-flow) · [Results](#what-happened-at-the-exhibit) · [Try the software](#try-it-without-a-pi) · [Build the rig](docs/setup.md) · [Wiring](docs/wiring.md) · [Bench checklist](docs/bench-check.md)

## System architecture and data flow

The Raspberry Pi 4 runs the game locally. The sensor pair detects an approach, the camera checks the board and the red button lets a group signal a handoff.

[![Two distance sensors, a button and a camera feed the controller. It drives the OLED and dashboard and stores games in SQLite.](docs/figures/system.png)](docs/field/puzzle-rig-edge-case-design-2026-11-26.pdf)

[Deployed design, 26 November · pp. 1–3](docs/field/puzzle-rig-edge-case-design-2026-11-26.pdf) · [Sensor coverage](docs/field/visitor-sensor-zones.pdf) · [Current wiring](docs/wiring.md)

<details>
<summary>Earlier architecture and system flow · revisions 3 and 4</summary>

These diagrams show earlier pin assignments, timing rules and CSV storage. Use the [active wiring](docs/wiring.md) and [configuration](src/config.yaml) for a build.

[![Historical revision 3 diagram showing button checks, timing and session closure.](docs/figures/architecture-v3.png)](docs/architecture.pdf)

[Original session flow and bench wiring · revision 3](docs/architecture.pdf)

[![Historical revision 4 hardware, approach tracking and CSV logging.](docs/figures/flow-v4.png)](docs/current-system-flow.pdf)

[Original system flow, recorded fields and edge cases · revision 4](docs/current-system-flow.pdf)

</details>

## What happened at the exhibit?

[![Of 336 approaches, 141 had a linked start. The rig recorded 52 solves and 89 abandonments.](docs/figures/results.png)](docs/field/puzzle-rig-phase1-review-2026-11-19.pdf)

Between 30 October and the 19 November 2026 snapshot, **42% of 336 approaches led to a linked game**. Of those 141 games, **52 ended in a recorded solve**. The 24 handoffs explain why the same 141 games produced 165 attempts.

An approach can include a group, a repeat visit or a test. A sensor blind spot can also cause an early closure. The records alone cannot tell us why someone stopped.

[How to read the data](docs/field/puzzle-rig-data-explained-one-page.pdf) · [5 November snapshot](docs/field/puzzle-rig-visitor-funnel-2026-11-05.pdf) · [Full five-page review · 19 November](docs/field/puzzle-rig-phase1-review-2026-11-19.pdf)

These reports cover overlapping periods. Treat each as a separate snapshot.

## Why a stopwatch fell short

The first build paired one ultrasonic sensor with a button and a four-digit timer. It could time a game when someone pressed the button. But what if a visitor simply started playing? What if the next person finished the puzzle?

The second build added a sensor to cover more of the table. That helped with presence, but standing near a puzzle tells us very little about playing it. The current build gives the camera a narrow job. It watches the **white pieces on the brown board** for movement and checks the shape they make.

## One game, step by step

<details>
<summary>View the original visitor poster</summary>

<a href="docs/field/visitor-instructions-board-v1.png"><img src="docs/field/visitor-instructions-board-v1.png" alt="Original visitor instructions for the four-piece T puzzle, including the two-second handoff" width="340"></a>

</details>

[Original visitor poster](docs/field/visitor-instructions-board-v1.png) · [20 × 40 cm instruction card](docs/field/puzzle-rig-visitor-instructions-20x40cm.pdf)

The original card describes a ten-minute limit. The later build can extend an active game.

| Moment on the gallery floor | Decision in the rig |
|---|---|
| Someone pauses at the table | Either sensor can open an approach after 1 second within 80 cm. Ten seconds clear closes an unplayed approach. |
| They start moving pieces | The camera looks for sustained movement spanning at least 1.4 seconds on a visible, incomplete puzzle. A short press can also start the clock. |
| A friend takes over | Hold the button for 2 seconds and release. The rig saves the first attempt and keeps the group clock running. |
| They finish the T | Press for a check or leave the solution stable for 3 seconds. Automatic starts pause for 10 seconds after a solve so the board can be reset. |
| They leave mid-game | After 30 seconds with nobody in range and no board activity, the rig records a walkaway and subtracts the waiting period. Active play can continue past 10 minutes. |

## How the camera decides

A large white object can be a sleeve, a sheet of paper or the T itself. Picking the biggest white region would let the wrong object decide the result.

[![Early vision design comparing the outlines of a solved T, scattered pieces and an almost complete T.](docs/figures/vision.png)](docs/t-puzzle-verify-algorithm.pdf)

[Original illustrated verification algorithm](docs/t-puzzle-verify-algorithm.pdf) · The early diagram uses tan pieces. The active build uses white pieces and adds a silhouette overlap check.

OpenCV isolates white regions, skips objects cut off by the frame and compares each candidate with a solved reference. A rotated T can pass even when a larger white rectangle sits beside it.

**A test with a shifted top bar shows why the extra check matters.** The lopsided T has the right area and its contour score of 0.0743 passes the 0.15 cutoff. But its silhouette overlaps the reference by only **83%**, below the required **85%**. The clock keeps running.

The percentages come from the [synthetic camera tests](tests/test_verify.py). They measure how closely each shape fits the reference. Field accuracy still depends on lighting, camera position and a clear view of the pieces.

## What happens to the data

The controller saves a handoff before the next attempt starts. The final attempt and its outcome are saved together. After a restart, an unfinished game is marked interrupted.

[![An accepted start reserves one ID. Handoffs and the outcome are committed before export. Failed exports can be retried.](docs/figures/storage.png)](docs/field/puzzle-rig-edge-case-design-2026-11-26.pdf)

[Data flow, recovery and reporting · pp. 4–5 of the deployed design](docs/field/puzzle-rig-edge-case-design-2026-11-26.pdf)

| Engineering question | Where to look |
|---|---|
| Which pins, thresholds and timers control the rig? | [Configuration](src/config.yaml) · [Wiring](docs/wiring.md) |
| What starts a game and what counts as solved? | [Motion detector](src/vision/activity.py) · [Shape verifier](src/vision/verify.py) |
| How do the sensor readings, button and display agree? | [Dashboard and game logic](src/tools/live_dashboard.py) · [OLED](src/display/oled.py) |
| What survives a restart? | The [SQLite journal](src/datalog/journal.py) stores game records and retries failed CSV exports. |
| Which games belong in the analysis? | The [funnel](src/datalog/funnel.py) matches approaches to sessions, tracks handoffs and separates unresolved outcomes. |

An approach is an encounter. A group may register once, a returning person may register again and a handoff depends on someone holding the button. **These counts cannot tell you how many unique people visited.**

## Try it without a Pi

Run the software tests with Python 3.11 or newer in a fresh virtual environment. The tests use simulated inputs and temporary records.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The reviewed build passed **79 software tests**. For a physical build, follow the [Pi setup guide](docs/setup.md), then try the [gallery scenarios](docs/bench-check.md) under real lighting. The 80 cm range is a starting point for calibration.

## Original proposals

[9 November proposal](docs/field/puzzle-rig-project-proposal-2026-11-09.pdf) · [11 November revision](docs/field/puzzle-rig-project-proposal-2026-11-11.pdf) · [Proposed Phase 2 voice experiment](docs/field/puzzle-rig-phase2-experiment-design.pdf)

## Data boundaries

The dashboard shows a live view. An operator can save a solved-board reference locally. Timing, distance and game records remain on the machine. Keep the camera aimed at the board, restrict access to the dashboard and set a retention policy for your installation.

This repository includes code, illustrations, synthetic tests and aggregate results. It excludes individual session records, camera captures, operational backups and site connection details.
