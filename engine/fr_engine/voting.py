"""Step 6b: multi-frame voting. A name is never given from a single frame.

Outcomes:
  recognized - enough good frames, mean similarity above the accept threshold,
               and the best candidate beats the runner-up by the margin
  unknown    - plenty of good frames and even the best similarity stays low
  analyzing  - not enough evidence yet; the system waits instead of guessing
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .config import RecognitionSettings
from .gallery import Match

ANALYZING, RECOGNIZED, UNKNOWN = "analyzing", "recognized", "unknown"


@dataclass
class Decision:
    state: str = ANALYZING
    person_id: int | None = None
    score: float = 0.0
    margin: float = 0.0
    frames: int = 0


class TrackVote:
    """Evidence collected for one track number."""

    WINDOW = 40  # good frames remembered
    BEST = 10    # the sharpest of them decide

    def __init__(self) -> None:
        self.obs: deque[tuple[float, list[tuple[int, float]], float]] = deque(maxlen=self.WINDOW)
        self.decision = Decision()
        self.last_analysis = 0.0
        self.contradictions = 0

    def add(self, quality: float, match: Match, cfg: RecognitionSettings | None = None) -> bool:
        """Record one good frame. Returns True when the earlier evidence was thrown away."""
        d = self.decision
        reset = False
        if cfg is not None and d.state == RECOGNIZED and d.person_id is not None:
            # Two people can swap track numbers when they cross. If fresh frames stop looking like
            # the person this track was named after, drop the old evidence and decide again.
            mine = next((s for pid, s in match.top if pid == d.person_id), 0.0)
            other = (match.person_id is not None and match.person_id != d.person_id
                     and match.score >= cfg.accept_similarity)
            self.contradictions = self.contradictions + 1 if (mine < cfg.unknown_similarity or other) else 0
            if self.contradictions >= 2:
                keep = list(self.obs)[-1:]  # the first contradicting frame
                self.obs.clear()
                self.obs.extend(keep)
                self.decision = Decision()
                self.contradictions = 0
                reset = True
        self.obs.append((quality, match.top, match.score))
        return reset

    def decide(self, cfg: RecognitionSettings) -> Decision:
        n = len(self.obs)
        if n == 0:
            self.decision = Decision()
            return self.decision
        # Early, far-away frames must not outvote the sharp ones that come later.
        best_frames = sorted(self.obs, key=lambda o: -o[0])[: self.BEST]
        total_w = sum(q for q, _, _ in best_frames)
        sums: dict[int, float] = {}
        for q, top, _ in best_frames:
            for pid, s in top:
                sums[pid] = sums.get(pid, 0.0) + q * s
        # Quality-weighted mean; a candidate missing from a frame's shortlist counts as 0 there.
        ranked = sorted(((pid, v / total_w) for pid, v in sums.items()), key=lambda kv: -kv[1]) if total_w > 0 else []
        best_id, best = ranked[0] if ranked else (None, 0.0)
        second = ranked[1][1] if len(ranked) > 1 else 0.0
        peak = max(s for _, _, s in self.obs)
        d = Decision(ANALYZING, None, float(best), float(best - second), n)
        if (best_id is not None and n >= cfg.min_good_frames and best >= cfg.accept_similarity
                and best - second >= cfg.margin):
            d.state, d.person_id = RECOGNIZED, best_id
        elif n >= cfg.unknown_frames and peak < cfg.unknown_similarity:
            d.state = UNKNOWN
        self.decision = d
        return d

    def due(self, now: float, cfg: RecognitionSettings) -> bool:
        """Recognized people are re-checked every ``recheck_seconds``, everyone else each frame."""
        if self.contradictions:
            return True  # resolve a doubt straight away
        if self.decision.state == RECOGNIZED:
            return now - self.last_analysis >= cfg.recheck_seconds
        if self.decision.state == UNKNOWN:
            return now - self.last_analysis >= min(1.0, cfg.recheck_seconds)
        return True
