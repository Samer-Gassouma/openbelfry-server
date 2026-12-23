"""The website's versions (siteversions.py), their page on the console (websitepage.py) and
their pictures (siteshots.py): docs/website-versions.md, SRV-143."""

from __future__ import annotations

import hashlib
import json
import re
import time
from types import SimpleNamespace

import httpx
import pytest
from coincurve import PrivateKey

from belfry_onboarding import (
    community,
    followers,
    homepage,
    membersite,
    selftests,
    siteshots,
    siteversions,
    testbrowser,
    website,
    websitepage,
)
from belfry_onboarding.nip46check import sign_event
from belfry_onboarding.settings import Settings

from .fakes import flash_of
from .test_console import CONSOLE, belfry, make_admin, member, sign_in, web  # noqa: F401 — fixtures

NOW = int(time.time())


def h(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def shas(files: dict[str, bytes]) -> dict[str, str]:
    return {p: h(b) for p, b in files.items()}


ONE = {"/index.html": b"<h1>one</h1>", "/404.html": b"no"}
TWO = {**ONE, "/tickets/index.html": b"tickets", "/tickets/a.css": b"a{}"}
THREE = {**TWO, "/index.html": b"<h1>three</h1>"}
del THREE["/tickets/a.css"]


# ── the versions, from bare snapshots ───────────────────────────────────────────────────────
def snap(n: int, at: int, paths: dict[str, str], note: str = "") -> dict:
    return {
        "id": f"{n:064x}"[::-1],
        "kind": 5128,
        "created_at": at,
        "content": note,
        "pubkey": "a" * 64,
        "tags": [["path", p, s] for p, s in paths.items()],
    }


A, B, C = "1" * 64, "2" * 64, "3" * 64
P1, P2 = {"/index.html": A}, {"/index.html": A, "/ios/index.html": B}
P3 = {"/index.html": C, "/ios/index.html": B}


def root_of(paths):
    return {"kind": 15128, "tags": [["path", p, s] for p, s in paths.items()]}


def test_newest_first_with_what_each_changed():
    got = siteversions.build([snap(2, 20, P2), snap(1, 10, P1), snap(3, 30, P3)], root_of(P3))
    assert [v.at for v in got] == [30, 20, 10]
    assert [v.current for v in got] == [True, False, False]
    assert [v.changed_paths for v in got] == [["/index.html"], ["/ios/index.html"], ["/index.html"]]
    assert siteversions.words(got[1]) == "1 file added in /ios/"


def test_only_the_newest_of_two_same_versions_is_current():
    got = siteversions.build([snap(1, 10, P1), snap(2, 20, P2), snap(3, 30, P1)], root_of(P1))
    assert [v.current for v in got] == [True, False, False]


def test_a_cut_history_does_not_say_what_its_oldest_changed():
    got = siteversions.build([snap(1, 10, P1), snap(2, 20, P2)], None, complete=False)
    assert got[-1].change is None and "isn't known" in siteversions.words(got[-1])
    assert not any(v.current for v in got)


def test_the_code_has_a_preview_codes_form():
    assert re.fullmatch(website.CODE, siteversions.code_of("f0" * 32))


@pytest.mark.parametrize(
    ("said", "by", "of"),
    [
        ("Website updated by Ada, from Bo's version.", "Ada", "Bo"),
        ("Website updated by Ada, from Bo's version, only /ios/ and /a/.", "Ada", "Bo"),
        ("Website updated: proposed by Bo, approved by Ada.", "Ada", "Bo"),
        ("Website published from the server by Ada via Claude.", "Ada via Claude", ""),
        ("Something else.", "an admin", ""),
    ],
)
def test_who_published_an_older_version_is_read_from_its_own_words(said, by, of):
    d = siteversions._said(said)
    assert (d.by, d.author) == (by, of)


@pytest.mark.parametrize(
    ("text", "on"), [("1", True), ("true", True), ("0", False), ("", False), ("no", False)]
)
def test_the_setting_as_docker_passes_it(monkeypatch, text, on):
    monkeypatch.setenv("HOOK_TOKEN", "t")
    monkeypatch.setenv("WEBSITE_VERSIONS", text)
    assert Settings(_env_file=None).website_versions is on
    monkeypatch.delenv("WEBSITE_VERSIONS")
    assert Settings(_env_file=None).website_versions is False


# ── a belfry with a website ─────────────────────────────────────────────────────────────────
@pytest.fixture
def site(web, belfry, relay, router, odoo, authentik, monkeypatch):  # noqa: F811
    """A belfry whose website had three versions; Alice is an admin, signed in."""
    siteversions.forget()
    s = belfry.settings
    s.homepage, s.website_versions, s.relay_url = "nsite", True, "ws://relay.test"
    s.nip05_domain = "belfry.test"
    s.blossom_public_url = "https://blossom.belfry.test"
    blobs: dict[str, bytes] = {}

    def held(request):
        sha = request.url.path.lstrip("/")
        return httpx.Response(200, content=blobs[sha]) if sha in blobs else httpx.Response(404)

    def put(request):
        body = request.read()
        blobs[h(body)] = body
        return httpx.Response(200, json={})

    router.route(host="blossom-gate", method="HEAD").mock(side_effect=held)
    router.route(host="blossom-gate", method="PUT").mock(side_effect=put)
    router.route(host="blossom", method="GET").mock(side_effect=held)
    monkeypatch.setattr(homepage, "RelayPublisher", lambda url, timeout=0: relay)
    monkeypatch.setattr(website, "PUBLIC_RELAYS", [])
    logged: list[tuple[str, list]] = []
    monkeypatch.setattr(
        website, "changelog", lambda svc, text, tags=None: logged.append((text, tags or []))
    )
    key = homepage.belfry_key(s)
    for n, files in enumerate((ONE, TWO, THREE)):
        blobs.update({h(b): b for b in files.values()})
        tags = [["path", p, x] for p, x in shas(files).items()]
        at = NOW - 3000 + 1000 * n
        note = f"Website updated by Ada{n}, from Bo's version."
        relay.events += [
            sign_event(key.secret, {"kind": 15128, "created_at": at, "content": "", "tags": tags}),
            sign_event(key.secret, {"kind": 5128, "created_at": at, "content": note, "tags": tags}),
        ]
    alice = member(odoo, "Alice")
    make_admin(authentik, "alice@example.org")
    csrf = sign_in(web, belfry, alice)
    yield SimpleNamespace(
        svc=belfry, web=web, relay=relay, blobs=blobs, logged=logged, csrf=csrf, router=router
    )
    siteversions.forget()


def page(site) -> str:
    r = site.web.get("/website", headers=CONSOLE)
    assert r.status_code == 200
    return r.text


def post(site, url, /, **data):
    return site.web.post(
        url, headers=CONSOLE, data={"csrf": site.csrf, **data}, follow_redirects=False
    )


def settled():
    """The round behind the page (siteversions.want) is over."""
    assert siteversions._working.acquire(timeout=10)
    siteversions._working.release()


def vs(site):
    return siteversions.versions(site.svc)[0]


def live(site):
    return siteversions.live_root(site.svc)


def snaps(site):
    return [e for e in site.relay.events if e["kind"] == 5128]


def test_the_page_lists_the_versions_with_what_each_changed(site):
    text = page(site)
    assert text.count('<article class="wcard') == 3
    now, second, first = vs(site)
    assert text.index(now.code) < text.index(second.code) < text.index(first.code)
    assert "On the website now" in text and text.count("Go back to this version") == 2
    assert f'href="/website/back/{now.code}"' not in text
    assert "Published by Ada1, Bo’s version" in text
    # the second: what it changed, by place, against the first
    card = text.split('<article class="wcard')[2]
    assert "<b>/tickets/</b><span>2 files added</span>" in card and "/tickets/a.css" in card
    assert (
        f'href="https://{second.code}.preview.belfry.test/" target="_blank" rel="noopener"' in card
    )
    assert 'wshots">' not in text  # no picture: no empty frame
    for e in snaps(site):
        assert e["id"] not in text


def test_off_or_not_an_admin_the_page_is_the_one_from_before(site, odoo, authentik):
    site.svc.settings.website_versions = False
    text = page(site)
    assert "How it gets updated" in text and "Go back" not in text
    code = siteversions.code_of(snaps(site)[0]["id"])
    for path in (f"/website/back/{code}", "/website/members-back"):
        assert "Only admins" in flash_of(
            site.web.get(path, headers=CONSOLE, follow_redirects=False)
        )
    for path in (f"/website/back/{code}", "/website/check", "/website/publish"):
        assert "Only admins" in flash_of(post(site, path, ref="x", live=live(site)["id"]))
    host = {"Host": f"{code}.preview.belfry.test"}
    assert site.web.get("/", headers=host).status_code == 404
    # on, for a member who is no admin: the same as before too
    site.svc.settings.website_versions = True
    site.csrf = sign_in(site.web, site.svc, member(odoo, "Mia"))
    assert "How it gets updated" in page(site) and "Go back" not in page(site)
    ask = site.web.get(f"/website/back/{code}", headers=CONSOLE, follow_redirects=False)
    assert "Only admins" in flash_of(ask)
    for path in (
        f"/website/back/{code}",
        "/website/check",
        "/website/publish",
        "/website/members-back",
    ):
        assert "Only admins" in flash_of(post(site, path, ref="x", live=live(site)["id"]))
    assert len(snaps(site)) == 3


def test_a_wrong_token_does_nothing(site):
    first = vs(site)[-1]
    site.csrf = "x" * 16
    for path in (f"/website/back/{first.code}", "/website/check", "/website/publish"):
        assert "Only admins" in flash_of(post(site, path, ref="x", live=live(site)["id"]))
    assert len(snaps(site)) == 3


def test_a_snapshot_of_another_key_or_altered_is_no_version(site):
    other = PrivateKey()
    tags = [["path", p, x] for p, x in shas(ONE).items()]
    theirs = sign_event(
        other.secret, {"kind": 5128, "created_at": NOW, "content": "", "tags": tags}
    )
    altered = {**snaps(site)[0], "content": "Website updated by Mallory.", "created_at": NOW}
    # …also when the relay hands them out for the belfry's own
    real = site.relay.query
    site.relay.query = lambda f, sign: [*real(f, sign), theirs, altered]
    assert len(vs(site)) == 3 and "Mallory" not in page(site)
    assert siteversions.find(site.svc, theirs["id"]) is None
    assert siteversions.by_code(site.svc, siteversions.code_of(theirs["id"])) is None


def test_a_version_has_a_host_of_its_own_with_exactly_its_files(site):
    first = vs(site)[-1]
    host = {"Host": f"{first.code}.preview.belfry.test"}
    r = site.web.get("/", headers=host)
    assert r.content == ONE["/index.html"] and r.headers["x-robots-tag"] == "noindex"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert site.web.get("/tickets/", headers=host).status_code == 404  # came later
    ask = site.web.get(
        "/internal/preview-host",
        params={"domain": f"{first.code}.preview.belfry.test"},
        headers={"Host": "onboarding"},
    )
    assert ask.status_code == 200
    ask = site.web.get(
        "/internal/preview-host",
        params={"domain": "aaaaaaaa.preview.belfry.test"},
        headers={"Host": "onboarding"},
    )
    assert ask.status_code == 404
    old = site.web.get(
        f"/v/{first.code}/", headers={"Host": "preview.belfry.test"}, follow_redirects=False
    )
    assert old.headers["location"] == f"https://{first.code}.preview.belfry.test/"
    # a file that is not what its hash says is never shown
    siteversions.forget()
    site.blobs[h(ONE["/index.html"])] = b"<script>evil</script>"
    r = site.web.get("/", headers=host)
    assert r.status_code == 502 and "evil" not in r.text


def test_unknown_codes_do_not_make_the_relay_work(site):
    siteversions.by_code(site.svc, "aaaaaaaa")
    asked = []
    real = site.relay.query
    site.relay.query = lambda f, sign: asked.append(f) or real(f, sign)
    for code in ("aaaaaaab", "aaaaaaac", "aaaaaaad"):
        assert siteversions.by_code(site.svc, code) is None
    assert asked == []


def test_going_back_asks_first_then_publishes_a_new_version(site, monkeypatch):
    ran = []

    async def tests(app, version):
        ran.append(version)

    monkeypatch.setattr(websitepage, "test_after", tests)
    first = vs(site)[-1]
    before = live(site)
    ask = site.web.get(f"/website/back/{first.code}", headers=CONSOLE)
    assert "Go back to this version?" in ask.text and before["id"] in ask.text
    assert "→" in ask.text
    assert "<b>/ (front page)</b><span>changed</span>" in ask.text
    assert "<b>/tickets/</b><span>removed</span>" in ask.text
    assert len(snaps(site)) == 3  # asking changes nothing
    r = post(site, f"/website/back/{first.code}", live=before["id"])
    assert "Done" in flash_of(r), flash_of(r)
    now = live(site)
    assert homepage.manifest_paths(now) == shas(ONE) and len(snaps(site)) == 4
    text, _ = site.logged[-1]
    assert text.startswith("**Website rolled back** by Alice: back to the version of ")
    got = vs(site)
    assert len(got) == 4 and [v.current for v in got] == [True, False, False, False]
    assert ran == [got[0].id]
    text = page(site)
    assert "Published by Alice" in text and "Back to the version of" in text
    assert "Same as now" in text  # the first one: nothing to go back to
    # the same form again (two people, or two taps): the live site moved since
    r = post(site, f"/website/back/{first.code}", live=before["id"])
    assert "changed since this page was opened" in flash_of(r) and len(snaps(site)) == 4
    r = post(site, f"/website/back/{first.code}", live=now["id"])
    assert "is the website now" in flash_of(r) and len(snaps(site)) == 4
    # and going back is itself undone the same way
    third = got[1]
    r = post(site, f"/website/back/{third.code}", live=now["id"])
    assert "Done" in flash_of(r) and homepage.manifest_paths(live(site)) == shas(THREE)


def test_a_version_with_a_file_gone_is_shown_without_the_way_back(site):
    first = vs(site)[-1]
    del site.blobs[h(ONE["/index.html"])]  # the first two versions' front page
    text = page(site)
    assert text.count("Some files of this version are gone.") == 2
    assert "Go back to this version" not in text and f"{first.code}.preview" in text
    r = site.web.get(f"/website/back/{first.code}", headers=CONSOLE, follow_redirects=False)
    assert "can't go back" in flash_of(r)
    r = post(site, f"/website/back/{first.code}", live=live(site)["id"])
    assert "gone from the file server" in flash_of(r) and len(snaps(site)) == 3


def test_ten_at_first_then_more(site, monkeypatch):
    monkeypatch.setattr(siteversions, "PAGE", 2)
    text = page(site)
    assert text.count('<article class="wcard') == 2 and 'href="/website?n=4"' in text
    more = site.web.get("/website?n=4", headers=CONSOLE).text
    assert more.count('<article class="wcard') == 3 and "Show more" not in more
    odd = site.web.get("/website?n=<b>&msg=evil", headers=CONSOLE)
    assert odd.status_code == 200 and "evil" not in odd.text


def test_what_an_older_version_lacks_comes_from_its_message_in_website(site, monkeypatch):
    key = PrivateKey()
    shot = "https://blossom.belfry.test/" + "e" * 64 + ".png"
    first, second = vs(site)[-1], vs(site)[-2]

    def note(at, by, text, k=key):
        return sign_event(
            k.secret,
            {
                "kind": 9,
                "created_at": at,
                "content": f"**Website updated** by {by}: {text}\n{shot}\n---\nx",
                "tags": [["h", "website"], ["imeta", f"url {shot}", "alt Front page"]],
            },
        )

    notes = [note(first.at + 3, "Ada0", "a <b>new</b> look"), note(second.at + 900, "Ada1", "late")]
    fake = SimpleNamespace(query=lambda f, sign: notes)
    monkeypatch.setattr(followers, "_relay", lambda svc: (fake, None))
    site.svc.groups = SimpleNamespace(key=key)
    got = siteversions.details(site.svc, vs(site))
    assert got[first.id].summary == "a <b>new</b> look"
    assert got[first.id].shots[0]["url"] == shot
    assert got[second.id].summary == "" and got[second.id].shots == []  # too long after
    text = page(site)
    assert "A &lt;b&gt;new&lt;/b&gt; look" in text and f'src="{shot}"' in text
    # a message of somebody else that looks like the belfry's
    notes[:] = [note(first.at + 3, "Ada0", "fake", PrivateKey())]
    assert siteversions.details(site.svc, vs(site))[first.id].summary == ""


def test_the_tests_run_after_going_back_and_never_stop_it(site, monkeypatch):
    import asyncio

    now = vs(site)[0]
    app = SimpleNamespace(state=SimpleNamespace(services=site.svc))
    monkeypatch.setattr(selftests, "wanted_before", lambda svc, what: what == "website")
    states = []

    async def run(app, names, by):
        states.append(websitepage._after(site.svc)["state"])
        return [SimpleNamespace(status=selftests.FAILED, title="Follow <by> mail", name="follow")]

    monkeypatch.setattr(selftests, "run", run)
    asyncio.run(websitepage.test_after(app, now.id))
    assert states == ["running"]
    text = page(site)
    assert "tests failed: Follow &lt;by&gt; mail" in text
    # about another version than the live one: said no more
    asyncio.run(websitepage.test_after(app, vs(site)[1].id))
    assert "tests failed" not in page(site)


# ── publishing ──────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def bo(site, monkeypatch):
    """Bo's nsite: a new tickets page, on the belfry's own relay and file server."""
    key = PrivateKey()
    pub = key.public_key_xonly.format().hex()
    files = {
        "/index.html": b"<h1>bo's front</h1>",
        "/tickets/index.html": b"new tickets",
        "/tickets/new.png": b"png",
    }

    def put(files, at=NOW - 50):
        site.blobs.update({h(b): b for b in files.values()})
        site.relay.events.append(
            sign_event(
                key.secret,
                {
                    "kind": 35128,
                    "created_at": at,
                    "content": "",
                    "tags": [["d", "web"], *[["path", p, x] for p, x in shas(files).items()]],
                },
            )
        )

    put(files)
    monkeypatch.setattr(
        community, "names_for", lambda svc, keys: {k: "Bo" if k == pub else "x" for k in keys}
    )
    from belfry_onboarding import nostr

    return SimpleNamespace(ref=f"{nostr.hex_to_npub(pub)}/web", put=put, files=files, pub=pub)


def fields(text: str) -> dict[str, str]:
    """The hidden fields of the Publish form."""
    form = text.split('action="/website/publish"')[1].split("</form>")[0]
    return dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))


