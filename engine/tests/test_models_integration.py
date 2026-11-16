"""End-to-end test with real model files. Runs only when FR_TEST_MODELS points at a models folder
(person/, face/, rec/, spoof/) and a sample group photo can be fetched."""
import os
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

from fr_engine.config import Paths
from fr_engine.core import Core, EnrollError
from fr_engine.store import Camera, Event, Person, Zone

MODELS = os.environ.get("FR_TEST_MODELS", "")
PHOTO = os.environ.get("FR_TEST_PHOTO", "")
PHOTO_URL = "https://raw.githubusercontent.com/deepinsight/insightface/master/python-package/insightface/data/images/t1.jpg"

pytestmark = pytest.mark.skipif(not (MODELS and (Path(MODELS) / "face" / "scrfd_10g.onnx").is_file()),
                                reason="set FR_TEST_MODELS to run with real models")


@pytest.fixture(scope="module")
def photo(tmp_path_factory):
    if PHOTO and Path(PHOTO).is_file():
        return cv2.imread(PHOTO)
    target = tmp_path_factory.mktemp("img") / "group.jpg"
    try:
        urllib.request.urlretrieve(PHOTO_URL, target)
    except Exception:  # noqa: BLE001
        pytest.skip("sample photo not reachable")
    return cv2.imread(str(target))


@pytest.fixture(scope="module")
def core(tmp_path_factory, encrypted_models):
    c = Core(Paths(data_dir=tmp_path_factory.mktemp("data"), models_dir=encrypted_models), load_models=False)
    c.settings = c.settings.model_copy(update={"profile": "cpu", "site_mode": "hotel"})
    c.load_models()
    assert c.ready, c.model_error
    yield c
    c.shutdown()


def crop(img, b, m=0.6):
    w, h = b[2] - b[0], b[3] - b[1]
    return img[int(max(0, b[1] - m * h)):int(b[3] + m * h), int(max(0, b[0] - m * w)):int(b[2] + m * w)]


def test_enrolment_recognition_and_zone_alerts(core, photo, tmp_path):
    boxes = core.face(photo, 0.5, 640)[0]
    boxes = boxes[np.argsort(boxes[:, 0])]
    assert len(boxes) >= 4
    with core.Session() as db:
        zone = Zone(name="Staff only", restricted=True)
        db.add(zone)
        for i in range(3):
            db.add(Person(full_name=f"P{i + 1}", category="staff" if i == 0 else "guest"))
        db.commit()
        zone_id = zone.id
    core.refresh_caches()

    with pytest.raises(EnrollError) as err:
        core.enroll(1, photo)
    assert err.value.code == "multiple_faces"
    for i in range(3):
        assert core.enroll(i + 1, crop(photo, boxes[i]))["quality"] >= 0.5
    with pytest.raises(EnrollError) as err:
        core.enroll(2, crop(photo, boxes[0]))
    assert err.value.code == "duplicate" and err.value.extra["person_id"] == 1

    # Stored vectors equal vectors recomputed from the stored lossless image.
    tag = core.embedders[0].tag
    before = {s: v.copy() for s, (_, v) in core.gallery._samples[tag].items()}
    from sqlalchemy import delete

    from fr_engine.store import Embedding
    with core.Session() as db:
        db.execute(delete(Embedding))
        db.commit()
    core.reembed()
    after = core.gallery._samples[tag]
    assert all(np.array_equal(before[s], after[s][1]) for s in before)

    # A camera (video file) in a restricted zone: staff passes, guests and strangers raise alerts.
    h, w = photo.shape[:2]
    clip = str(tmp_path / "clip.mp4")
    vw = cv2.VideoWriter(clip, cv2.VideoWriter_fourcc(*"mp4v"), 10, (w - 40, h))
    for i in list(range(0, 40, 2)) + list(range(40, 0, -2)):
        vw.write(photo[:, i:i + w - 40])
    vw.release()
    with core.Session() as db:
        db.add(Camera(name="Corridor", url=clip, zone_id=zone_id))
        db.commit()
    core.sync_cameras()
    worker = next(iter(core.workers.values()))
    deadline = time.time() + 240
    names: set[str] = set()
    while time.time() < deadline:
        time.sleep(3)
        names = {t["name"] for t in worker.tracks_out if t["state"] == "recognized"}
        unknown = [t for t in worker.tracks_out if t["state"] == "unknown"]
        if names >= {"P1", "P2", "P3"} and unknown:
            break
    assert names >= {"P1", "P2", "P3"}, worker.tracks_out
    assert not ({t["name"] for t in worker.tracks_out if t["state"] == "recognized"} - {"P1", "P2", "P3"})
    with core.Session() as db:
        events = [(e.kind, e.rule, e.person_name) for e in db.query(Event).all()]
    assert ("alert", "unauthorized_zone", "P2") in events and ("alert", "unauthorized_zone", "P1") not in events
    assert any(k == "alert" and r == "unknown_in_restricted" for k, r, _ in events)
    assert all(e[2] in ("P1", "P2", "P3", "") for e in events)
