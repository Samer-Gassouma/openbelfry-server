"""The pure rules of group keys, device labels and event questions, ported from the web core
(open-belfry/chat ``src/core/enc/groupkeys.ts`` and ``src/core/forms.ts`` at 6e45711), checked
against the shared vectors ``tests/data/groupkeys.json`` and ``tests/data/forms.json``
(docs/event-applications.md §5, §11). No store, no network: eventthreads.py feeds them.

Only what the belfry does is here: issuing and checking labels, checking announcements, picking
the current group key, staleness, and reading the questions form. The belfry never opens an
entry, never reads answers (they are inside the encrypted thread).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

LABEL = 1985
LABEL_NS = "belfry/device"
LABEL_MEMBER = "member-device"
KEY = 8571
ROLE_GROUP = "group"
ROTATE_AGE = 30 * 86400
STALE = 37 * 86400
FUTURE = 900  # a key (or a label) dated more than 15 minutes ahead is refused
FORM = 30168
PROMPT = "prompt"

_N = re.compile(r"^[1-9][0-9]{0,8}$")
_HEX = re.compile(r"^[0-9a-f]{64}$")
_FIELD_ID = re.compile(r"^[a-z0-9]{4,8}$")
MAX_FIELDS, MAX_LABEL, MAX_OPTIONS = 50, 500, 50
RENDERS = {"text": ("shortText", "paragraph"), "option": ("radioButton", "checkboxes")}


def is_key(v: Any) -> bool:
    return isinstance(v, str) and bool(_HEX.match(v))


def _valid(e: Any) -> bool:
    from .sealed import valid_event

    return isinstance(e, dict) and valid_event(e)


def _tags(e: dict[str, Any], name: str) -> list[list[str]]:
    return [t for t in e.get("tags", []) if isinstance(t, list) and t and t[0] == name]


def _one(e: dict[str, Any], name: str) -> str | None:
    v = _tags(e, name)
    return v[0][1] if len(v) == 1 and len(v[0]) > 1 else None


# ── labels ──────────────────────────────────────────────────────────────────────────────────
def proof_template(account: str, device: str, list_n: int, group: str, at: int) -> dict[str, Any]:
    """The label, unsigned (the belfry key signs it)."""
    return {
        "kind": LABEL,
        "created_at": at,
        "content": "",
        "tags": [
            ["L", LABEL_NS],
            ["l", LABEL_MEMBER, LABEL_NS],
            ["p", account],
            ["device", device],
            ["list", account, str(list_n)],
            ["h", group],
        ],
    }


def read_proof(label: Any, belfry: str) -> dict[str, Any] | str:
    if not _valid(label) or label.get("kind") != LABEL or label.get("pubkey") != belfry:
        return "proof"
    if _one(label, "L") != LABEL_NS or not any(
        len(t) > 2 and t[1] == LABEL_MEMBER and t[2] == LABEL_NS for t in _tags(label, "l")
    ):
        return "proof"
    account, device, group = _one(label, "p"), _one(label, "device"), _one(label, "h")
    lst = _tags(label, "list")
    if (
        not is_key(account)
        or not is_key(device)
        or not group
        or len(lst) != 1
        or len(lst[0]) < 3
        or lst[0][1] != account
        or not _N.match(lst[0][2] or "")
    ):
        return "proof"
    return {
        "id": label["id"],
        "account": account,
        "device": device,
        "group": group,
        "list_n": int(lst[0][2]),
        "at": int(label["created_at"]),
    }


def proof_of(e: dict[str, Any]) -> Any:
    p = _tags(e, "proof")
    if len(p) != 1 or len(p[0]) < 2:
        return None
    try:
        return json.loads(p[0][1])
    except (TypeError, ValueError):
        return None


def members_of(ev: Any, relay: str, group: str) -> set[str] | None:
    """The members of GROUP from its 39002 / 39001 as the groups relay signed it."""
    if not _valid(ev) or ev.get("kind") not in (39001, 39002) or ev.get("pubkey") != relay:
        return None
    if _one(ev, "d") != group:
        return None
    return {t[1] for t in _tags(ev, "p") if len(t) > 1 and is_key(t[1])}


class Trust:
    def __init__(
        self,
        belfry: str,
        members: set[str],
        known_list_n: Callable[[str, int], int | None] | None = None,
    ):
        self.belfry, self.members, self.known_list_n = belfry, members, known_list_n


def check_proof(
    label: Any, device: str, account: str, group: str, at: int, t: Trust
) -> dict[str, Any] | str:
    """A label for DEVICE writing as ACCOUNT in GROUP, measured from AT (the date of the event
    it proves): at most 37 days before, 15 minutes after."""
    p = read_proof(label, t.belfry)
    if isinstance(p, str):
        return p
    if p["device"] != device:
        return "proof_device"
    if p["account"] != account:
        return "proof_account"
    if p["group"] != group:
        return "proof_group"
    if p["at"] > at + FUTURE or at - p["at"] > STALE:
        return "proof_old"
    # behind only against the newest list of that account dated at or before AT (a later list
    # never makes an older message unreadable)
    known = t.known_list_n(account, at) if t.known_list_n else None
    if known is not None and p["list_n"] < known:
        return "proof_behind"
    if account not in t.members:
        return "not_member"
    return p


# ── announcements ───────────────────────────────────────────────────────────────────────────
def check_announcement(e: Any, group: str, t: Trust, now: int) -> dict[str, Any] | str:
    """§5 checks 1–4 (anyone). Valid → the announcement; else a reason code."""
    if not _valid(e) or e.get("kind") != KEY or _one(e, "role") != ROLE_GROUP:
        return "shape"
    h, gp, n_s = _one(e, "h"), _one(e, "d"), _one(e, "n")
    prev, maker = _one(e, "prev"), _one(e, "maker")
    if h != group or not is_key(gp) or not _N.match(n_s or "") or not is_key(maker):
        return "shape"
    if prev is not None and not is_key(prev):
        return "shape"
    n = int(str(n_s))
    if (n == 1) != (prev is None):
        return "shape"
    if e["created_at"] > now + FUTURE:
        return "future"
    try:
        c = json.loads(e.get("content") or "")
    except ValueError:
        return "shape"
    if not isinstance(c, dict) or c.get("maker") != maker:
        return "shape"
    d = c.get("declare")
    if (
        not _valid(d)
        or d.get("kind") != KEY
        or d.get("pubkey") != maker
        or _one(d, "h") != h
        or _one(d, "d") != gp
        or _one(d, "n") != n_s
        or _one(d, "prev") != prev
        or d["created_at"] > now + FUTURE
    ):
        return "declare"
    p = check_proof(proof_of(e), maker, e["pubkey"], group, d["created_at"], t)
    if isinstance(p, str):
        return p
    out: dict[str, Any] = {
        "id": e["id"],
        "group": group,
        "Gp": gp,
        "n": n,
        "maker": maker,
        "account": e["pubkey"],
        "at": d["created_at"],
        "devices": sorted(k for k in c if is_key(k)),
    }
    if prev:
        out["prev"] = prev
    return out


def current_group_key(
    valid: list[dict[str, Any]], held: Iterable[str] = ()
) -> dict[str, Any] | None:
    """The highest n whose prev chains to one the reader holds (or to n = 1); the same n: the
    lowest id. When nothing chains: the highest n, lowest id."""
    if not valid:
        return None
    held_set = set(held)
    ok: dict[str, dict[str, Any]] = {
        a["id"]: a for a in valid if a["n"] == 1 or a["id"] in held_set
    }
    grew = True
    while grew:
        grew = False
        for a in valid:
            if a["id"] in ok or not a.get("prev"):
                continue
            p = ok.get(a["prev"])
            if (p and p["n"] == a["n"] - 1) or (not p and a["prev"] in held_set):
                ok[a["id"]] = a
                grew = True
    pool = list(ok.values()) or valid
    top = max(a["n"] for a in pool)
    return sorted((a for a in pool if a["n"] == top), key=lambda a: a["id"])[0]


def is_stale(a: dict[str, Any], now: int) -> bool:
    return now - a["at"] > STALE


# ── the questions form ──────────────────────────────────────────────────────────────────────
def _json(s: Any) -> Any:
    if not isinstance(s, str):
        return None
    try:
        return json.loads(s)
    except ValueError:
        return None


def parse_field(t: list[Any]) -> dict[str, Any] | None:
    if not t or t[0] != "field" or len(t) < 6:
        return None
    _, fid, typ, label, opt_json, set_json = t[:6]
    if not isinstance(fid, str) or not (_FIELD_ID.match(fid) or fid == PROMPT):
        return None
    if typ not in RENDERS or not isinstance(label, str) or not label.strip():
        return None
    if len(label) > MAX_LABEL:
        return None
    st = _json(set_json)
    if not isinstance(st, dict):
        return None
    render = st.get("renderElement")
    if render is None:
        render = "shortText" if typ == "text" else "radioButton"
    if render not in RENDERS[typ]:
        return None
    options: list[dict[str, str]] = []
    if typ == "option":
        o = _json(opt_json)
        if not isinstance(o, list) or not o or len(o) > MAX_OPTIONS:
            return None
        for x in o:
            if (
                isinstance(x, list)
                and len(x) > 1
                and isinstance(x[0], str)
                and isinstance(x[1], str)
                and x[0]
                and ";" not in x[0]
                and x[1].strip()
            ):
                options.append({"id": x[0], "label": x[1]})
        if len(options) != len(o) or len({x["id"] for x in options}) != len(options):
            return None
    out: dict[str, Any] = {
        "id": fid,
        "render": render,
        "label": label.strip(),
        "options": options,
        "required": st.get("required") is True,
    }
    if isinstance(st.get("tickets"), list):
        tickets = list(dict.fromkeys(x for x in st["tickets"] if isinstance(x, str) and x))
        if tickets:
            out["tickets"] = tickets
    return out


def _is_ev(e: Any) -> bool:
    return (
        isinstance(e, dict)
        and isinstance(e.get("id"), str)
        and isinstance(e.get("pubkey"), str)
        and isinstance(e.get("kind"), int)
        and isinstance(e.get("created_at"), int)
        and isinstance(e.get("tags"), list)
    )


def current_form(evs: Iterable[Any], event_id: str, hosts: Iterable[str]) -> dict[str, Any] | None:
    """The newest 30168 with d = EVENT_ID by a current host; fields breaking a rule left out, a
    repeated field id keeps its first."""
    hs = set(hosts)

    def d_of(e: dict[str, Any]) -> str | None:
        found = next((t for t in e["tags"] if t and t[0] == "d"), None)
        return found[1] if found and len(found) > 1 else None

    cands = [
        e
        for e in evs
        if _is_ev(e) and e["kind"] == FORM and e["pubkey"] in hs and d_of(e) == event_id
    ]
    if not cands:
        return None
    e = sorted(cands, key=lambda x: (-x["created_at"], x["id"]))[0]
    seen: set[str] = set()
    fields: list[dict[str, Any]] = []
    for t in e["tags"]:
        if len(fields) >= MAX_FIELDS:
            break
        f = parse_field(t)
        if f and f["id"] not in seen:
            seen.add(f["id"])
            fields.append(f)
    return {
        "id": e["id"],
        "author": e["pubkey"],
        "d": event_id,
        "coord": f"{FORM}:{e['pubkey']}:{event_id}",
        "at": e["created_at"],
        "fields": fields,
    }