def test_publish_a_part_after_a_check(site, bo):
    assert '<details class="wnew" id="new"><summary>' in page(site)  # folded
    r = post(site, "/website/check", where="site", path="/tickets/", ref=bo.ref, summary="Prices")
    text = r.text
    assert '<details class="wnew" id="new" open>' in text
    assert "This changes only /tickets/.</h3>" in text
    assert "<b>/tickets/</b><span>changed</span>" in text and "1 technical file<" in text
    assert "Bo’s version" in text and "Publish on belfry.test" in text and ">Open ↗" in text
    assert len(snaps(site)) == 3
    f = fields(text)
    r = post(site, "/website/publish", **{k: v for k, v in f.items() if k != "csrf"})
    assert "Published: 2 files" in flash_of(r), flash_of(r)
    got = homepage.manifest_paths(live(site))
    assert got["/index.html"] == h(THREE["/index.html"])  # outside the path: as it was
    assert got["/tickets/new.png"] == h(b"png")
    text = page(site)
    assert "Prices" in text and "Published by Alice, Bo’s version" in text
    # the same form again: the website moved
    r = post(site, "/website/publish", **{k: v for k, v in f.items() if k != "csrf"})
    assert "changed since this page was opened" in flash_of(r) and len(snaps(site)) == 4


