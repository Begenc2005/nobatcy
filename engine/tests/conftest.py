"""Tests run with a licence that is always valid, except the tests about licences themselves."""
import os
from pathlib import Path

import pytest

from fr_engine import license as lic
from fr_engine import modelcrypt

REAL_CHECK, REAL_KEY = lic.LicenseManager.check, lic.LicenseManager.model_key
TEST_MODEL_KEY = bytes(range(32))


def _always_valid(self, site_mode=None):
    self.state, self.payload = "valid", {"id": "test", "customer": "Tests", "issued": "2026-01-01", "expires": None,
                                         "fp": self.fp, "mode": "any", "cameras": 0}
    return "valid"


@pytest.fixture(scope="session", autouse=True)
def _licensed_session():
    patch = pytest.MonkeyPatch()
    patch.setattr(lic.LicenseManager, "check", _always_valid)
    patch.setattr(lic.LicenseManager, "model_key", lambda self: TEST_MODEL_KEY if self.valid else None)
    yield
    patch.undo()


@pytest.fixture(autouse=True)
def licensed(monkeypatch, request):
    if "real_license" in request.keywords:
        monkeypatch.setattr(lic.LicenseManager, "check", REAL_CHECK)
        monkeypatch.setattr(lic.LicenseManager, "model_key", REAL_KEY)


@pytest.fixture(scope="session")
def encrypted_models(tmp_path_factory):
    """The test models (plain .onnx in FR_TEST_MODELS) encrypted with the test key, as the engine expects them."""
    src = os.environ.get("FR_TEST_MODELS")
    if not src:
        pytest.skip("FR_TEST_MODELS is not set")
    dst = tmp_path_factory.mktemp("models")
    for f in Path(src).rglob("*.onnx"):
        modelcrypt.encrypt_file(f, dst / f.relative_to(src), TEST_MODEL_KEY)
    return dst


def pytest_configure(config):
    config.addinivalue_line("markers", "real_license: the test exercises real licence checking")
