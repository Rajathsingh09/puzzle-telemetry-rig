# Bench check

Follow the [setup guide](setup.md) first. Use these expected outcomes to check your own installation.

## Before you start

- Open the local dashboard.
- Use the lighting the station will have on the floor. Blind spots, occlusion and lighting all affect detection.
- The station counts encounters. It cannot distinguish individual visitors.

## Checklist

1. **Reference capture** Lay the solved T fully in view and press Save solved T reference.
2. **Check current puzzle** Press Check current puzzle and expect a match. Scramble the pieces and expect no match. Slide a piece half out of frame and expect the clipped shape to be rejected.
3. **Presence capture** Stand at each marked position for five seconds before selecting its matching control, Capture LEFT, CENTRE or RIGHT.
4. **Pass-by** Cross the detection zone in less than a second and expect no approach. Stand inside 80 cm for over 1 second and expect an approach. Step away and expect it to end after 10 seconds clear.
5. **Start** Press the button, or move the white pieces for about 1.4 seconds with an incomplete board visible. Either should start the clock.
6. **Handoff** Hold the button for 2 seconds and release. The group clock should keep running.
7. **Solve** Hold the finished T still for 3 seconds and expect an automatic finish. Repeat with a button press to request verification. Camera starts stay suppressed for 10 seconds after a solve.
8. **Walkaway** Start a session, step out of range and leave the pieces untouched. Expect a walkaway after 30 seconds of absence with a quiet camera.
9. **Recovery** Do not pull power. Run `python -m pytest tests/test_session_journal.py tests/test_presence_abandonment.py` from the project root instead.

Journal recovery checks live in [test_session_journal.py](../tests/test_session_journal.py). Walkaway timing checks live in [test_presence_abandonment.py](../tests/test_presence_abandonment.py).

Ten minutes is a benchmark only, and activity can continue past it.

## Worked example

This example uses invented times and assumes the sensors report absence immediately.

| Time | Event |
|---|---|
| 0 s | Session starts |
| 40 s | Visitor steps out of range and the board stays still |
| 70 s | Walkaway confirmed after the 30 second grace period |

Recorded elapsed time is 40 seconds. The 30 seconds of waiting are subtracted, so 70 minus 30 leaves 40.