def test_what_was_checked_is_what_is_published(site, bo):
    f = fields(post(site, "/website/check", where="site", path="", ref=bo.ref).text)
    f.pop("csrf")
    bo.put({**bo.files, "/index.html": b"something else"}, at=NOW - 10)
    r = post(site, "/website/publish", **f)
    assert "changed since you checked it" in flash_of(r) and len(snaps(site)) == 3


def test_a_tampered_file_is_not_published(site, bo):
    f = fields(post(site, "/website/check", where="site", path="/tickets/", ref=bo.ref).text)
    f.pop("csrf")
    site.blobs[h(b"new tickets")] = b"evil"
    r = post(site, "/website/publish", **f)
    assert "not found" in flash_of(r) and len(snaps(site)) == 3


@pytest.mark.parametrize(
    ("data", "words"),
    [
        ({"path": "/../x/"}, "The path starts with /"),
        ({"path": "/.well-known/x.json"}, "The path starts with /"),
        ({"path": "tickets"}, "The path starts with /"),
        ({"path": "/docs/"}, "no files in /docs/"),
        ({"ref": "https://example.org/"}, "not a version this belfry can read"),
        ({"ref": "<script>alert(1)</script>"}, "not a version this belfry can read"),
        ({"where": "proxy"}, "Pick where"),
        ({"where": "members"}, "Pick where"),  # this belfry has no members' pages
    ],
)
def test_a_check_that_fails_says_why_and_offers_nothing(site, bo, data, words):
    r = post(site, "/website/check", **{"where": "site", "path": "", "ref": bo.ref, **data})
    assert words in r.text and 'action="/website/publish"' not in r.text
    assert "<script>alert" not in r.text
    data = {"where": "site", "path": "", "ref": bo.ref, "live": "", "files": "", **data}
    assert words.split("/docs/")[0] in flash_of(post(site, "/website/publish", **data))
    assert len(snaps(site)) == 3


