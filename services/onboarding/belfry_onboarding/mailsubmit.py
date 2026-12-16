"""Mail apps send through the belfry: the ``mail-submit`` service (docs/imap.md §6).

SMTP submission on 465 (TLS from the start) and 587 (STARTTLS, required before AUTH), only
with the IMAP setting on (compose profile ``imap``). AUTH PLAIN / LOGIN against the member's
app passwords (``/internal/imap/login``, which answers a short session token); each message
goes to ``/internal/imap/send`` with that token, where the onboarding service checks the
sender and sends it the way the apps' mail goes out (mail.submit). Nothing is queued here.

The certificate is Caddy's for IMAP_HOST (the domain by default), as mail-in reads it; without
one this service waits: no login ever travels in the clear.

    python -m belfry_onboarding.mailsubmit
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import ssl
from base64 import b64decode

import httpx
from aiosmtpd.smtp import SMTP, AuthResult, Envelope, LoginPassword, Session

from . import mailfront

log = logging.getLogger("belfry.mailsubmit")

HOST = os.environ.get("IMAP_HOST", "") or mailfront.DOMAIN
BACKEND = mailfront.BACKEND
SMTPS_PORT = int(os.environ.get("SUBMIT_TLS_PORT", "4465"))
STARTTLS_PORT = int(os.environ.get("SUBMIT_PORT", "4587"))
MAX_RCPT = mailfront.MAX_RCPT


class Submission(SMTP):
    """aiosmtpd's SMTP with AUTH that asks the onboarding service (aiosmtpd's own
    authenticator is called without await)."""

    def __init__(self, handler: Handler, **kwargs):
        super().__init__(handler, **kwargs)
        self.belfry = handler

    async def _check(self, mechanism: str, data: LoginPassword) -> AuthResult:
        session = await self.belfry.login(
            data.login.decode("utf-8", "replace"),
            data.password.decode("utf-8", "replace"),
            str((self.session.peer or ("",))[0]) if self.session else "",
        )
        if not session:
            return AuthResult(success=False, handled=False)
        return AuthResult(success=True, auth_data=session)

    async def auth_PLAIN(self, _, args):  # noqa: N802
        if len(args) == 1:
            value = await self.challenge_auth("")
            if value is None or not isinstance(value, bytes):
                return AuthResult(success=False)
        else:
            try:
                value = b64decode(args[1].encode(), validate=True)
            except Exception:  # noqa: BLE001
                await self.push("501 5.5.2 Can't decode base64")
                return AuthResult(success=False, handled=True)
        try:
            _, login, password = value.split(b"\x00")
        except ValueError:
            await self.push("501 5.5.2 Can't split auth value")
            return AuthResult(success=False, handled=True)
        return await self._check("PLAIN", LoginPassword(login, password))

    async def auth_LOGIN(self, _, args):  # noqa: N802
        if len(args) == 1:
            login = await self.challenge_auth(self.AuthLoginUsernameChallenge)
            if not isinstance(login, bytes):
                return AuthResult(success=False)
        else:
            try:
                login = b64decode(args[1].encode(), validate=True)
            except Exception:  # noqa: BLE001
                await self.push("501 5.5.2 Can't decode base64")
                return AuthResult(success=False, handled=True)
        password = await self.challenge_auth(self.AuthLoginPasswordChallenge)
        if not isinstance(password, bytes):
            return AuthResult(success=False)
        return await self._check("LOGIN", LoginPassword(login, password))


class Handler:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {mailfront.token()}"}

    async def login(self, user: str, password: str, ip: str) -> str | None:
        try:
            r = await self.http.post(
                f"{BACKEND}/internal/imap/login",
                json={"user": user[:320], "password": password[:200], "ip": ip},
                headers=self._headers(),
            )
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("login: backend: %s", exc)
            return None
        return str(data.get("session") or "") if data.get("ok") else None

    async def handle_MAIL(self, server, session: Session, envelope: Envelope, address, options):  # noqa: N802
        if not session.authenticated:
            return "530 5.7.0 Authentication required"
        envelope.mail_from = address
        envelope.mail_options.extend(options)
        return "250 OK"

    async def handle_RCPT(self, server, session: Session, envelope: Envelope, address, options):  # noqa: N802
        if not session.authenticated:
            return "530 5.7.0 Authentication required"
        if len(envelope.rcpt_tos) >= MAX_RCPT:
            return "452 4.5.3 Too many recipients"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session: Session, envelope: Envelope):  # noqa: N802
        if not session.authenticated:
            return "530 5.7.0 Authentication required"
        raw = envelope.original_content or envelope.content or b""
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        headers = {
            **self._headers(),
            "Content-Type": "message/rfc822",
            "X-Session": str(session.auth_data or ""),
            "X-Mail-From": str(envelope.mail_from or "")[:320],
            "X-Rcpt": ",".join(envelope.rcpt_tos),
        }
        try:
            r = await self.http.post(f"{BACKEND}/internal/imap/send", content=raw, headers=headers)
            r.raise_for_status()
            return mailfront.reply(r.json())
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("data: backend: %s", exc)
            return "451 4.3.0 Try again later"


def smtp(handler: Handler, ctx: ssl.SSLContext | None, starttls: bool) -> Submission:
    return Submission(
        handler,
        hostname=HOST,
        ident="Belfry",
        data_size_limit=mailfront.MAX_BYTES,
        enable_SMTPUTF8=True,
        decode_data=False,
        # 587: STARTTLS before anything; 465: the socket is TLS already
        tls_context=ctx if starttls else None,
        require_starttls=starttls,
        auth_required=True,
        auth_require_tls=starttls,
    )


async def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s %(message)s"
    )
    ctx = None
    while ctx is None:
        files = mailfront.cert_files(HOST)
        if files:
            with contextlib.suppress(OSError, ssl.SSLError):
                ctx = mailfront._context(files)
        if ctx is None:
            log.info("no certificate for %s yet: not listening", HOST)
            await asyncio.sleep(300)
    async with httpx.AsyncClient(timeout=120.0) as http:
        handler = Handler(http)
        loop = asyncio.get_running_loop()
        plain = await mailfront.listen(loop, lambda: smtp(handler, ctx, True), STARTTLS_PORT)
        tls = await loop.create_server(
            lambda: smtp(handler, ctx, False), host=["0.0.0.0", "::"], port=SMTPS_PORT, ssl=ctx
        )
        log.info("submission on %d (STARTTLS) and %d (TLS) for %s", STARTTLS_PORT, SMTPS_PORT, HOST)
        async with plain, tls:
            # Caddy renews about every 60 days: a restart a day picks the new one up (compose
            # restarts the service; open sessions are short)
            await asyncio.sleep(86400)


if __name__ == "__main__":
    asyncio.run(main())
