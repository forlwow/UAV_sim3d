"""One operator-selected window in the local odometry frame, for the 5 Hz simulator."""

from numbers import Integral

import numpy as np

CENTER_WEIGHT = 0.50
NORMAL_WEIGHT = 0.20


class WorldTarget:
    """Use a new instance for each selection. The caller associates the two eyes and pane."""

    def __init__(self):
        self.center = self.normal = self.goal = None
        self.source_seq = self.source_t = None
        self.misses = 0
        self._tick = self._received = None

    @property
    def active(self):
        return self.goal is not None and self.misses <= 5

    def step(self, seq, t, p, measurement):
        """At tick seq use at most one newly delivered exposure, then age by control ticks."""
        if self._tick is not None and seq <= self._tick:
            return self
        self._tick = seq
        sample = self._sample(seq, t, p, measurement)
        if sample is not None:
            self.source_seq, self.source_t, center, normal = sample
            if self.center is not None:
                center = (1 - CENTER_WEIGHT) * self.center + CENTER_WEIGHT * center
                normal = (1 - NORMAL_WEIGHT) * self.normal + NORMAL_WEIGHT * normal
                normal /= np.linalg.norm(normal)
            self.center, self.normal = center, normal
            self.goal = center + 4.0 * normal
            self._received = seq
        if self._received is not None:
            self.misses = seq - self._received
        return self

    def _sample(self, seq, t, p, measurement):
        if measurement is None:
            return None
        try:
            src, stamp = measurement["seq"], float(measurement["t"])
            center, normal, eye = np.array([measurement["center"], measurement["normal"], p], float)
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if not isinstance(src, Integral) or isinstance(src, bool) or not 0 <= src <= seq:
            return None
        if not 0 <= stamp <= t or not np.isfinite(stamp):
            return None
        if self.source_seq is not None and (src <= self.source_seq or stamp <= self.source_t):
            return None
        if center.shape != (3,) or not np.isfinite([center, normal, eye]).all():
            return None
        length = np.linalg.norm(normal)
        if not np.isfinite(length) or length == 0:
            return None
        normal /= length
        # Orient the first normal toward the aircraft, then keep the same side of the pane.
        reference = eye - center if self.normal is None else self.normal
        if normal @ reference < 0:
            normal *= -1
        return int(src), stamp, center, normal