def test_an_earlier_versions_address_is_not_published_from_the_form(site, bo):
    first = vs(site)[-1]
    r = post(site, "/website/check", ref=siteversions.url(site.svc, first))
    assert "That is an earlier version" in r.text and 'action="/website/publish"' not in r.text


@pytest.fixture
def members(site, monkeypatch, tmp_path):
    site.svc.settings.members_site_dir = str(tmp_path / "pages")
    monkeypatch.setattr(membersite, "home", lambda s: "https://members.belfry.test")
    return site


def test_publish_for_members_only_and_go_back(members, bo):
    site, s = members, members.svc.settings
    membersite.publish(s, {"/index.md": b"# Hello", "/rules.md": b"# Rules"})
    data = {"where": "members", "path": "/tickets/", "ref": bo.ref}
    text = post(site, "/website/check", **data).text
    assert "This changes only /tickets/: 2 files added." in text
    assert "Publish on members.belfry.test" in text
    f = fields(text)
    f.pop("csrf")
    r = post(site, "/website/publish", **f)
    assert "Published on the members' pages: 4 files" in flash_of(r), flash_of(r)
    assert set(membersite.hashes(s)) == {
        "/index.md",
        "/rules.md",
        "/tickets/index.html",
        "/tickets/new.png",
    }
    assert len(snaps(site)) == 3  # nothing of it is public
    assert "changed since" in flash_of(post(site, "/website/publish", **f))
    # the version kept from before, and back again
    assert 'href="/website/members-back"' in page(site)
    ask = site.web.get("/website/members-back", headers=CONSOLE).text
    was = membersite.live_id(s)
    assert was in ask and "4 files now → 2 files after" in ask
    assert "Done" in flash_of(post(site, "/website/members-back", live=was))
    assert set(membersite.hashes(s)) == {"/index.md", "/rules.md"}
    assert "changed since" in flash_of(post(site, "/website/members-back", live=was))
    r = post(site, "/website/members-back", live=membersite.live_id(s))
    assert "Done" in flash_of(r) and len(membersite.hashes(s)) == 4


