"""@brief Local color-and-shape calibration for the camera puppy demo."""

from dataclasses import dataclass
from math import hypot


# Preview regions are normalized so the UI can draw the same guides at any size.
PROP_GUIDES = {
    "treat": (.39, .36, .61, .64),
    "stick": (.43, .25, .57, .75),
}


@dataclass(frozen=True, slots=True)
class PropObservation:
    """@brief One recognized prop and its normalized preview bounding box."""

    kind: str
    raised: bool
    bounds: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class _Calibration:
    lab: object
    radius: float


class PropTracker:
    """@brief Recognize the operator's two props after explicit local calibration."""

    def __init__(self, cv2, numpy):
        self._cv2 = cv2
        self._np = numpy
        self._calibrations = {}
        self._background = None

    def _lab(self, rgb):
        return self._cv2.cvtColor(rgb, self._cv2.COLOR_RGB2LAB).astype(self._np.float32)

    def _distance(self, colors, reference):
        return self._np.linalg.norm(colors - reference, axis=2)

    def calibrate(self, kind: str, rgb) -> None:
        """@brief Learn an empty background or a centered, well-lit prop color.

        @param kind `background`, `treat`, or `stick`.
        @param rgb The latest live RGB frame. Calibration stays in memory.
        """
        lab = self._lab(rgb)
        if kind == "background":
            self._background = lab
            return
        if kind not in PROP_GUIDES:
            raise ValueError(f"Unknown prop calibration: {kind}.")
        height, width = lab.shape[:2]
        # The operator places the middle of the prop on the center crosshair.
        # A narrow stick needs a smaller sample than a round biscuit.
        x_radius = max(2, round(width * (.008 if kind == "stick" else .022)))
        y_radius = max(3, round(height * (.025 if kind == "stick" else .022)))
        x, y = width // 2, height // 2
        sample = lab[y - y_radius:y + y_radius + 1, x - x_radius:x + x_radius + 1]
        center = self._np.median(sample.reshape(-1, 3), axis=0)
        spread = float(self._np.quantile(self._distance(sample, center), .70))
        if self._background is not None and self._background.shape == lab.shape:
            background_patch = self._background[y - y_radius:y + y_radius + 1, x - x_radius:x + x_radius + 1]
            foreground = self._distance(sample, background_patch)
            if float(self._np.median(foreground)) < 13:
                raise ValueError("Center the prop on the guide against a contrasting background, then retry.")
        if spread > 35:
            raise ValueError("The center of the guide contains several colors. Hold the prop still and center it.")
        self._calibrations[kind] = _Calibration(center, min(38., max(18., 9. + spread * 2.5)))

    def observe(self, rgb, pose=()) -> PropObservation | None:
        """@brief Find a learned prop and use the visible person's pose to recognize a raised stick."""
        if not self._calibrations:
            return None
        lab = self._lab(rgb)
        height, width = lab.shape[:2]
        foreground = (self._distance(lab, self._background) >= 12
                      if self._background is not None and self._background.shape == lab.shape else None)
        observations = {}
        for kind, calibration in self._calibrations.items():
            match = self._distance(lab, calibration.lab) <= calibration.radius
            if foreground is not None:
                match &= foreground
            contour = self._largest_prop(kind, match, height, width)
            if contour is not None:
                x, y, w, h = self._cv2.boundingRect(contour)
                raised = kind == "stick" and self._raised_stick(contour, pose, width, height)
                observations[kind] = PropObservation(kind, raised, (x / width, y / height, w / width, h / height))
        stick = observations.get("stick")
        return stick if stick and stick.raised else observations.get("treat") or stick

    def _largest_prop(self, kind, match, height, width):
        mask = match.astype(self._np.uint8) * 255
        kernel = self._np.ones((3, 3), dtype=self._np.uint8)
        mask = self._cv2.morphologyEx(mask, self._cv2.MORPH_CLOSE, kernel)
        contours, _ = self._cv2.findContours(mask, self._cv2.RETR_EXTERNAL, self._cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=self._cv2.contourArea, reverse=True):
            area = self._cv2.contourArea(contour) / (width * height)
            if not .00018 <= area <= (.025 if kind == "stick" else .055):
                continue
            _, dimensions, _ = self._cv2.minAreaRect(contour)
            narrow, long = sorted(dimensions)
            ratio = long / max(narrow, 1.)
            if kind == "stick" and ratio >= 3.2 and long >= .065 * min(width, height):
                return contour
            if kind == "treat" and ratio <= 2.5 and narrow >= .022 * min(width, height):
                hull_area = self._cv2.contourArea(self._cv2.convexHull(contour))
                if hull_area and self._cv2.contourArea(contour) / hull_area >= .7:
                    return contour
        return None

    def _raised_stick(self, contour, pose, width, height) -> bool:
        if len(pose) < 25:
            return False
        fitted = self._cv2.fitLine(contour, self._cv2.DIST_L2, 0, .01, .01).reshape(-1)
        dx, dy, cx, cy = (float(value) for value in fitted)
        offsets = (contour.reshape(-1, 2) - (cx, cy)) @ self._np.array((dx, dy))
        first, last = float(offsets.min()), float(offsets.max())
        for shoulder_idx, wrist_idx, hip_idx in ((11, 15, 23), (12, 16, 24)):
            shoulder, wrist, hip = (pose[index] for index in (shoulder_idx, wrist_idx, hip_idx))
            if min(shoulder.visibility, wrist.visibility, hip.visibility) < .45:
                continue
            torso_height = hip.y - shoulder.y
            if torso_height < .04 or wrist.y >= shoulder.y + .55 * torso_height:
                continue
            wx, wy = wrist.x * width, wrist.y * height
            nearest = min(last, max(first, (wx - cx) * dx + (wy - cy) * dy))
            hand_distance = hypot(wx - cx - nearest * dx, wy - cy - nearest * dy)
            if hand_distance <= max(.07 * min(width, height), .27 * torso_height * height):
                return True
        return False
