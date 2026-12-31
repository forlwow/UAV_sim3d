"""Post-run stereo audit. Project the full scene at the actual exposure of each image."""

import math

import cv2
import numpy as np


def check(ok, message):
    if not ok:
        raise ValueError(message)


def xyz(v):
    return np.array([v[k] for k in "xyz"], float)


def unit(v):
    return v / np.linalg.norm(v)


def polygon(q):
    if q is None:
        return None
    if np.shape(q) == (4,):
        x0, y0, x1, y1 = q
        q = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    p = np.asarray(q, np.float32)
    check(p.shape == (4, 2) and np.isfinite(p).all() and cv2.isContourConvex(p), "invalid quadrilateral")
    return p


class Scene:
    def __init__(self, panes, target, cal):
        self.ids = [a["id"] for a in panes]
        check(len(self.ids) == len(set(self.ids)), "duplicate pane IDs")
        self.idx = self.ids.index(target)
        self.centers = np.array([xyz(a["center"]) for a in panes])
        self.normals = np.array([unit(xyz(a["normal"])) for a in panes])
        self.corners = np.array([[xyz(q) for q in a["corners"]] for a in panes])
        self.c = self.centers[self.idx]
        self.n = self.normals[self.idx]
        q = self.corners[self.idx]
        self.x, self.y = unit(q[1] - q[0]), unit(q[0] - q[3])
        self.half = np.linalg.norm([q[1] - q[0], q[0] - q[3]], axis=1) / 2
        self.cal = cal

    def view(self, eye, rot):
        """Full projected pane polygons, including all visible competing facades."""
        points = (self.corners - eye) @ rot
        z = points[:, :, 2:]
        cal = self.cal
        uv = (
            points[:, :, :2] / np.maximum(z, 0.001) * [cal["fx"], cal["fy"]] + [cal["cx"], cal["cy"]]
        ).astype(np.float32)
        front = ((eye - self.centers) * self.normals).sum(axis=1) > 0
        return uv, front & (z.min(axis=(1, 2)) > 0.01)

    def compare(self, q, view):
        p = polygon(q)
        if p is None:
            return (None, None, None)
        uv, valid = view
        candidates = valid & (uv.max(1) > p.min(0)).all(1) & (uv.min(1) < p.max(0)).all(1)
        scores = np.zeros(len(uv))
        area = cv2.contourArea(p)
        for j in np.flatnonzero(candidates):
            overlap = cv2.intersectConvexConvex(uv[j], p)[0]
            scores[j] = overlap / (area + cv2.contourArea(uv[j]) - overlap)
        iou = float(scores[self.idx])
        scores[self.idx] = -1.0
        other = int(scores.argmax())
        return iou, float(scores[other]), self.ids[other] if scores[other] > 0 else None


def good(m):
    return m[0] is not None and m[0] >= 0.5 and m[0] > m[1]


def fields(prefix, m):
    return dict(zip((prefix + "_iou", prefix + "_other_iou", prefix + "_other_id"), m))


def project(scene, pose, row, click):
    left, right = xyz(pose["left"]), xyz(pose["right"])
    f, up = unit(xyz(pose["forward"])), unit(xyz(pose["up"]))
    rot = np.stack((unit(np.cross(up, f)), -up, f), axis=1)
    check(np.linalg.norm(right - left - scene.cal["baseline"] * rot[:, 0]) < 6e-6, "stereo baseline")
    result = dict(
        selected=False,
        bad_click=False,
        bad_lock=False,
        plane_cm=None,
        normal_deg=None,
        center_cm=None,
        depth_cm=None,
    )
    for side, eye, key in (("left", left, "raw_quad"), ("right", right, "right_quad")):
        q = row.get(key)
        view = scene.view(eye, rot)
        if side == "left" and row["seq"] == click.get("seq"):
            selected = good(scene.compare(click.get("raw_quad") or click["box"], view))
            result.update(selected=selected, bad_click=not selected)
        iou, other, _ = scene.compare(q, view)
        area = cv2.contourArea(view[0][scene.idx])
        ratio = cv2.contourArea(np.asarray(q, np.float32)) / area if q and area > 0 else 0.0
        result[side + "_iou"] = iou
        result[side + "_other_iou"] = other
        result[side + "_complete"] = bool(iou is not None and iou >= 0.85 and 0.85 <= ratio <= 1.15)
    if row["lock_valid"]:
        s = row["sensors"]
        world = left + rot @ np.asarray(s["R"]).T @ (np.asarray(row["lock_snapshot"][1]) - s["p"])
        ds = np.linalg.norm(scene.centers - world, axis=1)
        inside = (abs(np.array([scene.x, scene.y]) @ (world - scene.c)) < scene.half).all()
        result["bad_lock"] = bool(not inside or np.delete(ds, scene.idx).min() <= ds[scene.idx])
    if row.get("center_cam") is not None and row.get("normal_cam") is not None:
        center = np.asarray(row["center_cam"])
        normal = unit(np.asarray(row["normal_cam"]))
        error = center - (scene.c - left) @ rot
        result.update(
            plane_cm=float(100 * (-center @ normal - (left - scene.c) @ scene.n)),
            normal_deg=math.degrees(math.acos(np.clip(normal @ (scene.n @ rot), -1.0, 1.0))),
            center_cm=float(100 * np.linalg.norm(error)),
            depth_cm=float(error[2] * 100),
        )
    return result