def test_members_pages_keep_their_own_rules(members, bo):
    site = members
    bo.put({"/index.html": b"x", "/me/index.html": b"x"}, at=NOW - 20)
    text = post(site, "/website/check", where="members", ref=bo.ref).text
    assert "the belfry&#x27;s own on this host" in text or "belfry's own" in text
    bo.put({"/index.html": b"x", "/run.exe": b"x"}, at=NOW - 10)
    text = post(site, "/website/check", where="members", ref=bo.ref).text
    assert "The members" in text and 'action="/website/publish"' not in text


# ── what a visitor sees differently ─────────────────────────────────────────────────────────
def test_two_builds_of_a_generator_say_what_a_visitor_sees(site, bo):
    from .test_sitediff import NEW, OLD, build

    def publish(files, at):
        bo.put(files, at=NOW - 40 + at)
        f = fields(post(site, "/website/check", where="site", path="", ref=bo.ref).text)
        f.pop("csrf")
        r = post(site, "/website/publish", **f)
        assert "Published" in flash_of(r), flash_of(r)
        time.sleep(1.05)  # versions are a second apart

    publish(build(OLD, 0), 1)
    publish(build(NEW, 1), 2)
    text, _ = site.logged[-1]
    assert "\n---\nNothing visible changed (a new build).\n" in text and " files: " in text
    publish(build(OLD, 0, price="€300"), 3)
    assert "\n---\n/tickets/ changed.\n" in site.logged[-1][0]
    got = page(site).split('<article class="wcard')
    assert "<h3>/tickets/ changed</h3>" in got[1]
    assert "<b>/tickets/</b><span>changed</span>" in got[1]
    assert "technical files<" in got[1] and "/_next/" in got[1]
    assert "<h3>A new build</h3>" in got[2]
    assert "Nothing visible changed (a new build)." in got[2]
    # going back to it says the same way what changes
    ask = site.web.get(f"/website/back/{vs(site)[1].code}", headers=CONSOLE).text
    assert "<b>/tickets/</b><span>changed</span>" in ask and "technical files<" in ask


