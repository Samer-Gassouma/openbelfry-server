"""Live-like test of belfry-relay:private-2f21979-3 on a side port (throwaway keys).

  live.py gen DIR      make keys.json and the config variants in DIR (with the real renderer)
  live.py PHASE DIR    run the checks of PHASE against ws://127.0.0.1:PORT
"""
import importlib.util, json, os, re, secrets, sys, time
from pathlib import Path

PORT = os.environ.get("RELAYTEST_PORT", "3391")
URL = f"ws://127.0.0.1:{PORT}"
OURS = "wss://relay.belfry.brussels"
LABEL = os.environ.get("RELAYTEST_LABEL", "image -2")
REFUSED = "restricted: this sign-in was made for another relay"
results = []


def check(case, name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  [{case}] {name}" + (f"   -> {detail}" if detail and not ok else ""))


def load_renderer():
    spec = importlib.util.spec_from_file_location("relay_whitelist", "/work/relay_whitelist.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def gen(d: Path):
    from coincurve import PrivateKey

    rw = load_renderer()
    keys = {}
    for name in ("a", "b", "reader", "stranger", "late"):
        sk = secrets.token_bytes(32)
        keys[name] = {"sk": sk.hex(), "pk": PrivateKey(sk).public_key_xonly.format().hex()}
    (d / "keys.json").write_text(json.dumps(keys))
    os.chmod(d / "keys.json", 0o600)
    template = Path("/work/rnostr.toml").read_text()
    members = [keys[k]["pk"] for k in ("a", "b")]
    reader = [keys["reader"]["pk"]]
    wl = sorted(members + reader)
    full = rw.render(template, wl, "Relay test", reader, ["wss://relay.belfry.brussels", "ws://relay:8080"])
    assert 'hosts = ["relay", "relay.belfry.brussels"]' in full, full
    empty = rw.render(template, wl, "Relay test", reader, [])
    assert "hosts = []" in empty
    nosection = re.sub(r"^\[auth_hosts\]\nhosts = .*\n", "", empty, flags=re.M)
    assert "auth_hosts]" not in nosection.replace("# [auth_hosts]", "") or "[auth_hosts]\n" not in nosection
    moved = rw.render(template, wl, "Relay test", reader, ["relay.moved.example"])
    bad = full.replace('hosts = ["relay", "relay.belfry.brussels"]', 'hosts = ["wss://relay.belfry.brussels"]')
    assert bad != full
    report = full.replace("# belfry:relay-hosts", "# belfry:relay-hosts\nreport_only = true")
    late = rw.render(template, sorted(wl + [keys["late"]["pk"]]), "Relay test", reader, ["relay.moved.example"])
    for name, text in {"full": full, "empty": empty, "nosection": nosection, "moved": moved, "bad": bad, "report": report, "late": late}.items():
        (d / f"cfg_{name}.toml").write_text(text)
    print("generated", sorted(p.name for p in d.iterdir()))


def client():
    from websockets.sync.client import connect
    from belfry_onboarding.nip46check import sign_event

    class C:
        def __init__(self):
            self.ws = connect(URL, open_timeout=5)
            msg = json.loads(self.ws.recv(timeout=5))
            assert msg[0] == "AUTH", msg
            self.challenge = msg[1]
            self.n = 0

        def auth(self, key, relays, challenge=None):
            tags = [["challenge", challenge or self.challenge]] + [["relay", r] for r in relays]
            ev = sign_event(bytes.fromhex(key["sk"]), {"kind": 22242, "created_at": int(time.time()), "tags": tags, "content": ""})
            self.ws.send(json.dumps(["AUTH", ev]))
            while True:
                msg = json.loads(self.ws.recv(timeout=5))
                if msg[0] == "OK" and msg[1] == ev["id"]:
                    return msg[2], msg[3] if len(msg) > 3 else ""

        def req(self, flt):
            self.n += 1
            sub = f"s{self.n}"
            self.ws.send(json.dumps(["REQ", sub, flt]))
            events = []
            while True:
                msg = json.loads(self.ws.recv(timeout=5))
                if msg[0] == "EVENT" and msg[1] == sub:
                    events.append(msg[2])
                elif msg[0] == "EOSE" and msg[1] == sub:
                    self.ws.send(json.dumps(["CLOSE", sub]))
                    return "EOSE", events
                elif msg[0] == "CLOSED" and msg[1] == sub:
                    return "CLOSED", msg[2]

        def publish(self, key, kind, tags, content=""):
            ev = sign_event(bytes.fromhex(key["sk"]), {"kind": kind, "created_at": int(time.time()), "tags": tags, "content": content})
            self.ws.send(json.dumps(["EVENT", ev]))
            while True:
                msg = json.loads(self.ws.recv(timeout=5))
                if msg[0] == "OK" and msg[1] == ev["id"]:
                    return msg[2], (msg[3] if len(msg) > 3 else ""), ev

        def close(self):
            try:
                self.ws.close()
            except Exception:
                pass

    return C


def accepted_and_works(C, case, key, url):
    c = C()
    ok, why = c.auth(key, [url])
    check(case, f"AUTH tagged {url!r} accepted", ok is True, why)
    kind, got = c.req({"kinds": [1], "limit": 5})
    check(case, f"  REQ served after it ({url!r})", kind == "EOSE", got)
    ok, why, ev = c.publish(key, 1, [], f"relaytest {url}")
    check(case, f"  EVENT stored after it ({url!r})", ok is True, why)
    kind, got = c.req({"ids": [ev["id"]]})
    check(case, f"  and read back ({url!r})", kind == "EOSE" and [e["id"] for e in got] == [ev["id"]], got)
    c.close()


def refused(C, case, key, relays, label):
    c = C()
    ok, why = c.auth(key, relays)
    check(case, f"AUTH {label} refused with the message", ok is False and why == REFUSED, (ok, why))
    kind, got = c.req({"kinds": [1], "limit": 1})
    check(case, f"  a following REQ gets auth-required ({label})", kind == "CLOSED" and str(got).startswith("auth-required:"), (kind, got))
    ok, why, _ = c.publish(key, 1, [], "must not be stored")
    check(case, f"  a following EVENT gets auth-required ({label})", ok is False and why.startswith("auth-required:"), (ok, why))
    c.close()


def main():
    phase, d = sys.argv[1], Path(sys.argv[2])
    if phase == "gen":
        return gen(d)
    K = json.loads((d / "keys.json").read_text())
    C = client()
    a, b, reader, stranger, late = (K[k] for k in ("a", "b", "reader", "stranger", "late"))

    if phase == "main":  # config: hosts = ["relay", "relay.belfry.brussels"]
        accepted_and_works(C, 1, a, OURS)
        for url in (
            "ws://relay.belfry.brussels",
            "https://relay.belfry.brussels",
            "wss://relay.belfry.brussels:443",
            "ws://relay.belfry.brussels:8080/some/path",
            "wss://Relay.Belfry.BRUSSELS",
            "WSS://relay.belfry.brussels/",
            "wss://relay.belfry.brussels.",
            "wss://relay.belfry.brussels/?x=1#y",
        ):
            accepted_and_works(C, 2, a, url)
        accepted_and_works(C, 3, a, "ws://relay:8080")
        refused(C, 4, a, ["wss://relay.primal.net"], "tagged wss://relay.primal.net (right challenge, whitelisted key)")
        refused(C, 4, a, ["wss://relay.belfry.brussels.primal.net"], "tagged a look-alike host")
        refused(C, 4, a, ["wss://relay.belfry.brussels@relay.primal.net"], "with user info")
        refused(C, 4, a, ["wss://relay.belfry.brussels", "wss://relay.primal.net"], "with two relay tags, one of them ours")
        refused(C, 4, a, ["relay.belfry.brussels"], "tagged a bare host, no scheme")
        refused(C, 5, a, [], "without a relay tag")
        # refused, then the right AUTH on the same connection
        c = C()
        c.auth(a, ["wss://relay.primal.net"])
        ok, why = c.auth(a, [OURS])
        check(4, "after a refusal the right AUTH on the same connection signs in", ok is True, why)
        c.close()
        # other checks unchanged
        c = C()
        ok, why = c.auth(a, [OURS], challenge="not-the-challenge")
        check(1, "right relay, wrong challenge: still invalid", ok is False and why.startswith("invalid:"), why)
        c.close()
        c = C()
        ok, why = c.auth(stranger, [OURS])
        kind, got = c.req({"kinds": [1], "limit": 1})
        check(1, "a key not on the whitelist: signs in, then restricted (as -2)", ok is True and kind == "CLOSED" and str(got).startswith("restricted:"), (ok, why, kind, got))
        c.close()
        # 8: private kinds (patches 0001 / 0003)
        ca, cb, cr = C(), C(), C()
        for c, k in ((ca, a), (cb, b), (cr, reader)):
            assert c.auth(k, [OURS])[0]
        ok, why, ev = ca.publish(a, 8572, [["p", b["pk"]]], "sealed")
        check(8, "8572 with p = B stored", ok is True, why)
        kind, got = cb.req({"kinds": [8572], "#p": [b["pk"]]})
        check(8, "own 8572 by #p: served", kind == "EOSE" and [e["id"] for e in got] == [ev["id"]], (kind, got))
        kind, got = cb.req({"kinds": [8572]})
        check(8, "8572 without #p: CLOSED restricted", kind == "CLOSED" and str(got).startswith("restricted:"), (kind, got))
        kind, got = ca.req({"kinds": [8572], "#p": [b["pk"]]})
        check(8, "another member's 8572 by their #p: CLOSED restricted", kind == "CLOSED" and str(got).startswith("restricted:"), (kind, got))
        kind, got = ca.req({"ids": [ev["id"]]})
        check(8, "by id, not a recipient: left out", kind == "EOSE" and got == [], (kind, got))
        kind, got = cr.req({"kinds": [8572]})
        check(8, "the readers key reads all, without #p", kind == "EOSE" and ev["id"] in [e["id"] for e in got], (kind, got))
        cu = C()
        kind, got = cu.req({"kinds": [8572], "#p": [b["pk"]]})
        check(8, "unauthenticated: auth-required", kind == "CLOSED" and str(got).startswith("auth-required:"), (kind, got))
        old = __import__("belfry_onboarding.nip46check", fromlist=["sign_event"]).sign_event(
            bytes.fromhex(a["sk"]), {"kind": 8572, "created_at": int(time.time()) - 400, "tags": [["p", b["pk"]]], "content": "old"})
        ca.ws.send(json.dumps(["EVENT", old]))
        while True:
            msg = json.loads(ca.ws.recv(timeout=5))
            if msg[0] == "OK" and msg[1] == old["id"]:
                break
        check(8, "8572 dated 400 s ago: refused invalid", msg[2] is False and msg[3].startswith("invalid:"), msg)
        for c in (ca, cb, cr, cu):
            c.close()

    elif phase in ("empty", "nosection"):  # 6: no list / no section = as image -2
        label = "hosts = []" if phase == "empty" else "section removed"
        for relays, what in ((["wss://relay.primal.net"], "tagged wss://relay.primal.net"), ([], "without a relay tag"), (["nonsense"], "tagged nonsense"), ([OURS], "tagged ours")):
            c = C()
            ok, why = c.auth(a, relays)
            kind, got = c.req({"kinds": [1], "limit": 1})
            check(6, f"{label}: AUTH {what} accepted and REQ served", ok is True and kind == "EOSE", (ok, why, kind, got))
            c.close()

    elif phase == "hold":  # 7: a connection signed in before a reload; left open by the caller
        pass

    elif phase == "moved":  # 7: config rewritten in place to hosts = ["relay.moved.example"]
        c = C()
        ok, why = c.auth(a, [OURS])
        check(7, "after the reload a new connection tagged the old host is refused", ok is False and why == REFUSED, (ok, why))
        c.close()
        c = C()
        ok, why = c.auth(a, ["wss://relay.moved.example"])
        kind, got = c.req({"kinds": [1], "limit": 1})
        check(7, "after the reload a new connection tagged the new host is accepted", ok is True and kind == "EOSE", (ok, why, kind, got))
        c.close()

    elif phase == "bad":  # an invalid list written in place: the previous (moved) stays
        c = C()
        ok, why = c.auth(a, ["wss://relay.moved.example"])
        check(7, "invalid hosts value written: relay up, previous list kept (new host accepted)", ok is True, (ok, why))
        c.close()
        c = C()
        ok, why = c.auth(a, [OURS])
        check(7, "invalid hosts value written: previous list kept (old host refused)", ok is False and why == REFUSED, (ok, why))
        c.close()

    elif phase == "report":  # report_only = true with the full list
        c = C()
        ok, why = c.auth(a, ["wss://relay.primal.net"])
        check(7, "report_only: a wrong tag is accepted (and logged)", ok is True, (ok, why))
        c.close()

    elif phase == "back":  # the full list again
        refused(C, 7, a, ["wss://relay.primal.net"], "tagged wss://relay.primal.net, after reloading the full list again")
        accepted_and_works(C, 7, a, OURS)

    elif phase == "old":  # 9: image -2 with the new template (full list rendered)
        c = C()
        ok, why = c.auth(a, ["wss://relay.primal.net"])
        kind, got = c.req({"kinds": [1], "limit": 1})
        check(9, f"{LABEL}, new template: AUTH tagged wss://relay.primal.net accepted (section ignored)", ok is True and kind == "EOSE", (ok, why, kind, got))
        c.close()
        c = C()
        ok, why = c.auth(late, [OURS])
        kind, got = c.req({"kinds": [1], "limit": 1})
        check(9, f"{LABEL}: a key not yet on the whitelist is not served", ok is True and kind == "CLOSED" and str(got).startswith(("restricted:", "auth-required:")), (ok, why, kind, got))
        c.close()

    elif phase == "old-reloaded":  # 9: config rewritten in place with one more key on the whitelist
        c = C()
        ok, why = c.auth(late, [OURS])
        kind, got = c.req({"kinds": [1], "limit": 1})
        check(9, f"{LABEL}: reloads the new template in place (the added key now reads)", ok is True and kind == "EOSE", (ok, why, kind, got))
        c.close()
        c = C()
        ok, why = c.auth(a, ["wss://relay.primal.net"])
        check(9, f"{LABEL} after the reload: still no relay check", ok is True, (ok, why))
        c.close()

    print(f"{phase}: {sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)


main()
