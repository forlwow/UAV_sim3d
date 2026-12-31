"""Pure post-hoc geometry for calibrated Unity stereo. No control or inference imports."""

import hashlib
import json
import math

BASELINE = 0.0608450062
FX, FY, CX, CY, WIDTH, HEIGHT = 838.91728, 838.91728, 449.5506325, 258.5774918, 960, 540
POSITION_CM = 10.0
YAW_DEG = 1.5
IOU = 0.5


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(x):
    require(type(x) in (float, int) and math.isfinite(x), "non-finite or non-numeric value")
    return x


def vec(x, n=3):
    if isinstance(x, dict):
        x = [x[k] for k in "xyz"]
    require(isinstance(x, (tuple, list)) and len(x) == n, "invalid vector")
    return tuple(map(number, x))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def scale(k, a):
    return tuple(k * x for x in a)


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return (y * w - z * v, z * u - x * w, x * v - y * u)


def norm(a):
    return math.sqrt(dot(a, a))


def unit(a):
    length = norm(a)
    require(length > 1e-9, "degenerate vector")
    return scale(1.0 / length, a)


def angle(a, b):
    require(norm(a) * norm(b) > 1e-12, "undefined angle")
    return math.degrees(math.atan2(norm(cross(a, b)), dot(a, b)))


def to_cam(world, basis):
    return tuple(dot(world, axis) for axis in basis)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def sealed(job, evidence):
    """Check the entire set first. Score the bytes that were checked, never reload predictions."""
    predictions = {}
    paths = sorted((job / "pred").glob("*.jsonl"))
    require(paths, "no prediction logs")
    for path in paths:
        raw = path.read_bytes()
        digest = sha(raw)
        tokens = path.with_suffix(".jsonl.sha256").read_text().split()
        require(tokens and tokens[0].lower() == digest, "prediction SHA-256 mismatch: " + path.name)
        evidence["pred/" + path.name] = digest
        predictions[path.stem] = raw
    return {k: [json.loads(line) for line in raw.splitlines()] for k, raw in predictions.items()}


def pane_basis(pane):
    c = vec(pane["center"])
    n = unit(vec(pane["normal"]))
    q = [vec(corner) for corner in pane["corners"]]
    x, y = unit(sub(q[1], q[0])), unit(sub(q[0], q[3]))
    require(len(q) == 4 and max(abs(dot(sub(p, c), n)) for p in q) < 1e-5, "non-planar pane")
    require(
        norm(sub(y, (0, 1, 0))) < 1e-5 and norm(sub(cross(x, y), scale(-1, n))) < 1e-5,
        "only upright panes with TL,TR,BR,BL order and outward normals are supported",
    )
    return c, n, x, y, q


def camera(pose):
    left, right, up, fwd = [vec(pose[k]) for k in ("left", "right", "up", "forward")]
    across = cross(up, fwd)
    require(
        max(abs(norm(up) - 1), abs(norm(fwd) - 1), abs(dot(up, fwd))) <= 4e-6, "invalid Unity camera basis"
    )
    require(norm(sub(sub(right, left), scale(BASELINE, across))) <= 6e-6, "left/right baseline mismatch")
    return left, (unit(across), unit(scale(-1, up)), unit(fwd))


def xy(v):
    return (FX * v[0] / v[2] + CX, FY * v[1] / v[2] + CY) if v[2] > 1e-8 else None


def project(corners, eye, basis):
    uv = [xy(to_cam(sub(c, eye), basis)) for c in corners]
    if any(point is None for point in uv):
        return None
    u, v = zip(*uv)
    return (min(u), min(v), max(u), max(v))


def visible(box):
    return bool(box and 0 <= box[0] < box[2] < WIDTH and 0 <= box[1] < box[3] < HEIGHT)


def clip(box):
    if box is None:
        return None
    x1, y1, x2, y2 = box
    x1, y1, x2, y2 = max(0.0, x1), max(0.0, y1), min(WIDTH, x2), min(HEIGHT, y2)
    return (x1, y1, x2, y2) if x1 < x2 and y1 < y2 else None


