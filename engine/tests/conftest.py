"""Tests run with a licence that is always valid, except the tests about licences themselves."""
import pytest

from fr_engine import license as lic

REAL_CHECK = lic.LicenseManager.check


def _always_valid(self, site_mode=None):
    self.state, self.payload = "valid", {"id": "test", "customer": "Tests", "issued": "2026-01-01", "expires": None,
                                         "machine": self.fp, "mode": "any", "cameras": 0}
    return "valid"


@pytest.fixture(scope="session", autouse=True)
def _licensed_session():
    patch = pytest.MonkeyPatch()
    patch.setattr(lic.LicenseManager, "check", _always_valid)
    yield
    patch.undo()


@pytest.fixture(autouse=True)
def licensed(monkeypatch, request):
    if "real_license" in request.keywords:
        monkeypatch.setattr(lic.LicenseManager, "check", REAL_CHECK)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_license: the test exercises real licence checking")
