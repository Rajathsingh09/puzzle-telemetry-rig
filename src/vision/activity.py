"""Puzzle-area motion evidence. Frames are processed in memory and never saved."""

import threading
import time
from collections import deque

import cv2
import numpy as np


class MotionDetector:
    def __init__(self, config, piece_config):
        self.config = config
        self._piece_lower = np.array(piece_config['hsv_lower'], dtype=np.uint8)
        self._piece_upper = np.array(piece_config['hsv_upper'], dtype=np.uint8)
        self._noise_kernel = np.ones((3, 3), np.uint8)
        self.reset()

    def reset(self):
        self._previous = None
        self._previous_pieces = None
        self._began = None
        self._last_motion = None
        self._recent = deque()

    def sample(self, jpeg, now):
        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError('camera frame could not be decoded')
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = self.config['roi']
        crop = frame[int(y1 * height):int(y2 * height), int(x1 * width):int(x2 * width)]
        image = cv2.resize(crop, (320, 240))
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        pieces = cv2.inRange(hsv, self._piece_lower, self._piece_upper)
        pieces = cv2.morphologyEx(pieces, cv2.MORPH_OPEN, self._noise_kernel).astype(bool)
        prior_pieces, self._previous_pieces = self._previous_pieces, pieces
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        if self._previous is None:
            self._previous = gray
            self._began = now
            self._last_motion = now
            return self._result('warming_up', False, 0, 0, False)
        # Subtract the common brightness shift before measuring local movement.
        difference = gray.astype(np.int16) - self._previous.astype(np.int16)
        self._previous = gray
        shift = float(np.median(difference))
        if abs(shift) >= self.config['pixel_threshold']:
            self._recent.clear()
            return self._result('lighting_changed', False, 0, max(0, now - self._last_motion), False)
        difference = np.abs(difference - shift)
        mask = (difference >= self.config['pixel_threshold']).astype(np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._noise_kernel)
        ratio = float(np.count_nonzero(mask) / mask.size)
        if ratio >= self.config['scene_change_ratio']:
            self.reset()
            return self._result('scene_changed', False, ratio, 0, False)
        warming = now - self._began < self.config['warmup_s']
        moving = not warming and ratio >= self.config['min_motion_ratio']
        if moving:
            self._last_motion = now
        # Auto-start needs sustained movement of the puzzle's white pixels.
        # General motion still keeps an existing game alive.
        minimum = self.config['min_piece_change_ratio'] * pieces.size
        piece_moved = (moving and np.count_nonzero(pieces & ~prior_pieces) >= minimum
                       and np.count_nonzero(prior_pieces & ~pieces) >= minimum)
        if self._recent and now - self._recent[-1] > self.config['start_max_gap_s']:
            self._recent.clear()
        if piece_moved:
            self._recent.append(now)
        while self._recent and now - self._recent[0] > self.config['start_window_s']:
            self._recent.popleft()
        trigger = (piece_moved and len(self._recent) >= self.config['start_motion_samples']
                   and now - self._recent[0] + 1e-9 >= self.config['start_min_span_s'])
        return self._result('warming_up' if warming else 'moving' if moving else 'quiet', moving, ratio,
                            max(0, now - self._last_motion), trigger)

    @staticmethod
    def _result(state, moving, ratio, still_s, trigger):
        return {'state': state, 'moving': moving, 'motion_ratio': round(ratio, 5),
                'still_s': still_s, 'trigger': trigger}


class CameraActivityMonitor:
    def __init__(self, config, camera, on_sample, piece_config):
        self.config, self.camera, self.on_sample = config, camera, on_sample
        self._piece_config = piece_config
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._status = {'state': 'disabled' if not config.get('enabled') else 'starting', 'moving': False}

    def start(self):
        if not self.config.get('enabled'):
            return
        self._thread = threading.Thread(target=self._run, name='camera-activity', daemon=True)
        self._thread.start()

    def _run(self):
        detector = MotionDetector(self.config, self._piece_config)
        last_sequence, last_new = None, None
        while not self._stop.is_set():
            now = time.monotonic()
            jpeg, sequence = self.camera.latest_jpeg(max_age_s=self.config['max_frame_age_s'])
            if jpeg is None or sequence == last_sequence:
                if last_new is None or now - last_new > self.config['max_frame_age_s']:
                    detector.reset()
                    sample = {'state': 'unavailable', 'moving': False, 'trigger': False,
                              'still_s': 0, 'motion_ratio': 0}
                    self._publish(sample, None)
                self._stop.wait(self.config['sample_interval_s'])
                continue
            if last_new is not None and now - last_new > self.config['max_frame_age_s']:
                detector.reset()
            last_sequence, last_new = sequence, now
            try:
                sample = detector.sample(jpeg, now)
                self._publish(sample, jpeg)
            except Exception as exc:
                detector.reset()
                self._publish({'state': 'error', 'moving': False, 'trigger': False,
                               'still_s': 0, 'motion_ratio': 0, 'message': str(exc)}, None)
            self._stop.wait(self.config['sample_interval_s'])

    def _publish(self, sample, jpeg):
        with self._lock:
            self._status = sample.copy()
        self.on_sample(sample, jpeg)

    def status(self):
        with self._lock:
            return {**self._status, 'roi': self.config['roi'],
                    'completion_hold_s': self.config['completion_hold_s']}

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
