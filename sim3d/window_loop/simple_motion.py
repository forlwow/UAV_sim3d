"""Simulation-only velocity servo for one world-frame docking point."""

import numpy as np

from .plant import limit


class SmoothMotion:
    """Keep only the previous translation command. The caller owns target age and arming."""

    def __init__(self):
        self._v = np.zeros(3)

    def step(self, sensors, goal, center, *, stop=False):
        """Use Plant.sensors units. No target means ramp down, manual stop clears immediately."""
        if stop:
            self._v.fill(0.0)
            return dict(v=self._v.tolist(), yaw_rate=0.0)

        desired = np.zeros(3)
        yaw_rate = 0.0
        if goal is not None and center is not None and sensors["pose_ok"]:
            p = np.asarray(sensors["p"])
            desired = limit((goal - p) / 1.0, 1.0)  # 1 s time constant, 1 m/s in 3-D.
            ray = center - p
            bearing = np.degrees(np.arctan2(ray[0], ray[2]))
            error = (bearing - sensors["yaw"] + 180.0) % 360.0 - 180.0
            yaw_rate = float(np.clip(error, -20.0, 20.0))

        # Limit the vector change, including reversals and loss of the target.
        self._v += limit(desired - self._v, 0.8 * sensors["dt"])
        return dict(v=self._v.tolist(), yaw_rate=yaw_rate)
