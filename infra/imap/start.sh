#!/bin/sh
# Belfry's Dovecot (docs/imap.md §7): Caddy's certificate for IMAP_HOST, doveadm's API key (the
# hook token), the compiled Sieve script, then Dovecot. The certificate is copied again every
# six hours (Caddy renews about every 60 days) and Dovecot reloaded.
set -eu
H="${IMAP_HOST:?IMAP_HOST}"
RUN=/run/belfry-imap
mkdir -p "$RUN"
chmod 700 "$RUN"

copy() {
  for c in /caddy/caddy/certificates/*/"$H"/"$H".crt; do
    [ -f "$c" ] || continue
    k="${c%.crt}.key"
    [ -f "$k" ] || continue
    cp "$c" "$RUN/cert.new" && cp "$k" "$RUN/key.new"
    chmod 600 "$RUN/key.new"
    mv "$RUN/cert.new" "$RUN/cert.pem" && mv "$RUN/key.new" "$RUN/key.pem"
    return 0
  done
  return 1
}

until copy; do
  echo "belfry-imap: no certificate for $H yet; looking again in a minute"
  sleep 60
done

umask 077
{
  echo "ssl_cert = <$RUN/cert.pem"
  echo "ssl_key = <$RUN/key.pem"
  echo "doveadm_api_key = $(cat /run/secrets/hook_token)"
} > "$RUN/local.conf"
cp /etc/dovecot/belfry.sieve "$RUN/belfry.sieve"
chmod 644 "$RUN/belfry.sieve"
chmod 755 "$RUN"
chmod 600 "$RUN/local.conf" "$RUN/key.pem"
sievec "$RUN/belfry.sieve"
chmod 644 "$RUN/belfry.svbin"
chown 1000:1000 /srv/mail

dovecot -F &
pid=$!
trap 'kill "$pid" 2>/dev/null; wait "$pid"; exit 0' TERM INT
while kill -0 "$pid" 2>/dev/null; do
  sleep 21600 &
  wait $! || true
  copy && doveadm reload || true
done
wait "$pid"
