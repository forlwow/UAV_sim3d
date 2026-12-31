"""Frozen left-image clicks and one-exposure stereo measurement for the simulator."""

import cv2
import numpy as np


def collect_clicks(left):
    """Click TL, TR, BR, BL on one frozen frame. Right click undoes, Esc cancels."""
    import tkinter as tk

    h, w = left.shape[:2]
    frozen = cv2.imencode(".png", left)[1].tobytes()
    points = []
    root = tk.Tk()
    try:
        root.title("TL > TR > BR > BL    Enter: use    Right click: undo    Esc: cancel")
        photo = tk.PhotoImage(master=root, data=frozen, format="png")
        canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0)
        canvas.create_image(0, 0, anchor="nw", image=photo)
        canvas.pack()

        def click(event):
            if event.num == 1 and len(points) < 4:
                points.append([event.x, event.y])
            elif event.num == 3 and points:
                points.pop()
            canvas.delete("overlay")
            for i, (x, y) in enumerate(points):
                if i or len(points) == 4:
                    canvas.create_line(*points[i-1], x, y, fill="gold", tags="overlay")
                canvas.create_oval(x-3, y-3, x+3, y+3, outline="lime", tags="overlay")

        def cancel(*_):
            points.clear()
            root.quit()

        canvas.bind("<Button-1>", click)
        canvas.bind("<Button-3>", click)
        root.bind("<Escape>", cancel)
        root.bind("<Return>", lambda _: root.quit() if len(points) == 4 else None)
        root.protocol("WM_DELETE_WINDOW", cancel)
        root.mainloop()
        return points or None
    finally:
        root.destroy()


def _ordered(q, w, h, minimum):
    if q.shape != (4, 2) or not np.isfinite(q).all() or (q < 1).any() or (q > [w - 2, h - 2]).any():
        return False
    edges = np.roll(q, -1, axis=0) - q
    return (q[[0, 3], 0].max() < q[[1, 2], 0].min() and q[:2, 1].max() < q[2:, 1].min()
            and np.linalg.norm(edges, axis=1).min() >= minimum and cv2.isContourConvex(np.float32(q)))


def _snap(gray, q):
    """Fit the strongest consistent step near each side, then intersect adjacent lines."""
    edge = np.roll(q, -1, axis=0) - q
    n = np.column_stack((-edge[:, 1], edge[:, 0])) / np.linalg.norm(edge, axis=1)[:, None]
    t = np.linspace(.08, .92, 48, dtype=np.float32)
    mid = q[:, None] + t[None, :, None] * edge[:, None]
    xy = mid[:, :, None] + n[:, None, None] * np.arange(-7, 8)[None, None, :, None]
    strip = cv2.remap(gray, np.float32(xy.reshape(-1, 15, 2)), None, cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    gradient = (strip[:, 2:] - strip[:, :-2]).reshape(4, -1, 13)
    # Each of the two clicked endpoints can miss its edge by a few pixels.
    # Averaging *signed* gradients along a line discounts noise and internal texture.
    shift = np.arange(-5, 6)
    positions = shift[:, None, None] * (1 - t) + shift[None, :, None] * t + 6
    i = positions.astype(int)
    values = gradient[:, np.arange(len(t)), i]
    values += (positions - i) * (gradient[:, np.arange(len(t)), i + 1] - values)
    scores = abs(values.mean(axis=-1))
    penalty = .2 * (abs(shift[:, None]) + abs(shift[None, :]))
    ix = (scores - penalty).reshape(4, -1).argmax(axis=1)
    rows = np.arange(4)
    u, v = np.unravel_index(ix, penalty.shape)
    peak = scores[rows, u, v]
    if peak.min() < 4.:
        return None

    def subpixel(grid, x, y):
        a, b = grid[rows, np.maximum(x-1, 0), y], grid[rows, np.minimum(x+1, 10), y]
        return shift[x] + np.clip(.5 * (b-a) / np.maximum(2*peak - a - b, .01), -.5, .5)

    start = q + n * subpixel(scores, u, v)[:, None]
    end = q + edge + n * subpixel(scores.transpose(0, 2, 1), v, u)[:, None]
    lines = np.cross(np.c_[start, np.ones(4)], np.c_[end, np.ones(4)])
    intersections = np.cross(np.roll(lines, 1, axis=0), lines)
    if (abs(intersections[:, 2]) < 1.e-6).any():
        return None
    return np.ascontiguousarray(intersections[:, :2] / intersections[:, 2:], dtype=np.float32)


def measure_clicks(left, right, points, camera, cfg):
    """Use only a rectified stereo pair and four left pixel hints. No detector box required."""
    try:
        q = np.asarray(points, float)
        w, h, f, _, _, baseline = camera
        if not np.isfinite(camera).all() or min(f, baseline) <= 0:
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    if not all(isinstance(im, np.ndarray) and im.dtype == np.uint8 and im.shape == (h, w, 3)
               for im in (left, right)) or not _ordered(q, w, h, cfg.min_edge_px):
        return None
    a, b = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in (left, right)]
    q = _snap(cv2.GaussianBlur(a, (3, 3), .8), q)
    if q is None or not _ordered(q, w, h, cfg.min_edge_px):
        return None

    # Sum rectified patch scores to seed LK away from correlated zero-shift render noise.
    # Both right coordinates are measured. Do not copy y or fill in missing points.
    scores = []
    limit = min(int(np.ceil(f * baseline / cfg.position_min_m)) + 2, int(q[:, 0].min()) - 9)
    if limit < 1:
        return None
    for x, y in np.rint(q).astype(int):
        if x < 10 or y < 10 or x >= w - 10 or y >= h - 10:
            return None
        patch = a[y-9:y+10, x-9:x+10]
        strip = b[y-9:y+10, max(0, x-9-limit):x+10]
        scores.append(cv2.matchTemplate(strip, patch, cv2.TM_CCOEFF_NORMED)[0, ::-1])
    guess = q.copy()
    guess[:, 0] -= 1 + np.sum(scores, axis=0)[1:].argmax()
    opts = dict(winSize=(21, 21), maxLevel=0, minEigThreshold=1.e-5, flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    peer, fwd, _ = cv2.calcOpticalFlowPyrLK(a, b, q, guess, **opts)
    back, rev, _ = cv2.calcOpticalFlowPyrLK(b, a, peer, q.copy(), **opts)
    dx, dy = (q - peer).T
    if (not fwd.all() or not rev.all() or not np.isfinite(back).all() or not _ordered(peer, w, h, cfg.min_edge_px)
            or np.linalg.norm(back - q, axis=1).max() > cfg.max_fb_px
            or abs(dy).max() > cfg.max_y_px or dx.min() < cfg.min_disp_px):
        return None
    return dict(raw_quad=q.tolist(), right_quad=peer.tolist(), disp=dx.tolist(),
                box=np.r_[q.min(axis=0), q.max(axis=0)].tolist(), stereo_depth_m=float(f*baseline/np.median(dx)),
                track=None, corner_source="manual_lk")
