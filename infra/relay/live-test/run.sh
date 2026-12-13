#!/bin/bash
# Live-like test of the relay image on a side port. Only touches /root/relay-build-3/live and
# the containers relaytest3, relaytest3-old, relaytest3-client.
set -u
L=/root/relay-build-3/live
NEW=belfry-relay:private-2f21979-3
OLD=belfry-relay:private-2f21979-2
PORT=3391
py() {  # a throwaway client from the onboarding image (python, websockets, coincurve)
  docker run --rm --name relaytest3-client --network host -e RELAYTEST_PORT=$PORT -e RELAYTEST_LABEL="${LABEL:-image -2}" \
    -v $L/work:/work:ro -v $L/state:/state --entrypoint python belfry-onboarding /work/live.py "$@"
}
wait_up() { for i in $(seq 1 30); do (exec 3<>/dev/tcp/127.0.0.1/$PORT) 2>/dev/null && return 0; sleep 0.5; done; echo "relay not up"; return 1; }
put() { cat "$L/state/cfg_$1.toml" > "$L/config/rnostr.toml"; sleep 3; }   # in place, like the service

mkdir -p $L/state $L/config $L/data $L/data-old $L/data-official
chmod 777 $L/state $L/config $L/data $L/data-old $L/data-official
py gen /state || exit 1

echo "== image $NEW =="
cat $L/state/cfg_full.toml > $L/config/rnostr.toml; chmod 666 $L/config/rnostr.toml
docker run -d --name relaytest3 -p 127.0.0.1:$PORT:8080 -v $L/config:/rnostr/config -v $L/data:/rnostr/data $NEW >/dev/null
wait_up || { docker logs relaytest3 2>&1 | tail -20; exit 1; }
grep -A1 '^\[auth_hosts\]' $L/config/rnostr.toml
py main /state
# 7: a connection signed in before the reload stays signed in
docker run -d --name relaytest3-hold --network host -e RELAYTEST_PORT=$PORT -v $L/work:/work:ro -v $L/state:/state \
  --entrypoint python belfry-onboarding /work/hold.py /state >/dev/null
sleep 3
put moved;     py moved /state
put bad;       py bad /state
sleep 6; echo "held connection (signed in before the reloads, tagged the old host):"; docker logs relaytest3-hold 2>&1 | tail -3
put report;    py report /state
put full;      py back /state
put empty;     py empty /state
put nosection; grep -c '^\[auth_hosts\]' $L/config/rnostr.toml; py nosection /state
put full;      py back /state
echo "-- relay log lines about config and refusals:"
docker logs relaytest3 2>&1 | grep -i "reload\|invalid\|error\|auth_hosts\|no registered\|another relay" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-220 | sort | uniq -c | sort -rn | head -20
docker rm -f relaytest3 relaytest3-hold >/dev/null
echo "-- image -3 started with an invalid hosts value:"
mkdir -p $L/config-bad $L/data-bad; chmod 777 $L/config-bad $L/data-bad
cat $L/state/cfg_bad.toml > $L/config-bad/rnostr.toml
docker run -d --name relaytest3-bad -v $L/config-bad:/rnostr/config -v $L/data-bad:/rnostr/data $NEW >/dev/null
sleep 4
docker inspect -f 'running={{.State.Running}} exit={{.State.ExitCode}}' relaytest3-bad
docker logs relaytest3-bad 2>&1 | sed 's/\x1b\[[0-9;]*m//g' | grep -i "auth_hosts" | cut -c1-240 | head -3
docker rm -f relaytest3-bad >/dev/null

echo "== image $OLD with the new template =="
cat $L/state/cfg_full.toml > $L/config/rnostr.toml
docker run -d --name relaytest3-old -p 127.0.0.1:$PORT:8080 -v $L/config:/rnostr/config -v $L/data-old:/rnostr/data $OLD >/dev/null
wait_up || { docker logs relaytest3-old 2>&1 | tail -20; }
docker inspect -f 'running={{.State.Running}}' relaytest3-old
py old /state
put late;      py old-reloaded /state
echo "-- old relay log lines about config:"
docker logs relaytest3-old 2>&1 | grep -i "reload\|invalid\|error\|auth_hosts\|no registered" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-220 | head -10
docker rm -f relaytest3-old >/dev/null
echo "== the official image (rnostr v0.4.9, by id) with the new template =="
OFFICIAL=c022e4384f8f
cat $L/state/cfg_full.toml > $L/config/rnostr.toml
docker run -d --name relaytest3-official -p 127.0.0.1:$PORT:8080 -v $L/config:/rnostr/config -v $L/data-official:/rnostr/data $OFFICIAL >/dev/null
wait_up || { docker logs relaytest3-official 2>&1 | tail -20; }
docker inspect -f 'running={{.State.Running}}' relaytest3-official
LABEL="official image" py old /state
put late;      LABEL="official image" py old-reloaded /state
docker logs relaytest3-official 2>&1 | grep -i "reload\|invalid\|error\|auth_hosts" | sed 's/\x1b\[[0-9;]*m//g' | cut -c1-220 | head -10
docker rm -f relaytest3-official >/dev/null
echo "== done =="
