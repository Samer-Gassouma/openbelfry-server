"""The shared vectors of group keys, labels and questions (open-belfry/chat main 6e45711,
vectors/groupkeys.json and vectors/forms.json, docs/event-applications.md §5, §11), against the
server's port (groupkeys.py). Only what the belfry does is run: issuing and reading labels,
checking announcements, the current group key, staleness, the questions form. Thread envelopes,
opening entries and answers are the apps' (the belfry can't open them)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from belfry_onboarding import groupkeys
from belfry_onboarding.sealed import sign

DATA = Path(__file__).parent / "data"
SHAS = {
    "groupkeys.json": "858875d2d2ebb98bdbc541af85c8c43bd977405ffd3fc12e75c8d2aa6902a8c9",
    "forms.json": "156ff43e5de9bb03b592016c234208634a3552d6c67d11fb9684d3f70ce32c20",
}


def load(name: str) -> dict:
    raw = (DATA / name).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHAS[name], f"{name} is not the pinned copy"
    return json.loads(raw)


G = load("groupkeys.json")
F = load("forms.json")


def secret(name: str) -> bytes:
    return hashlib.sha256(f"belfry-vector:{name}".encode()).digest()


def trust(case: dict | None = None) -> groupkeys.Trust:
    members = groupkeys.members_of(G["members"]["hosts"], G["relay"], G["hosts_group"])
    assert members is not None
    flat = (case or {}).get("known_list_n") or {}
    dated = (case or {}).get("known_lists") or {}

    def known(account: str, at: int) -> int | None:
        if account in dated:
            ns = [n for n, when in dated[account] if when <= at]
            return max(ns) if ns else None
        return flat.get(account)

    return groupkeys.Trust(G["belfry"], members, known)


def test_the_vectors_are_the_pinned_copies():
    assert G["stale_after"] == groupkeys.STALE and G["rotate_after"] == groupkeys.ROTATE_AGE


@pytest.mark.parametrize("name", sorted(G["labels"]))
def test_the_belfry_signs_a_label_byte_for_byte(name):
    lab = G["labels"][name]
    p = groupkeys.read_proof(lab, G["belfry"])
    if name.endswith("_forged"):
        assert p == "proof"
        return
    assert isinstance(p, dict)
    made = sign(
        secret("belfry"),
        groupkeys.proof_template(p["account"], p["device"], p["list_n"], p["group"], p["at"]),
        bytes(32),
    )
    assert made == lab


@pytest.mark.parametrize("case", G["announcement_checks"], ids=lambda c: c["name"])
def test_announcement_checks(case):
    e = G["announcements"][case["announcement"]]
    got = groupkeys.check_announcement(e, G["hosts_group"], trust(case), case.get("now", G["now"]))
    if case["expect"] != "ok":
        assert got == case["expect"]
        return
    assert isinstance(got, dict)
    want = dict(case.get("parsed") or {})
    assert {k: got.get(k) for k in want} == want


@pytest.mark.parametrize("case", G["current"], ids=lambda c: c["name"])
def test_the_current_group_key(case):
    valid = []
    for name in case["valid"]:
        a = groupkeys.check_announcement(
            G["announcements"][name], G["hosts_group"], trust(), G["now"]
        )
        assert isinstance(a, dict), name
        valid.append(a)
    held = [G["announcements"][n]["id"] for n in case["held"]]
    got = groupkeys.current_group_key(valid, held)
    assert got is not None and got["id"] == G["announcements"][case["expect"]]["id"]


@pytest.mark.parametrize("case", G["stale"], ids=lambda c: c["name"])
def test_staleness(case):
    a = groupkeys.check_announcement(
        G["announcements"][case["announcement"]], G["hosts_group"], trust(), G["now"]
    )
    assert isinstance(a, dict)
    assert groupkeys.is_stale(a, case["now"]) is case["expect"]


@pytest.mark.parametrize("case", F["form_cases"], ids=lambda c: c["name"])
def test_the_questions_form(case):
    evs = [F["form_events"][n] for n in case["events"]]
    got = groupkeys.current_form(evs, F["event_id"], case["hosts"])
    if case["expect"] is None:
        assert got is None
        return
    assert got is not None
    assert {k: got[k] for k in case["expect"]} == case["expect"]


@pytest.mark.parametrize("item", F["field_tags"], ids=lambda i: i["field"]["id"])
def test_a_field_tag_reads_back(item):
    assert groupkeys.parse_field(item["tag"]) == item["field"]
