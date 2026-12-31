"""Offline four-click trial. Only the left/right pixels and simulated sensors enter tracking."""

from collections import deque
from time import perf_counter

import numpy as np

from tools.window_seed.fpv import WindowTrial
from vb09.perception.window.multiview import View, _solve

from .manual import measure_clicks
from .simple_motion import SmoothMotion
from .simple_world import WorldTarget

# The rectangle solver uses a right-handed frame with Y down. Plant has Y up.
DOWN = np.diag([1.0, -1.0, 1.0])


class SelectedPane:
    """Reproject the last measured corners for local search, then measure both eyes again."""

    def __init__(self, camera, cfg):
        self.camera, self.cfg = camera, cfg
        self.views = deque(maxlen=cfg.fit_frames)
        self.corners = None

    def measure(self, left, right, pose, points=None):
        _, _, f, cx, cy, _ = self.camera
        origin = DOWN @ pose["p"]
        rotation = DOWN @ pose["R"]
        if points is None:
            xyz = (self.corners - origin) @ rotation
            if np.any(xyz[:, 2] <= 0):
                return None
            points = xyz[:, :2] * (f / xyz[:, 2:]) + [cx, cy]
        item = measure_clicks(left, right, points, self.camera, self.cfg)
        if item is None:
            return None
        uv = np.asarray(item["raw_quad"])
        rays = np.column_stack(((uv - [cx, cy]) / f, np.ones(4)))
        xyz = rays * item["stereo_depth_m"]
        self.corners = origin + xyz @ rotation.T
        # Reuse the existing robust stereo rectangle fit, including the upright facade prior.
        view = View(pose["t"], origin, rotation, uv, np.asarray(item["disp"]), self.corners)
        self.views.append(view)
        try:
            fit = _solve(list(self.views), self.camera, self.cfg, stereo_review=True, upright=True)
        except (ValueError, np.linalg.LinAlgError) as exc:
            return dict(item, fit_reason=str(exc), obs=None)
        self.corners = np.asarray(fit["corners_world_m"])
        center = DOWN @ fit["center_world_m"]
        normal = DOWN @ fit["normal_world"]
        obs = dict(center=center, normal=normal, z=float((DOWN @ center - origin) @ rotation[:, 2]), frames=len(self.views))
        return dict(item, fit_reason="fit", obs=obs)


class SimpleTrial(WindowTrial):
    """Keep normal patrol, detector, injected packet timing and logs. K arms a single goal."""

    def select_points(self, points, seq):
        if self.snapshot is None or self.mission.stage != "SELECT" or self.seq != seq:
            self.log.event(self.seq, self.t, "click_rejected", reason="stale_selection")
            return False
        pane = SelectedPane(self.camera, self.settings.geometry())
        first = pane.measure(*self._selection_pair, self.snapshot[1], points=points)
        if first is None:
            self.log.event(seq, self.t, "click_rejected", reason="no_stereo", points=points)
            return False
        self.pane, self.world, self.motion = pane, WorldTarget(), SmoothMotion()
        self.pending.clear()
        self.mission.select(self.t)
        self.snapshot = self._selection_pair = None
        self.log.event(seq, self.t, "select", points=points, raw_quad=first["raw_quad"],
                       right_quad=first["right_quad"], box=first["box"], stage="OBSERVE")
        return True

    def step(self, left, right, sensors, seq, delay_s=0.0, keys=""):
        if not hasattr(self, "pane"):
            return super().step(left, right, sensors, seq, delay_s, keys)
        start = perf_counter()
        self.seq, self.t = seq, sensors["t"]
        mission, world = self.mission, self.world
        before = mission.stage
        if "m" in keys:
            mission.stage = "MANUAL"
            self.pending.clear()
        elif "k" in keys and before == "READY":
            mission.stage = "APPROACH"
        if keys:
            self.log.event(seq, self.t, "keys", keys=keys, before=before, after=mission.stage)
        manual = mission.stage == "MANUAL"
        if manual:
            detection = dict(boxes=[], scores=[], items=[])
            frame = dict(seq=seq, t=self.t, via="off", box=None, obs=None, fit_reason="inactive")
            packet, rejected = None, 0
        else:
            # With no detector association this obtains the original plugin output for diagnostics.
            detection, frame, _ = self._detect(left, sensors, right)
            item = self.pane.measure(left, right, sensors)
            if item:
                frame.update(item, via="stereo")
            else:
                frame.update(via="lost", fit_reason="no_stereo")
            packet, rejected, _ = self._deliver(frame, delay_s)
        obs = packet and packet["obs"]
        measurement = dict(obs, seq=packet["seq"], t=packet["t"]) if obs else None
        world.step(seq, self.t, sensors["p"], measurement)
        if mission.stage in ("OBSERVE", "READY"):
            mission.stage = "READY" if world.active else "OBSERVE"
        armed = mission.stage in ("APPROACH", "DOCKED")
        follow = world.active and armed
        cmd = self.motion.step(sensors, world.goal if follow else None, world.center, stop=manual)
        if follow:
            reason = "world_predict" if world.misses else "world_track"
        elif armed:
            reason = "world_brake"
        else:
            reason = mission.stage.lower()
        # Arrival starts the evaluation clock only. It never changes the control law.
        arrived = bool(mission.stage == "APPROACH" and follow and not world.misses
                       and np.linalg.norm(world.goal - sensors["p"]) < 0.07
                       and np.linalg.norm(sensors["v"]) < 0.12 and abs(cmd["yaw_rate"]) < 1.0)
        if arrived:
            mission.stage = "DOCKED"
        mission.reason = reason
        cmd.update(reason=reason, arrived=arrived, anchor_seq=world.source_seq if armed else None)
        if before != mission.stage:
            self.log.event(seq, self.t, "stage", before=before, stage=mission.stage, reason=reason)
        state = dict(frame, attempt=mission.attempt, stage=mission.stage, reason=reason, command=cmd,
                     lock_valid=follow, rejected=rejected, source_seq=packet and packet["seq"],
                     source_via=packet and packet["via"],
                     age_ms=None if packet is None else round(1000 * (self.t - packet["t"]), 3),
                     evidence=dict(misses=world.misses, goal=world.goal, source_t=world.source_t,
                                   center=world.center, normal=world.normal))
        self.log.frame(state, sensors, detection, 1000 * (perf_counter() - start), delay_s)
        return state
