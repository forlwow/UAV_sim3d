"""Local offline numerical velocity servo and simulated sensors. Only render() knows the building frame."""

import numpy as np


def rot(y=0.0, p=0.0, r=0.0):
    a, b, c = np.radians([y, p, r])
    u, v, w = np.cos([a, b, c])
    l, m, n = np.sin([a, b, c])
    return (
        np.array([[u, 0, l], [0, 1, 0], [-l, 0, u]])
        @ np.array([[1, 0, 0], [0, v, -m], [0, m, v]])
        @ np.array([[w, -n, 0], [n, w, 0], [0, 0, 1]])
    )


def limit(x, mag):
    return x * min(1.0, mag / max(1.0e-10, np.linalg.norm(x)))


class Plant:
    def __init__(self, case, k):
        self.case = case
        self.B = k["baseline"]
        self.y0 = -case["side"] + case.get("yaw_offset", 1.2)
        self.offset = np.array([case["d"] * np.tan(np.radians(case["side"])), case["dy"], -case["d"]])
        self.p = np.zeros(3)
        self.v = np.zeros(3)
        self.a = np.zeros(3)
        self.angles = np.zeros(3)
        self.rate = 0.0
        self.m = 1 if case["noise"] == "jitter" else 0
        self.rng = np.random.default_rng(case["seed"])
        self.ph = self.rng.uniform(0, 2 * np.pi, 10)
        self.scale = self.m * self.rng.uniform(-0.006, 0.006, size=3)
        self.baro0 = self.m * self.rng.uniform(-0.10, 0.10)
        self.db = self.m * self.rng.uniform(-0.006, 0.006)
        self.drift = self.rng.uniform(-0.002, 0.002, size=3) * self.m
        self.corr = 0.0
        self.zero = self.baro0 + 0.022 * self.m * self.rng.normal()
        self.sample(0.0)

    def sample(self, t):
        # Actual oscillation is rendered optically. Velocity and IMU both see it.
        om = np.array([2.62, 2.18, 2.99])
        a = self.m * np.array([0.022, 0.028, 0.018])
        self.mid = self.p + a * np.sin(self.ph[:3] + om * t)
        self.speed = self.v + a * om * np.cos(self.ph[:3] + om * t)
        ang = self.angles + self.m * np.array([0.48, 0.80, 0.92]) * np.sin(
            self.ph[3:6] + [3.3 * t, 4.1 * t, 3.7 * t]
        )
        # Independent slow displacement of the vehicle in its initial local frame.
        # Applies after t=20s regardless of decisions, never in sensor noise alone.
        drift = np.asarray(self.case.get("bias", [0.0, 0.0, 0.0, 0.0]))
        self.mid += drift[:3] * max(0.0, t - 20.0)
        if t >= 20.0:
            self.speed += drift[:3]
        ang[0] += drift[3] * max(0.0, t - 20.0)
        self.true = ang
        noisy = lambda n: self.m * self.rng.normal(size=n)
        self.att = ang + noisy(3) * [0.046, 0.043, 0.045] + self.m * np.array([0.018 * t, 0.03, -0.04])
        # VIO small scale bias and slow drift, optical pose + white jitter, baro corrected at takeoff.
        self.vio = self.mid * (1.0 + self.scale) + self.drift * t + 0.0023 * noisy(3)
        self.baro = float(
            self.mid[1]
            + self.baro0
            + self.db * t
            + self.m * 0.045 * np.sin(0.71 * t + self.ph[6])
            + 0.032 * noisy(1)[0]
        )
        self.corr = 0.94 * self.corr + 0.06 * (self.baro - self.zero - self.vio[1])
        self.odo = self.vio.copy()
        self.odo[1] += self.corr
        self.vest = self.speed + 0.012 * noisy(3)

    def render(self, i):
        x, y, z = self.offset + rot(self.y0) @ self.mid
        return dict(
            index=i,
            x=x,
            y=y,
            d=-z,
            yaw=self.y0 + self.true[0],
            pitch=self.true[1],
            roll=self.true[2],
            target=self.case["pane"],
            lighting=self.case["light"],
            stop=False,
        )

    def sensors(self, t):
        R = rot(*self.att)
        return dict(
            t=t,
            dt=1.0 / self.case["hz"],
            pose_ok=True,
            p=(self.odo - 0.5 * self.B * R[:, 0]).tolist(),
            yaw=self.att[0],
            v=self.vest.tolist(),
            R=(R @ np.diag([1.0, -1.0, 1.0])).tolist(),
            baro=self.baro,
            visual=self.vio.tolist(),
            att=self.att.tolist(),
        )

    def advance(self, t, cmd):
        desired = np.array(cmd["v"])
        turn = cmd["yaw_rate"]
        if not (
            np.isfinite([*desired, turn]).all()
            and np.linalg.norm(desired) <= 1.30001
            and abs(turn) <= 20.00001
        ):
            raise ValueError("Invalid velocity command")
        sub = 10
        dt = 1.0 / self.case["hz"] / sub
        for _ in range(sub):
            a = limit((desired - self.v) / 0.26, 1.45)
            self.p += self.v * dt + 0.5 * dt * dt * a
            self.v += dt * a
            self.rate += dt * (turn - self.rate) / 0.15
            self.angles[0] += dt * self.rate
            self.a += dt * (a - self.a) / 0.21
            ax, _, az = rot(self.angles[0]).T @ self.a
            self.angles[1:] = np.degrees(np.arctan2([az, -ax], 9.81))
        self.sample(t + sub * dt)
