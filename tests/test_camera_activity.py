"""Exercise motion evidence, source logging, automatic finish and session races."""

import csv
import importlib.util
import sys
import time
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np
import pytest
import yaml

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
from vision.activity import MotionDetector, CameraActivityMonitor

spec = importlib.util.spec_from_file_location('activity_dashboard', SRC / 'tools/live_dashboard.py')
dashboard = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'gpiozero': Mock()}):
    spec.loader.exec_module(dashboard)

SETTINGS = yaml.safe_load((SRC / 'config.yaml').read_text(encoding='utf-8'))
CONFIG = SETTINGS['camera_activity']


def jpeg(image):
    return cv2.imencode('.jpg', image)[1].tobytes()


def image(x=None):
    result = np.full((240, 320, 3), 90, np.uint8)
    if x is not None:
        cv2.rectangle(result, (x, 80), (x + 30, 140), (250, 250, 250), -1)
    return result


def test_static_board_and_uniform_light_change_never_trigger():
    detector = MotionDetector(CONFIG, SETTINGS['completion'])
    for number in range(40):
        frame = image(90)
        if number >= 20:
            frame = np.minimum(frame.astype(np.int16) + 25, 255).astype(np.uint8)
        sample = detector.sample(jpeg(frame), number * .2)
        assert not sample['trigger']
        assert not sample['moving']


def test_sustained_piece_movement_triggers_then_quiet_settles():
    detector = MotionDetector(CONFIG, SETTINGS['completion'])
    for number in range(12):
        detector.sample(jpeg(image(50)), number * .2)
    samples = [detector.sample(jpeg(image(60 + number * 8)), 2.4 + number * .2) for number in range(8)]
    assert samples[-1]['trigger']
    for number in range(20):
        sample = detector.sample(jpeg(image(116)), 4 + number * .2)
    assert sample['state'] == 'quiet'
    assert sample['still_s'] >= 3
    assert not sample['trigger']


def test_single_movement_and_movement_outside_roi_do_not_start():
    config = {**CONFIG, 'roi': [.25, .25, .75, .75]}
    detector = MotionDetector(config, SETTINGS['completion'])
    for number in range(30):
        sample = detector.sample(jpeg(image(2 if number % 2 else None)), number * .2)
        assert not sample['moving']
        assert not sample['trigger']
    sample = detector.sample(jpeg(image(120)), 6)
    assert sample['moving'] and not sample['trigger']


def test_frozen_frame_sequence_becomes_unavailable_without_duplicate_activity():
    camera = Mock()
    camera.latest_jpeg.return_value = (jpeg(image()), 1)
    observed = []
    monitor = CameraActivityMonitor({**CONFIG, 'sample_interval_s': .01, 'max_frame_age_s': .03}, camera,
                                    lambda sample, frame: observed.append(sample), SETTINGS['completion'])
    monitor.start()
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline and not any(s['state'] == 'unavailable' for s in observed):
        time.sleep(.01)
    monitor.stop()
    assert any(s['state'] == 'unavailable' for s in observed)
    assert not any(s.get('trigger') for s in observed)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(dashboard.time, 'monotonic', clock)
    pending = []

    class DeferredThread:
        def __init__(self, target, args=(), name=None, **kwargs):
            self.target, self.args, self.name = target, args, name

        def start(self):
            if self.name != 'session-watchdog':
                pending.append((self.target, self.args))

    monkeypatch.setattr(dashboard.threading, 'Thread', DeferredThread)
    camera = Mock()
    camera.latest_jpeg.return_value = (b'frame', 1)
    journal = dashboard.SessionJournal(tmp_path)
    approach = dashboard.ApproachTracker(SETTINGS['session'], journal)
    session = dashboard.StopwatchSession(camera, Mock(), journal, approach, 600,
                                         presence_timeout_s=30, camera_activity_config=CONFIG)
    session._check_frame = Mock(return_value={'state': 'incomplete', 'candidates': 4})

    def drain():
        while pending:
            target, args = pending.pop(0)
            target(*args)

    def motion(at, moving=True, trigger=False, still_s=0):
        clock.return_value = at
        session.on_camera_activity({'state': 'moving' if moving else 'quiet', 'moving': moving,
                                    'trigger': trigger, 'still_s': still_s}, b'frame')
        drain()

    return session, clock, motion, drain, tmp_path


def rows(folder, name='sessions.csv'):
    with (folder / name).open(newline='') as source:
        return list(csv.DictReader(source))


def solved(session):
    session._check_frame.return_value = {'state': 'complete', 'shape_score': .01, 'area_ratio': 1}


