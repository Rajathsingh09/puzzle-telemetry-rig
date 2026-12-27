import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from display.oled import OLEDSessionRenderer, render_text


def test_oled_buffer_has_sh1106_frame_size():
    assert len(render_text("START\nPUZZLE")) == 1024


def test_oled_session_messages_and_timer():
    renderer = OLEDSessionRenderer(result_hold_s=20, notice_s=2.4)
    assert renderer.render({"state": "ready"}, 0)["text"] == "START\nPUZZLE"
    assert renderer.render({"state": "running", "elapsed_s": 61}, 1)["text"] == "01:01"
    session = {
        "state": "running",
        "elapsed_s": 62,
        "message": "Puzzle is incomplete - timer continues.",
        "feedback_revision": 1,
    }
    assert renderer.render(session, 10)["text"] == "NOT\nDONE"
    assert renderer.render(session, 13)["text"] == "01:02"


def test_oled_complete_includes_frozen_time():
    renderer = OLEDSessionRenderer(result_hold_s=20)
    frame = renderer.render({"state": "complete", "elapsed_s": 83}, 0)
    assert frame["text"] == "DONE\n01:23"


def test_oled_timeout_returns_to_start_and_handoff_is_visible():
    renderer = OLEDSessionRenderer(result_hold_s=20, notice_s=2.4)
    timed_out = {"state": "ready", "message": "Previous session timed out after 10 min"}
    assert renderer.render(timed_out, 0)["text"] == "TIME\nOUT"
    assert renderer.render(timed_out, 21)["text"] == "START\nPUZZLE"

    handoff = {"state": "running", "elapsed_s": 90, "message": "Next player - attempt 2",
               "feedback_revision": 2}
    assert renderer.render(handoff, 30)["text"] == "NEXT\nPLAYER"
    assert renderer.render(handoff, 33)["text"] == "01:30"
