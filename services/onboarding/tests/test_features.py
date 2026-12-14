"""Sales and Printed cards are parts an admin adds; a new belfry's menu has neither."""

import pytest

from belfry_onboarding import console, features


class Params:
    """A register that keeps parameters, and has nothing sold or printed."""

    def __init__(self):
        self.kept = {}

    def param(self, key, default=""):
        return self.kept.get(key, default)

    def set_param(self, key, value):
        self.kept[key] = value

    def card_list(self):
        return []


class Svc:
    def __init__(self):
        self.odoo = Params()


@pytest.fixture
def services(monkeypatch):
    monkeypatch.setattr(features, "_in_use", lambda svc, name: False)
    return Svc()


@pytest.fixture(autouse=True)
def _fresh():
    features.forget()
    yield
    features.forget()


def _titles(who):
    return [t for _s, items in console.menu_items(who) for _h, t, _i in items]


def test_a_new_belfry_has_neither_in_its_menu(services):
    assert features.enabled(services, fresh=True) == set()
    titles = _titles({"admin": True})
    assert "Sales" not in titles and "Printed cards" not in titles
    assert "Website" in titles and "Apps" in titles


def test_an_admin_adds_and_removes_one(services):
    features.set_enabled(services, "cards", True)
    assert "Printed cards" in _titles({"admin": True})
    assert "Sales" not in _titles({"admin": True})
    assert "Printed cards" not in _titles({"admin": False})
    features.set_enabled(services, "cards", False)
    assert "Printed cards" not in _titles({"admin": True})


def test_one_already_in_use_stays_until_removed(services, monkeypatch):
    monkeypatch.setattr(features, "_in_use", lambda svc, name: name == "sales")
    assert features.enabled(services, fresh=True) == {"sales"}
    features.set_enabled(services, "sales", False)
    assert features.enabled(services, fresh=True) == set()


def test_an_unknown_part_is_refused(services):
    with pytest.raises(ValueError):
        features.set_enabled(services, "wallet", True)