def test_camera_start_then_button_finish_has_one_session_with_both_sources(rig):
    session, clock, motion, drain, data = rig
    motion(100, trigger=True)
    assert session.status()['state'] == 'running'
    assert session.status()['start_source'] == 'camera'
    motion(110, trigger=True)  # activity while running must not start another timer
    solved(session)
    clock.return_value = 120
    session.on_switch_press()
    drain()
    result = rows(data)
    assert len(result) == 1
    assert (result[0]['start_source'], result[0]['stop_source']) == ('camera', 'button')
    assert result[0]['solve_time_s'] == '20.0'
    assert result[0]['camera_motion_frames'] == '1'


def test_button_start_auto_finish_needs_three_seconds_and_resets_on_motion(rig):
    session, clock, motion, drain, data = rig
    session.on_switch_press()
    drain()
    solved(session)
    motion(110, False, still_s=1)
    motion(112, False, still_s=3)
    assert session.status()['state'] == 'running'
    motion(112.5)
    motion(114, False, still_s=1.5)
    motion(116, False, still_s=3.5)
    assert session.status()['state'] == 'running'
    motion(117, False, still_s=4.5)
    assert session.status()['state'] == 'complete'
    result = rows(data)[0]
    assert (result['start_source'], result['stop_source'], result['completed']) == ('button', 'camera', 'yes')
    motion(118, False, still_s=5.5)
    assert len(rows(data)) == 1


def test_camera_activity_prevents_sonar_absence_and_continues_beyond_benchmark(rig):
    session, clock, motion, drain, data = rig
    motion(100, trigger=True)
    for at in range(680, 751):
        motion(at)
        session.on_presence_sample({'Sensor 1': 150, 'Sensor 2': None},
                                   {'Sensor 1': 'valid', 'Sensor 2': 'out_of_range'})
        session._check_timeouts()
        assert session.status()['state'] == 'running'
    assert session.status()['baseline_exceeded']
    solved(session)
    session.on_switch_press()
    drain()
    saved = rows(data)[0]
    assert saved['solve_time_s'] == '650.0'
    assert saved['baseline_exceeded'] == 'yes'
    assert saved['post_baseline_s'] == '50.0'
    assert int(saved['post_baseline_motion_frames']) > 0


def test_no_camera_activity_or_sensor_presence_abandons_and_excludes_buffer(rig):
    session, clock, motion, drain, data = rig
    motion(100, trigger=True)
    for at in range(101, 132):
        motion(at, False, still_s=at-100)
        session.on_presence_sample({'Sensor 1': None}, {'Sensor 1': 'out_of_range'})
        session._check_timeouts()
    assert session.status()['state'] == 'ready'
    saved = rows(data)[0]
    assert saved['completed'] == 'abandoned'
    assert saved['stop_source'] == 'absence'
    assert saved['solve_time_s'] == '1.0'
    assert 'absence_buffer_excluded_s=30' in saved['notes']


def test_camera_disconnect_resets_completion_hold_and_button_still_finishes(rig):
    session, clock, motion, drain, data = rig
    motion(100, trigger=True)
    solved(session)
    motion(110, False, still_s=1)
    clock.return_value = 112
    session.on_camera_activity({'state': 'unavailable', 'moving': False}, None)
    motion(113, False, still_s=1)
    motion(115, False, still_s=3)
    assert session.status()['state'] == 'running'
    session.on_switch_press()
    drain()
    assert rows(data)[0]['stop_source'] == 'button'


def test_automatic_start_links_existing_sonar_approach_with_camera_source(rig):
    session, clock, motion, drain, data = rig
    settings = {'approach_cm':80, 'approach_hold_s':1, 'approach_reset_s':10}
    tracker = dashboard.ApproachTracker(settings, session._journal)
    clock.return_value = 95
    tracker.update({'Sensor 1':50})
    clock.return_value = 96
    tracker.update({'Sensor 1':50})
    session._approach_tracker = tracker
    motion(100, trigger=True)
    approach = rows(data, 'approaches.csv')[0]
    assert approach['engagement_source'] == 'camera'
    assert approach['session_id'] == session.status()['session_id']
    assert approach['approach_to_engagement_s'] == '5.0'


@pytest.mark.parametrize('verdict', [
    {'state': 'complete'}, {'state': 'reference_required'}, {'state': 'error'},
    {'state': 'incomplete', 'message': 'no white component detected'},
])
def test_auto_start_requires_visible_incomplete_puzzle(rig, verdict):
    session, clock, motion, drain, data = rig
    session._check_frame.return_value = verdict
    motion(100, trigger=True)
    assert session.status()['state'] == 'ready'
    assert not rows(data)