def test_it_is_worked_out_once_behind_the_page(site, monkeypatch):
    calls = []
    real = siteversions.see
    monkeypatch.setattr(siteversions, "see", lambda *a: calls.append(1) or real(*a))
    text = page(site)
    assert "<b>/tickets/</b><span>2 files added</span>" in text  # the files until then
    settled()
    text = page(site)
    assert len(calls) == 3 and "/tickets/ added" in text and "1 technical file<" in text
    settled()
    assert len(calls) == 3
    # a file that is gone: the files are listed, and it is not tried for ever
    siteversions.record(site.svc, vs(site)[0].id, seen={})
    del site.blobs[h(THREE["/index.html"])]
    for _ in range(6):
        siteversions._not_before[0] = 0.0
        assert "<b>/ (front page)</b><span>1 file changed</span>" in page(site)
        settled()
    assert len(calls) == 3 + siteversions.TRIES


def test_with_the_setting_off_nothing_is_read_for_the_message(site):
    snapshot = vs(site)[0].id
    site.svc.settings.website_versions = False
    assert siteversions.told(site.svc, snapshot) == ""


# ── approving a member's proposal ───────────────────────────────────────────────────────────
def test_an_approved_version_is_copied_here_first(site, bo):
    key = PrivateKey()
    pub = key.public_key_xonly.format().hex()
    body, far = b"<h1>from afar</h1>", {}
    manifest = sign_event(
        key.secret,
        {
            "kind": 35128,
            "created_at": NOW - 40,
            "content": "",
            "tags": [
                ["d", "website"],
                ["path", "/index.html", h(body)],
                ["server", "http://plain.test"],
                ["server", "https://far.test"],
            ],
        },
    )
    shot = "https://blossom.belfry.test/" + "d" * 64 + ".png"
    prop = sign_event(
        key.secret,
        {
            "kind": 1,
            "created_at": NOW - 30,
            "content": "New",
            "tags": [
                ["t", "website"],
                ["p", homepage.belfry_pubkey(site.svc.settings)],
                ["subject", "From <afar>"],
                ["a", f"35128:{pub}:website"],
                ["imeta", f"url {shot}"],
            ],
        },
    )
    site.relay.events += [manifest, prop]
    site.router.get(f"https://far.test/{h(body)}").mock(
        side_effect=lambda r: httpx.Response(200, content=far.get("body", b"evil"))
    )
    text = page(site)
    assert "Waiting for approval" in text and "From &lt;afar&gt;" in text and shot in text
    assert text.index("Waiting for approval") < text.index("Current version")
    files = homepage.aggregate_hash({"/index.html": h(body)})
    assert f'name="files" value="{files}"' in text
    path = f"/website/{prop['id']}/approve"
    r = post(site, path, files="0" * 64)
    assert "changed since this page was opened" in flash_of(r)
    r = post(site, path, files=files)  # the server gives something else than the hash says
    assert "Not published" in flash_of(r) and len(snaps(site)) == 3
    far["body"] = body
    assert "Published" in flash_of(post(site, path, files=files))
    assert site.blobs[h(body)] == body
    text = page(site)
    assert "Waiting for approval" not in text and "Some files" not in text and shot in text


