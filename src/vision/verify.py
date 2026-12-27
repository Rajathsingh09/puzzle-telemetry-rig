"""Position- and rotation-independent T-puzzle completion check.

The checker segments the white puzzle pieces, then compares candidate blobs
with the saved solved-T reference by contour shape, area, and silhouette overlap.

Robustness rules (16 Sep 2026):
  * EVERY white blob above the minimum size is a candidate — not just the
    largest — so a bigger stray white object (paper, box, sleeve) cannot
    hijack the decision.
  * A blob touching the frame edge is ignored: it is cut off, so its outline
    and area are meaningless. The T must be fully inside the camera view.
  * A candidate must pass shape, area, and rotated silhouette-overlap checks;
    its scores are reported for calibration.
It does not identify individual pieces.
"""

import threading
import time
from pathlib import Path

import cv2
import numpy as np


class CompletionVerifier:
    """Save a solved reference and compare current white-shape masks to it."""

    def __init__(self, config: dict):
        self._reference_path = Path(config["reference_image"])
        self._mask_path = Path(config["reference_mask"])
        self._lower_hsv = np.array(config["hsv_lower"], dtype=np.uint8)
        self._upper_hsv = np.array(config["hsv_upper"], dtype=np.uint8)
        self._kernel_size = config["morphology_kernel"]
        self._min_component_pixels = config["min_component_pixels"]
        self._max_shape_score = config["max_shape_score"]
        self._min_overlap = config.get("min_overlap", 0.85)
        self._min_area_ratio = config["min_area_ratio"]
        self._max_area_ratio = config["max_area_ratio"]
        self._lock = threading.Lock()
        self._reference_mask = self._load_reference_mask()
        self._last_result = {"state": "reference_ready" if self._reference_mask is not None else "reference_required"}

    def _load_reference_mask(self) -> np.ndarray | None:
        if not self._mask_path.exists():
            return None
        mask = cv2.imread(str(self._mask_path), cv2.IMREAD_GRAYSCALE)
        return mask if mask is not None else None

    def _decode(self, jpeg: bytes) -> np.ndarray:
        image = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("could not decode the current camera frame")
        return image

    def _mask(self, image: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, self._lower_hsv, self._upper_hsv)
        kernel = np.ones((self._kernel_size, self._kernel_size), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    def _components(self, mask: np.ndarray) -> list[tuple[np.ndarray, int, bool]]:
        """Every blob above the minimum size as (component_mask, pixels, touches_frame_edge)."""
        height, width = mask.shape
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        found = []
        for index in range(1, count):
            left, top, box_w, box_h, pixels = (int(v) for v in stats[index])
            if pixels < self._min_component_pixels:
                continue
            touches_edge = left <= 0 or top <= 0 or left + box_w >= width or top + box_h >= height
            component = np.where(labels == index, 255, 0).astype(np.uint8)
            found.append((component, pixels, touches_edge))
        return found

    def _largest_component(self, mask: np.ndarray, require_in_frame: bool = True) -> tuple[np.ndarray, int]:
        """Largest usable blob — used for the reference, which must be a single fully visible T."""
        components = self._components(mask)
        if not components:
            raise ValueError("no white component detected (or all below the minimum size)")
        in_frame = [c for c in components if not c[2]]
        if not in_frame:
            if require_in_frame:
                raise ValueError("white object found but it is cut off by the frame edge - move it fully into view")
            in_frame = components
        component, pixels, _ = max(in_frame, key=lambda c: c[1])
        return component, pixels

    @staticmethod
    def _contour(component: np.ndarray) -> np.ndarray:
        contours, _ = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            raise ValueError("could not find a contour")
        return max(contours, key=cv2.contourArea)

    @staticmethod
    def _normalise(component: np.ndarray) -> np.ndarray:
        """Put a silhouette at a common scale and centre without changing its proportions."""
        ys, xs = np.nonzero(component)
        cx, cy = float(xs.mean()), float(ys.mean())
        radius = float(np.hypot(xs - cx, ys - cy).max())
        if radius <= 0:
            raise ValueError("white component is too small to compare")
        scale = 92.0 / radius
        transform = np.array([[scale, 0, 128 - scale * cx], [0, scale, 128 - scale * cy]], dtype=np.float32)
        return cv2.warpAffine(component, transform, (256, 256), flags=cv2.INTER_NEAREST)

    @classmethod
    def _best_overlap(cls, reference: np.ndarray, candidate: np.ndarray) -> float:
        """Compare full white silhouettes while allowing the solved T to rotate."""
        target = cls._normalise(reference) > 0
        moving = cls._normalise(candidate)
        best = 0.0
        for degrees in range(0, 360, 5):
            rotated = cv2.warpAffine(
                moving, cv2.getRotationMatrix2D((128, 128), degrees, 1),
                (256, 256), flags=cv2.INTER_NEAREST,
            ) > 0
            union = np.count_nonzero(target | rotated)
            if union:
                best = max(best, float(np.count_nonzero(target & rotated) / union))
        return best

    def capture_reference(self, jpeg: bytes) -> dict:
        """Store a board-only solved-T reference and its segmentation mask."""
        image = self._decode(jpeg)
        mask = self._mask(image)
        _, pixels = self._largest_component(mask)

        self._reference_path.parent.mkdir(parents=True, exist_ok=True)
        self._mask_path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(self._reference_path), image):
            raise OSError(f"could not write {self._reference_path}")
        if not cv2.imwrite(str(self._mask_path), mask):
            raise OSError(f"could not write {self._mask_path}")

        with self._lock:
            self._reference_mask = mask
            self._last_result = {
                "state": "reference_saved",
                "reference_component_pixels": pixels,
                "captured_at": time.strftime("%H:%M:%S"),
            }
            return self._last_result.copy()

    def _evaluate(self, reference: np.ndarray, image: np.ndarray) -> dict:
        # An existing reference that happens to touch the edge stays usable.
        reference_component, reference_pixels = self._largest_component(reference, require_in_frame=False)
        reference_contour = self._contour(reference_component)

        candidates = self._components(self._mask(image))
        if not candidates:
            raise ValueError("no white component detected")
        in_frame = [c for c in candidates if not c[2]]
        if not in_frame:
            raise ValueError("white object(s) found but all are cut off by the frame edge")

        scored = []
        for component, pixels, _ in in_frame:
            shape_score = float(cv2.matchShapes(reference_contour, self._contour(component), cv2.CONTOURS_MATCH_I1, 0.0))
            area_ratio = pixels / reference_pixels
            overlap = self._best_overlap(reference_component, component) if self._min_area_ratio <= area_ratio <= self._max_area_ratio else 0.0
            scored.append((shape_score, area_ratio, overlap))
        in_band = [s for s in scored if self._min_area_ratio <= s[1] <= self._max_area_ratio]
        passing = [s for s in in_band if s[0] <= self._max_shape_score and s[2] >= self._min_overlap]
        best_shape, best_ratio, best_overlap = max(passing, key=lambda s: s[2]) if passing else min(in_band or scored, key=lambda s: s[0])
        complete = bool(passing)
        return {
            "state": "complete" if complete else "incomplete",
            "shape_score": round(best_shape, 4),
            "area_ratio": round(best_ratio, 3),
            "silhouette_overlap": round(best_overlap, 3),
            "candidates": len(in_frame),
            "ignored_edge_objects": len(candidates) - len(in_frame),
            "checked_at": time.strftime("%H:%M:%S"),
        }

    def check(self, jpeg: bytes) -> dict:
        """Return the current T-puzzle completion decision and interpretable scores."""
        with self._lock:
            reference = None if self._reference_mask is None else self._reference_mask.copy()
        if reference is None:
            result = {"state": "reference_required"}
        else:
            try:
                image = self._decode(jpeg)
            except ValueError as exc:
                result = {"state": "error", "message": str(exc)}
            else:
                try:
                    result = self._evaluate(reference, image)
                except ValueError as exc:
                    result = {"state": "incomplete", "candidates": 0, "message": str(exc),
                              "checked_at": time.strftime("%H:%M:%S")}

        with self._lock:
            self._last_result = result
            return result.copy()

    def status(self) -> dict:
        with self._lock:
            return {
                "reference_saved": self._reference_mask is not None,
                "last_result": self._last_result.copy(),
            }
