"""Signs in (tagged our host), then every 2 s asks again on the same connection for 20 s."""
import json, os, sys, time
from pathlib import Path
from websockets.sync.client import connect
from belfry_onboarding.nip46check import sign_event

K = json.loads((Path(sys.argv[1]) / "keys.json").read_text())["a"]
ws = connect(f"ws://127.0.0.1:{os.environ['RELAYTEST_PORT']}")
ch = json.loads(ws.recv(timeout=5))[1]
ev = sign_event(bytes.fromhex(K["sk"]), {"kind": 22242, "created_at": int(time.time()), "tags": [["challenge", ch], ["relay", "wss://relay.belfry.brussels"]], "content": ""})
ws.send(json.dumps(["AUTH", ev]))
assert json.loads(ws.recv(timeout=5))[2] is True
out = []
for i in range(10):
    ws.send(json.dumps(["REQ", f"h{i}", {"kinds": [1], "limit": 1}]))
    while True:
        msg = json.loads(ws.recv(timeout=5))
        if msg[0] in ("EOSE", "CLOSED") and msg[1] == f"h{i}":
            out.append(msg[0])
            break
    ws.send(json.dumps(["CLOSE", f"h{i}"]))
    time.sleep(2)
print("PASS  [7]" if set(out) == {"EOSE"} else "FAIL  [7]", "a connection signed in before the reloads keeps being served:", out, flush=True)