def overlap(box, ref):
    if box is None:
        return None
    x1, y1, x2, y2 = vec(box, 4)
    require(x1 < x2 and y1 < y2, "invalid measured bounding box")
    if ref is None:
        return 0.0
    u1, v1, u2, v2 = ref
    area = max(0.0, min(x2, u2) - max(x1, u1)) * max(0.0, min(y2, v2) - max(y1, v1))
    return area / ((x2 - x1) * (y2 - y1) + (u2 - u1) * (v2 - v1) - area)


def closest_alternative(scene, target, box, eye, basis):
    """Strongest projected competing pane, only a wrong-target diagnostic."""
    best, best_id = 0.0, None
    if box is None:
        return best_id, None
    for pid, (center, outward, _, _, corners) in scene.items():
        if pid == target or dot(sub(eye, center), outward) <= 0.0:
            continue
        score = overlap(box, clip(project(corners, eye, basis)))
        if score > best:
            best, best_id = score, pid
    return best_id, best


def fail_axes(record, goal, *, position_cm=POSITION_CM, yaw_deg=YAW_DEG):
    fields = {
        "distance": (100 * (record["d_m"] - goal), POSITION_CM),
        "right": (record["right_cm"], position_cm),
        "height": (record["up_cm"], position_cm),
        "yaw": (record["yaw_deg"], yaw_deg),
    }
    return "|".join(
        k for k, (v, lim) in fields.items() if abs(v) > (15.0 if k == "distance" and v > 0 else lim) + 1e-9
    )


def measure(scene, target, pose, row):
    """Physical left eye at this exposure. No delayed measurements are substituted."""
    c, n, x, y, corners = scene[target]
    eye, basis = camera(pose)
    fwd = basis[2]
    offset = sub(eye, c)
    d = dot(offset, n)
    r, h = dot(offset, x), dot(offset, y)
    ccam = to_cam(scale(-1, offset), basis)
    ncam = to_cam(n, basis)
    uv = xy(ccam)
    expected = project(corners, eye, basis)
    box = row.get("box")
    iou = overlap(box, expected)
    clipped_iou = overlap(box, clip(expected))
    # Score a handoff against the full target. A clipped pane is also flagged separately.
    accepted = visible(expected) and iou is not None and iou >= IOU
    competitor = competitor_iou = None
    if box is not None and not accepted:
        competitor, competitor_iou = closest_alternative(scene, target, box, eye, basis)
    center = row.get("center_cam")
    normal = row.get("normal_cam")
    center = vec(center) if center is not None else None
    normal = unit(vec(normal)) if normal is not None else None
    bx = (box[0] + box[2]) / 2 if box is not None else None
    by = (box[1] + box[3]) / 2 if box is not None else None
    return dict(
        d_m=d,
        right_cm=100 * r,
        up_cm=100 * h,
        range_m=norm(offset),
        yaw_deg=math.degrees(math.atan2(dot(fwd, x), -dot(fwd, n))),
        pitch_deg=math.degrees(math.asin(min(1.0, max(-1.0, dot(fwd, y))))),
        axis_deg=angle(fwd, scale(-1, n)),
        los_deg=angle(offset, n),
        side_deg=math.degrees(math.atan2(r, d)),
        pointing_deg=angle(fwd, scale(-1, offset)),
        target_u=uv[0] if uv else None,
        target_v=uv[1] if uv else None,
        target_box=expected,
        in_left=visible(expected),
        left_free=pose.get("leftFree"),
        right_free=pose.get("rightFree"),
        box=box,
        box_u=bx,
        box_v=by,
        box_err_px=math.hypot(bx - uv[0], by - uv[1]) if box is not None and uv else None,
        box_iou=iou,
        clipped_iou=clipped_iou,
        correct_box=accepted,
        other_id=competitor,
        other_iou=competitor_iou,
        wrong_pane=bool(competitor_iou is not None and competitor_iou >= IOU),
        normal_deg=angle(normal, ncam) if normal else None,
        estimate_dd_cm=100 * (-dot(center, normal) - d) if center and normal else None,
        estimate_dz_cm=100 * (center[2] - ccam[2]) if center else None,
        left_position=eye,
    )
