"""Market: a hand that reaches out and is then tucked away at the body.

What is watched, per person and per hand, is a sequence: the hand is stretched out away
from the body (to a shelf), and shortly afterwards it is held against the trunk with the
elbow bent, between chest and hip - where pockets, a waistband, the inside of a jacket or
a bag on the shoulder are. Several such sequences in a short time raise ``concealment``.

This is an attention aid for the guard, not proof: the body pose cannot tell a product
slipped into a jacket from a phone put back into a pocket. Every alert comes with a
picture so a person can judge.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from .pose import L_ELBOW, L_HIP, L_SHOULDER, L_WRIST, R_ELBOW, R_HIP, R_SHOULDER, R_WRIST

NEEDED = {"low": 3, "medium": 2, "high": 1}
WINDOW_S = 45.0       # the sequences must fall into this many seconds
REACH_TO_BODY_S = 3.5  # the hand must arrive at the body this soon after being stretched out
HOLD_S = 0.35          # and stay there at least this long
MIN_CONF = 0.3


class _Hand:
    def __init__(self) -> None:
        self.reached: float | None = None   # when the hand was last stretched out
        self.at_body: float | None = None   # since when it has been at the body
        self.counted = False


class GestureWatch:
    """Evidence for one tracked person."""

    def __init__(self) -> None:
        self.hands = (_Hand(), _Hand())
        self.hits: deque[float] = deque(maxlen=16)
        self.alerted_at = float("-inf")

    def update(self, pts: np.ndarray, conf: np.ndarray, now: float, sensitivity: str = "medium") -> bool:
        """Feed one pose. True when enough reach-and-hide sequences have been seen."""
        trunk = (L_SHOULDER, R_SHOULDER, L_HIP, R_HIP)
        if min(conf[i] for i in trunk) < MIN_CONF:
            return False
        shoulders, hips = (pts[L_SHOULDER] + pts[R_SHOULDER]) / 2, (pts[L_HIP] + pts[R_HIP]) / 2
        length = float(np.linalg.norm(hips - shoulders))
        if length < 24:  # too small in the picture to judge
            return False
        half = max(abs(pts[L_SHOULDER][0] - pts[R_SHOULDER][0]), abs(pts[L_HIP][0] - pts[R_HIP][0])) / 2
        for hand, (s, e, w) in zip(self.hands, ((L_SHOULDER, L_ELBOW, L_WRIST), (R_SHOULDER, R_ELBOW, R_WRIST))):
            if conf[w] < MIN_CONF or conf[e] < MIN_CONF:
                if hand.at_body is not None and now - hand.at_body > 1.0:
                    hand.at_body = None  # the hand has been out of sight for too long to be sure
                continue
            wx, wy = float(pts[w][0]), float(pts[w][1])
            # Trunk centre line at the wrist's height.
            k = float(np.clip((wy - shoulders[1]) / max(hips[1] - shoulders[1], 1.0), -0.5, 1.5))
            centre = shoulders[0] + k * (hips[0] - shoulders[0])
            off = abs(wx - centre)
            arm = float(np.linalg.norm(pts[w] - pts[s])) / length
            out = (off > half + 0.45 * length and arm > 0.75) or wy < min(pts[L_SHOULDER][1], pts[R_SHOULDER][1]) - 0.1 * length
            a, b = pts[s] - pts[e], pts[w] - pts[e]
            cos = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))
            bent = cos > -0.77  # the elbow angle is under about 140 degrees
            tucked = (off <= half + 0.1 * length and shoulders[1] + 0.15 * length <= wy <= hips[1] + 0.12 * length and bent)
            if out:
                hand.reached, hand.at_body, hand.counted = now, None, False
            elif tucked and hand.reached is not None:
                if hand.at_body is None:
                    if now - hand.reached <= REACH_TO_BODY_S:
                        hand.at_body = now
                elif not hand.counted and now - hand.at_body >= HOLD_S:
                    hand.counted = True
                    self.hits.append(now)
            elif not tucked:
                hand.at_body = None
        while self.hits and now - self.hits[0] > WINDOW_S:
            self.hits.popleft()
        if len(self.hits) >= NEEDED.get(sensitivity, 2) and now - self.alerted_at > WINDOW_S:
            self.alerted_at = now
            self.hits.clear()
            return True
        return False
