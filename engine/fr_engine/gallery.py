"""Step 6a: the gallery. Compares one face against every enrolled person.

Per person and per model the score is the mean of that person's two best
samples, so a single poor enrolment photo cannot spoil the result. The model
scores are then fused with fixed weights (LVFace 55 %, AdaFace 45 % by default).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np


@dataclass
class Match:
    person_id: int | None
    score: float
    second_id: int | None
    second: float
    top: list[tuple[int, float]]  # best few (person_id, fused score)


class Gallery:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._samples: dict[str, dict[int, tuple[int, np.ndarray]]] = {}  # tag -> sample_id -> (person, vec)
        self._built: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._dirty = True

    # ---- content -----------------------------------------------------------
    def clear(self) -> None:
        with self._lock:
            self._samples.clear()
            self._dirty = True

    def add(self, tag: str, sample_id: int, person_id: int, vec: np.ndarray) -> None:
        with self._lock:
            self._samples.setdefault(tag, {})[sample_id] = (person_id, vec.astype(np.float32))
            self._dirty = True

    def remove_sample(self, sample_id: int) -> None:
        with self._lock:
            for d in self._samples.values():
                d.pop(sample_id, None)
            self._dirty = True

    def remove_person(self, person_id: int) -> None:
        with self._lock:
            for d in self._samples.values():
                for sid in [s for s, (p, _) in d.items() if p == person_id]:
                    del d[sid]
            self._dirty = True

    def person_count(self) -> int:
        with self._lock:
            return len({p for d in self._samples.values() for p, _ in d.values()})

    def sample_ids(self, tag: str) -> set[int]:
        with self._lock:
            return set(self._samples.get(tag, {}))

    # ---- matching ----------------------------------------------------------
    def _build(self) -> None:
        self._built.clear()
        for tag, d in self._samples.items():
            if not d:
                continue
            persons = np.array([p for p, _ in d.values()], np.int64)
            mat = np.stack([v for _, v in d.values()])
            ids, inv = np.unique(persons, return_inverse=True)
            # Padded index table [n_persons, max_samples] into the sample matrix.
            counts = np.bincount(inv)
            table = np.full((len(ids), counts.max()), -1, np.int64)
            fill = np.zeros(len(ids), np.int64)
            for row, pi in enumerate(inv):
                table[pi, fill[pi]] = row
                fill[pi] += 1
            self._built[tag] = (mat, ids, table)
        self._dirty = False

    def _person_scores(self, tag: str, vec: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
        built = self._built.get(tag)
        if built is None:
            return None
        mat, ids, table = built
        sims = mat @ vec
        padded = np.where(table >= 0, sims[np.clip(table, 0, None)], -np.inf)
        if padded.shape[1] == 1:
            return ids, padded[:, 0]
        top2 = -np.partition(-padded, 1, axis=1)[:, :2]
        n = np.minimum((table >= 0).sum(1), 2)
        best2 = np.where(np.isfinite(top2), top2, 0).sum(1) / n
        return ids, best2

    def match(self, embs: dict[str, np.ndarray], weights: dict[str, float],
              exclude_person: int | None = None, k: int = 5) -> Match:
        """``embs`` and ``weights`` are keyed by model tag."""
        with self._lock:
            if self._dirty:
                self._build()
            fused: dict[int, float] = {}
            wsum = 0.0
            parts = []
            for tag, vec in embs.items():
                res = self._person_scores(tag, vec)
                if res is None:
                    continue
                parts.append((weights.get(tag, 1.0), res))
                wsum += weights.get(tag, 1.0)
        if not parts or wsum <= 0:
            return Match(None, 0.0, None, 0.0, [])
        # A person contributes only if every active model has samples for them.
        common = None
        for _, (ids, _) in parts:
            common = set(ids.tolist()) if common is None else common & set(ids.tolist())
        for w, (ids, sc) in parts:
            for pid, s in zip(ids.tolist(), sc.tolist()):
                if pid in common and pid != exclude_person:
                    fused[pid] = fused.get(pid, 0.0) + (w / wsum) * s
        if not fused:
            return Match(None, 0.0, None, 0.0, [])
        ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:k]
        second = ranked[1] if len(ranked) > 1 else (None, 0.0)
        return Match(ranked[0][0], float(ranked[0][1]), second[0], float(second[1]), ranked)

    def lookalikes(self, weights: dict[str, float], threshold: float) -> list[tuple[int, int, float]]:
        """Pairs of different people whose templates are too close under the active models."""
        with self._lock:
            if self._dirty:
                self._build()
            acc: dict[tuple[int, int], float] = {}
            wsum = sum(weights.get(t, 1.0) for t in self._built) or 1.0
            n_tags = len(self._built)
            seen: dict[tuple[int, int], int] = {}
            for tag, (mat, ids, table) in self._built.items():
                w = weights.get(tag, 1.0) / wsum
                # Person template = normalised mean of that person's samples.
                tmpl = np.stack([mat[row[row >= 0]].mean(0) for row in table])
                tmpl /= np.linalg.norm(tmpl, axis=1, keepdims=True) + 1e-9
                sim = tmpl @ tmpl.T
                iu = np.triu_indices(len(ids), 1)
                for a, b, s in zip(iu[0], iu[1], sim[iu]):
                    key = (int(ids[a]), int(ids[b]))
                    acc[key] = acc.get(key, 0.0) + w * float(s)
                    seen[key] = seen.get(key, 0) + 1
        out = [(a, b, s) for (a, b), s in acc.items() if seen[(a, b)] == n_tags and s >= threshold]
        return sorted(out, key=lambda x: -x[2])