# ── the belfry's own pictures ───────────────────────────────────────────────────────────────
def test_the_picture_is_of_the_first_page_that_changed(site):
    now, second, first = vs(site)
    assert siteshots.page_of(now) == "/" and siteshots.page_of(second) == "/tickets/"
    second.change = website.Change(["/villagers/_.html", "/a/b.html"], [], [], {})
    assert siteshots.page_of(second) == "/a/b.html"


class Wire:
    """The tests' browser at the other end of the DevTools socket: it asks for the page's
    address, and for one elsewhere, when told to go to it."""

    def __init__(self):
        self.out, self.answers, self.gone = [], [], []

    def send(self, raw):
        m = json.loads(raw)
        method = m["method"]
        if method.startswith("Fetch."):
            self.answers.append((method, m["params"]))
        result = {
            "Target.createBrowserContext": {"browserContextId": "c"},
            "Target.createTarget": {"targetId": "t"},
            "Target.attachToTarget": {"sessionId": "s"},
            "Page.captureScreenshot": {"data": "anBlZw=="},
        }.get(method, {})
        self.out.append({"id": m["id"], "result": result})
        if method == "Page.navigate":
            self.gone.append(m["params"]["url"])
            for n, u in enumerate((m["params"]["url"], "https://elsewhere.test/x.js")):
                p = {"requestId": str(n), "request": {"url": u, "method": "GET"}}
                self.out.append({"method": "Fetch.requestPaused", "params": p})
            self.out.append({"method": "Page.loadEventFired", "params": {}})

    def recv(self, timeout=0):
        if not self.out:
            raise TimeoutError
        return json.dumps(self.out.pop(0))

    def close(self):
        pass


