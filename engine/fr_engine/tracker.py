"""Step 2 of the chain: ByteTrack. Gives every person a number that follows them.

High-confidence boxes are matched first; the leftover low-confidence boxes are
then used only to keep already-known tracks alive (never to start new ones).
A Kalman filter predicts motion so short occlusions keep the same number.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import linear_sum_assignment


class Kalman:
    """Constant-velocity filter over (cx, cy, aspect, height)."""

    def __init__(self) -> None:
        self.F = np.eye(8)
        self.F[:4, 4:] = np.eye(4)
        self.H = np.eye(4, 8)
        self.wp, self.wv = 1.0 / 20, 1.0 / 160

    def initiate(self, z: np.ndarray):
        mean = np.r_[z, np.zeros(4)]
        h = z[3]
        std = [2 * self.wp * h, 2 * self.wp * h, 1e-2, 2 * self.wp * h,
               10 * self.wv * h, 10 * self.wv * h, 1e-5, 10 * self.wv * h]
        return mean, np.diag(np.square(std))

    def predict(self, mean, cov):
        h = mean[3]
        std = [self.wp * h, self.wp * h, 1e-2, self.wp * h, self.wv * h, self.wv * h, 1e-5, self.wv * h]
        return self.F @ mean, self.F @ cov @ self.F.T + np.diag(np.square(std))

    def update(self, mean, cov, z):
        h = mean[3]
        r = np.diag(np.square([self.wp * h, self.wp * h, 1e-1, self.wp * h]))
        s = self.H @ cov @ self.H.T + r
        k = cov @ self.H.T @ np.linalg.inv(s)
        return mean + k @ (z - self.H @ mean), (np.eye(8) - k @ self.H) @ cov


def _xyah(b: np.ndarray) -> np.ndarray:
    w, h = b[2] - b[0], b[3] - b[1]
    return np.array([b[0] + w / 2, b[1] + h / 2, w / max(h, 1e-6), h])


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), np.float32)
    lt = np.maximum(a[:, None, :2], b[None, :, :2])
    rb = np.minimum(a[:, None, 2:], b[None, :, 2:])
    inter = np.clip(rb - lt, 0, None).prod(-1)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    ab = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + ab[None, :] - inter + 1e-9)


def near_matrix(a: np.ndarray, b: np.ndarray, reach: float) -> np.ndarray:
    """Cost for boxes that no longer overlap because the person moved fast between two frames.

    Centre distance measured in body heights, divided by ``reach``; pairs of very different size
    get a cost above 1 so they never match.
    """
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), np.float32)
    ca, cb = (a[:, :2] + a[:, 2:]) / 2, (b[:, :2] + b[:, 2:]) / 2
    ha, hb = np.maximum(a[:, 3] - a[:, 1], 1.0), np.maximum(b[:, 3] - b[:, 1], 1.0)
    dist = np.linalg.norm(ca[:, None, :] - cb[None, :, :], axis=-1) / np.maximum(ha[:, None], hb[None, :])
    ratio = hb[None, :] / ha[:, None]
    cost = dist / reach
    cost[(ratio < 0.6) | (ratio > 1.67)] = 9.0
    return cost.astype(np.float32)


def _assign(cost: np.ndarray, thresh: float):
    if cost.size == 0:
        return [], list(range(cost.shape[0])), list(range(cost.shape[1]))
    rows, cols = linear_sum_assignment(cost)
    matches = [(r, c) for r, c in zip(rows, cols) if cost[r, c] <= thresh]
    mr, mc = {m[0] for m in matches}, {m[1] for m in matches}
    return (matches, [i for i in range(cost.shape[0]) if i not in mr],
            [j for j in range(cost.shape[1]) if j not in mc])


class Track:
    def __init__(self, box: np.ndarray, score: float, kf: Kalman, tid: int, now: float):
        self.id = tid
        self.mean, self.cov = kf.initiate(_xyah(box))
        self.score = float(score)
        self.confirmed = False
        self.lost = False
        self.hits = 1
        self.first_seen = now
        self.last_seen = now

    @property
    def box(self) -> np.ndarray:
        cx, cy, a, h = self.mean[:4]
        w = a * h
        return np.array([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], np.float32)


class ByteTracker:
    def __init__(self, high: float = 0.5, low: float = 0.1, lost_seconds: float = 2.0,
                 match_thresh: float = 0.8):
        self.high, self.low, self.lost_seconds, self.match_thresh = high, low, lost_seconds, match_thresh
        self.kf = Kalman()
        self.tracks: list[Track] = []
        self._next = 1

    # A person running past a slow camera can move a whole body width between two analysed frames;
    # boxes that no longer overlap are then matched by distance (in body heights) instead.
    REACH_ACTIVE = 1.5
    REACH_LOST = 1.0
    # A box this sure starts a visible track at once, so a fast passer-by is analysed from the first frame.
    INSTANT = 0.75

    def update(self, boxes: np.ndarray, scores: np.ndarray, now: float) -> list[Track]:
        """Feed one frame's person boxes; returns the tracks visible in this frame."""
        hi = scores >= self.high
        lo = (~hi) & (scores >= self.low)
        d_hi, s_hi, d_lo, s_lo = boxes[hi], scores[hi], boxes[lo], scores[lo]
        new_conf = max(self.low, self.high - 0.15)  # a blurred runner is often detected less surely

        for t in self.tracks:
            if t.lost:
                t.mean[7] = 0  # do not let a lost box keep growing
            t.mean, t.cov = self.kf.predict(t.mean, t.cov)

        confirmed = [t for t in self.tracks if t.confirmed]
        tentative = [t for t in self.tracks if not t.confirmed]

        # 1) high-confidence boxes against every known track (active and lost)
        tb = np.array([t.box for t in confirmed]).reshape(-1, 4)
        cost = 1 - iou_matrix(tb, d_hi) * s_hi[None, :] if len(confirmed) else np.zeros((0, len(d_hi)))
        m, ut, ud = _assign(cost, self.match_thresh)
        for ti, di in m:
            self._hit(confirmed[ti], d_hi[di], s_hi[di], now)
        # 1b) what is left, by distance: fast movement
        if ut and ud:
            left_t = [confirmed[i] for i in ut]
            reach = np.array([self.REACH_LOST if t.lost else self.REACH_ACTIVE for t in left_t], np.float32)
            nb = np.array([t.box for t in left_t]).reshape(-1, 4)
            cost = near_matrix(nb, d_hi[ud], 1.0) / reach[:, None]
            mb, utb, udb = _assign(cost, 1.0)
            for ti, di in mb:
                self._hit(left_t[ti], d_hi[ud[di]], s_hi[ud[di]], now)
            ut = [ut[i] for i in utb]
            ud = [ud[j] for j in udb]
        # 2) low-confidence boxes only against tracks that were visible a moment ago
        rest = [confirmed[i] for i in ut if not confirmed[i].lost]
        still_lost = [confirmed[i] for i in ut if confirmed[i].lost]
        rb = np.array([t.box for t in rest]).reshape(-1, 4)
        m2, ut2, ul2 = _assign(1 - iou_matrix(rb, d_lo), 0.5)
        for ti, di in m2:
            self._hit(rest[ti], d_lo[di], s_lo[di], now)
        if ut2 and ul2:
            rest2 = [rest[i] for i in ut2]
            rb2 = np.array([t.box for t in rest2]).reshape(-1, 4)
            m2b, ut2b, ul2b = _assign(near_matrix(rb2, d_lo[ul2], self.REACH_ACTIVE), 1.0)
            for ti, di in m2b:
                self._hit(rest2[ti], d_lo[ul2[di]], s_lo[ul2[di]], now)
            ut2 = [ut2[i] for i in ut2b]
            ul2 = [ul2[j] for j in ul2b]
        for i in ut2:
            rest[i].lost = True
        # 3) brand-new tracks need a second match, unless the first box is very sure
        mid = [j for j in ul2 if s_lo[j] >= new_conf]
        cand_b = np.concatenate([d_hi[ud], d_lo[mid]]).reshape(-1, 4)
        cand_s = np.concatenate([s_hi[ud], s_lo[mid]])
        ub = np.array([t.box for t in tentative]).reshape(-1, 4)
        m3, ut3, ud3 = _assign(1 - iou_matrix(ub, cand_b), 0.7)
        if ut3 and ud3:
            tl = [tentative[i] for i in ut3]
            tb3 = np.array([t.box for t in tl]).reshape(-1, 4)
            m3b, ut3b, ud3b = _assign(near_matrix(tb3, cand_b[ud3], self.REACH_ACTIVE), 1.0)
            m3 = m3 + [(ut3[ti], ud3[di]) for ti, di in m3b]
            ut3 = [ut3[i] for i in ut3b]
            ud3 = [ud3[j] for j in ud3b]
        for ti, di in m3:
            self._hit(tentative[ti], cand_b[di], cand_s[di], now)
            tentative[ti].confirmed = True
        dead = {id(tentative[i]) for i in ut3}
        for di in ud3:
            t = Track(cand_b[di], cand_s[di], self.kf, self._next, now)
            t.confirmed = bool(cand_s[di] >= max(self.INSTANT, self.high + 0.2))
            self.tracks.append(t)
            self._next += 1
        dead |= {id(t) for t in still_lost + [rest[i] for i in ut2]
                 if now - t.last_seen > self.lost_seconds}
        self.tracks = [t for t in self.tracks if id(t) not in dead]
        return [t for t in self.tracks if t.confirmed and not t.lost]

    def _hit(self, t: Track, box: np.ndarray, score: float, now: float) -> None:
        t.mean, t.cov = self.kf.update(t.mean, t.cov, _xyah(box))
        t.score, t.lost, t.last_seen = float(score), False, now
        t.hits += 1
