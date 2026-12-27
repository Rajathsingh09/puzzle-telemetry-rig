"""Synthetic-frame tests for the T-puzzle completion check.

Frames are drawn with OpenCV: brown board, white shapes. No camera needed.
"""

import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from vision.verify import CompletionVerifier  # noqa: E402

W, H = 320, 240
BROWN = (50, 70, 100)   # BGR, V=100 -> below the white threshold
WHITE = (250, 250, 250)


def board():
    return np.full((H, W, 3), BROWN, dtype=np.uint8)


def draw_t(img, cx, cy, angle_deg=0, scale=1.0, colour=WHITE):
    """Solid T: bar 90x26, stem 30x58 (same proportions as the reference)."""
    pts = np.array([[-45, -42], [45, -42], [45, -16], [15, -16], [15, 42], [-15, 42], [-15, -16], [-45, -16]], np.float32) * scale
    theta = np.deg2rad(angle_deg)
    rot = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]], np.float32)
    pts = (pts @ rot.T + [cx, cy]).astype(np.int32)
    cv2.fillPoly(img, [pts], colour)
    return img


def jpeg(img):
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    assert ok
    return buf.tobytes()


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.verifier = CompletionVerifier({
            'reference_image': f'{self.tmp.name}/ref.jpg', 'reference_mask': f'{self.tmp.name}/ref_mask.png',
            'hsv_lower': [0, 0, 180], 'hsv_upper': [179, 45, 255],
            'morphology_kernel': 5, 'min_component_pixels': 800,
            'max_shape_score': 0.15, 'min_overlap': 0.85,
            'min_area_ratio': 0.82, 'max_area_ratio': 1.18,
        })
        self.verifier.capture_reference(jpeg(draw_t(board(), 160, 120)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_solved_t_anywhere_and_rotated_is_complete(self):
        for cx, cy, angle in [(160, 120, 0), (80, 150, 25), (230, 90, -70), (120, 110, 180)]:
            result = self.verifier.check(jpeg(draw_t(board(), cx, cy, angle)))
            self.assertEqual(result['state'], 'complete', (cx, cy, angle, result))
            self.assertLess(result['shape_score'], 0.15)

    def test_bigger_stray_object_cut_by_frame_edge_is_ignored(self):
        img = draw_t(board(), 90, 100, 15)
        cv2.rectangle(img, (170, 170), (319, 239), WHITE, -1)   # big white box poking in at the corner
        result = self.verifier.check(jpeg(img))
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(result['ignored_edge_objects'], 1)

    def test_bigger_stray_object_fully_in_frame_does_not_hijack(self):
        img = draw_t(board(), 90, 100, 15)
        cv2.rectangle(img, (190, 150), (300, 225), WHITE, -1)   # larger than the T, but a rectangle
        result = self.verifier.check(jpeg(img))
        self.assertEqual(result['state'], 'complete', result)
        self.assertEqual(result['candidates'], 2)

    def test_scattered_pieces_are_incomplete(self):
        img = board()
        cv2.rectangle(img, (40, 40), (120, 70), WHITE, -1)
        cv2.rectangle(img, (180, 150), (230, 210), WHITE, -1)
        result = self.verifier.check(jpeg(img))
        self.assertEqual(result['state'], 'incomplete', result)

    def test_lopsided_t_that_passes_hu_shape_score_is_incomplete(self):
        img = board()
        cv2.rectangle(img, (123, 78), (213, 104), WHITE, -1)  # top bar shifted, still joined to stem
        cv2.rectangle(img, (145, 104), (175, 162), WHITE, -1)
        result = self.verifier.check(jpeg(img))
        self.assertLess(result['shape_score'], 0.15)  # the original check would accept it
        self.assertEqual(result['state'], 'incomplete', result)
        self.assertLess(result['silhouette_overlap'], 0.85)

    def test_only_edge_cut_object_reports_why(self):
        img = board()
        cv2.rectangle(img, (200, 180), (319, 239), WHITE, -1)
        result = self.verifier.check(jpeg(img))
        self.assertEqual(result['state'], 'incomplete')
        self.assertIn('frame edge', result['message'])

    def test_wrong_size_t_fails_area_band(self):
        result = self.verifier.check(jpeg(draw_t(board(), 160, 120, 0, scale=0.7)))
        self.assertEqual(result['state'], 'incomplete', result)
        self.assertLess(result['area_ratio'], 0.82)

    def test_reference_capture_rejects_edge_cut_t(self):
        with self.assertRaisesRegex(ValueError, 'frame edge'):
            self.verifier.capture_reference(jpeg(draw_t(board(), 300, 120)))


if __name__ == '__main__':
    unittest.main()