def test_a_version_without_pictures_gets_one_once(site, monkeypatch):
    s = site.svc.settings
    wires = []

    def connect(settings, allowed, make):
        wires.append(Wire())
        b = make(wires[-1], allowed)
        b.start()
        return b

    monkeypatch.setattr(testbrowser, "connect", connect)
    monkeypatch.setattr(testbrowser, "SETTLE", 0.01)
    monkeypatch.setattr(siteshots.Window, "wait", lambda self, n: None)
    page(site)
    settled()  # what each changed is worked out first: the picture is of that page
    assert wires == []  # no tests' browser here: no picture
    s.tests_browser_url = "http://tests-browser:9222"
    siteshots._state.update(busy=False, taken=0, not_before=0.0)
    page(site)
    until = time.time() + 10
    while siteshots._state["busy"] and time.time() < until:
        time.sleep(0.02)
    assert len(wires) == 3
    second = vs(site)[1]
    assert wires[1].gone == [f"https://{second.code}.preview.belfry.test/tickets/"]
    (how, sent), (refused, _) = wires[1].answers[-2:]
    assert how == "Fetch.fulfillRequest" and refused == "Fetch.failRequest"
    assert sent["responseCode"] == 200 and sent["body"] == "dGlja2V0cw=="  # its own file
    text = page(site)
    assert text.count('wshots">') == 3 and h(b"jpeg") in text
    assert len(wires) == 3  # once


def test_a_browser_that_does_not_answer_is_left_alone_for_a_while(site, monkeypatch):
    tried = []

    def connect(*a):
        tried.append(1)
        raise testbrowser.Unreachable("no")

    monkeypatch.setattr(testbrowser, "connect", connect)
    site.svc.settings.tests_browser_url = "http://tests-browser:9222"
    siteshots._state.update(busy=False, taken=0, not_before=0.0)
    page(site)
    settled()
    page(site)
    until = time.time() + 5
    while siteshots._state["busy"] and time.time() < until:
        time.sleep(0.02)
    page(site)
    assert tried == [1]
    siteshots._state.update(not_before=0.0)


def test_the_relay_away_is_said(site):
    site.relay.fail = True
    r = site.web.get("/website", headers=CONSOLE)
    assert r.status_code == 200 and "could not be read just now" in r.text
    assert "Nothing published yet" not in r.text
