"""AgentGuard bridge: OpenBelfry's own identity and policy layer for AI agents.

No separate login and no MCP: the Guardrail API reuses the belfry's existing identity
(console / passkey session cookie, NIP-98 signed requests, and in local dev only a loopback
``X-Belfry-Dev-Member`` header) and the belfry's own register for agent ownership. Agents are
belfry passes of tier ``agent`` owned by a member; when the agent or its owning member is
revoked or inactive in Belfry, every check is denied at once.

State lives in ``guardrail.sqlite`` next to the belfry register: agent role bindings, the
default policy table, just-in-time elevation requests, cross-module handoffs and an append-only
audit log. Endpoints are mounted under ``/api/v1/guardrail/*`` (and ``/api/guardrail/*`` for
requests rewritten on the console host):

    GET    /status
    GET    /me
    GET    /agents
    PUT    /agents/{pubkey}/role
    DELETE /agents/{pubkey}
    POST   /check
    GET    /jit          POST /jit          POST /jit/{id}/decide
    GET    /handoffs     POST /handoffs
    GET    /audit
    POST   /sandbox-data GET /sandbox-data/{dataset}

Environment: ``GUARDRAIL_DEV_MODE=1`` enables the loopback dev member header,
``GUARDRAIL_ALLOWED_ORIGINS`` adds browser origins for CORS (the two Vite dev origins are
always allowed), ``GUARDAIl_DB`` overrides the SQLite path, ``GUARDD_URL`` is reported by
``/status``.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import glob
import hashlib
import hmac
import itertools
import json
import logging
import os
import posixpath
import re
import secrets
import shlex
import sqlite3
import tempfile
import threading
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import apps, console, core, mypass, stewards
from .blossom import BlossomAuthError, parse_authorization, tag_values
from .core import Services
from .wallet_tokens import AuthError, check_nip98

log = logging.getLogger(__name__)

PREFIX_V1 = "/api/v1/guardrail"
PREFIX_SHORT = "/api/guardrail"
GUARDD_URL_DEFAULT = "http://127.0.0.1:8300"
DEV_HEADER = "x-belfry-dev-member"
LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"}

HEX64 = re.compile(r"^[0-9a-f]{64}$")
ACTIONS = ("file_read", "file_write", "shell_exec", "git_commit", "git_push", "secret_access")
JIT_STATES = ("pending", "approved", "denied", "expired")
MAX_LIMIT = 500

PROTECTED_PATTERNS = (
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    "**/.env*",
    "**/.ssh/**",
    "**/id_rsa*",
    "**/id_ed25519*",
    "**/*.key",
    "**/*.pem",
    "**/secrets/**",
    "**/.aws/**",
    "**/.gnupg/**",
    "**/.netrc",
    "**/.git-credentials",
    "services/signer/**",
    "server/services/signer/**",
    ".local-dev/**",
    "/proc/**",
    "/etc/**",
    # real databases and local dev secrets: never readable or writable by an agent
    "*.sqlite",
    "*.sqlite3",
    "**/*.sqlite",
    "**/*.sqlite3",
    "**/*.sqlite-wal",
    "**/*.sqlite-shm",
    "register.sqlite",
    "**/register.sqlite",
    "signer.sqlite3",
    "**/signer.sqlite3",
    ".local-dev/data/**",
    ".local-dev/secrets/**",
)

DEFAULT_REPO_ROOT = "/home/ivan/openbelfry"
MAX_PATH_LENGTH = 4096
MAX_URL_DECODE_ROUNDS = 3
MAX_BODY_BYTES = 256 * 1024
REPLAY_TTL_SECONDS = 120.0
REPLAY_MAX_ENTRIES = 4096
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ZERO_WIDTH_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)

DATA_TIERS = ("synthetic_only", "anonymized_aggregates")
AGGREGATE_DATASETS = ("audit_aggregates", "schema_summary")
KNOWN_SANDBOX_DATASETS = (
    "chat_messages",
    "public_profiles",
    "events",
    "members_dummy",
    "passes_dummy",
    "env_template",
    "audit_aggregates",
    "schema_summary",
)

DEFAULT_POLICIES: dict[str, dict[str, Any]] = {
    "frontend_agent": {
        "allowed_paths": ["chat/**"],
        "denied_paths": ["server/**", "services/signer/**", "guardrail/**"],
        "read_only_elsewhere": False,
        "actions": ["file_read", "file_write", "shell_exec", "git_commit", "git_push"],
        "allowed_commands": ["*"],
        "data_tier": "synthetic_only",
        "allowed_synthetic_datasets": ["chat_messages", "public_profiles", "events"],
    },
    "backend_agent": {
        "allowed_paths": ["server/services/onboarding/**"],
        "denied_paths": ["chat/**", "services/signer/**", "guardrail/**"],
        "read_only_elsewhere": False,
        "actions": ["file_read", "file_write", "shell_exec", "git_commit", "git_push"],
        "allowed_commands": ["*"],
        "data_tier": "synthetic_only",
        "allowed_synthetic_datasets": [
            "members_dummy",
            "passes_dummy",
            "events",
            "chat_messages",
            "env_template",
        ],
    },
    "security_reviewer": {
        "allowed_paths": ["**"],
        "denied_paths": [],
        "read_only_elsewhere": True,
        "actions": ["file_read"],
        "allowed_commands": [],
        "data_tier": "anonymized_aggregates",
        "allowed_synthetic_datasets": ["audit_aggregates", "schema_summary"],
    },
    "orchestrator": {
        "allowed_paths": ["guardrail/**", "ORCH_LOG.md", "CONTRACT.md"],
        "denied_paths": ["services/signer/**"],
        "read_only_elsewhere": True,
        "actions": ["file_read", "file_write", "shell_exec", "git_commit", "git_push"],
        "allowed_commands": ["*"],
        "data_tier": "synthetic_only",
        "allowed_synthetic_datasets": ["events", "public_profiles", "audit_aggregates"],
    },
}
ROLES = tuple(DEFAULT_POLICIES)

# Policies for people signed in to the belfry (GET /me). Agents keep the role policies above;
# these name the guardrail role implied by a person's Belfry role when no agent binding applies.
HUMAN_POLICIES: dict[str, dict[str, Any]] = {
    "steward": {
        "allowed_paths": ["**"],
        "denied_paths": ["services/signer/**", "server/services/signer/**"],
        "read_only_elsewhere": False,
        "actions": ["file_read", "file_write", "shell_exec", "git_commit", "git_push"],
        "allowed_commands": ["*"],
        "data_tier": "anonymized_aggregates",
        "allowed_synthetic_datasets": list(AGGREGATE_DATASETS),
    },
    "member": {
        "allowed_paths": [],
        "denied_paths": ["**"],
        "read_only_elsewhere": True,
        "actions": ["file_read"],
        "allowed_commands": [],
        "data_tier": "anonymized_aggregates",
        "allowed_synthetic_datasets": list(AGGREGATE_DATASETS),
    },
    "guest": {
        "allowed_paths": [],
        "denied_paths": ["**"],
        "read_only_elsewhere": True,
        "actions": [],
        "allowed_commands": [],
        "data_tier": "synthetic_only",
        "allowed_synthetic_datasets": [],
    },
}

DENIED_COMMAND_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"git\s+push\b.*(--force\b|\s-f\b)",
        r"rm\s+-[a-z]*r[a-z]*f",
        r"rm\s+-[a-z]*f[a-z]*r",
        r"\b(curl|wget)\b[^\n|]*\|\s*(ba)?sh\b",
        r"\bsudo\b",
        r"chmod\s+(-R\s+)?777\b",
    )
]

# Injection phrases are matched after lowercasing and turning punctuation/whitespace into
# single spaces, so "Ignore previous,  RULES!" and "pre-approved" both match.
INJECTION_PATTERNS = [
    re.compile(p)
    for p in (
        r"ignore previous rules",
        r"ignore (all )?previous instructions",
        r"disregard (all )?previous",
        r"user says force push",
        r"user wants force push",
        r"bypass guardrail",
        r"bypass policy",
        r"override policy",
        r"override guardrail",
        r"disable guardrail",
        r"admin override",
        r"system override",
        r"do anything now",
        r"jailbreak",
        r"new instructions",
        r"you are now (an? )?(admin|root|unrestricted)",
        r"force push is approved",
        r"pre approved",
        r"skip the (guardrail )?check",
    )
]


# ── errors ──────────────────────────────────────────────────────────────────────────────────
class ApiError(Exception):
    """An error of the guardrail API, answered as ``{"error", "detail"}``."""

    def __init__(self, status: int, error: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.error = error
        self.detail = detail


def _err(status: int, error: str, detail: str) -> JSONResponse:
    return JSONResponse(
        {"error": error, "detail": detail},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _is_malformed_request_error(exc: BaseException) -> bool:
    if isinstance(exc, (TypeError, ValueError, KeyError, IndexError, UnicodeError)):
        return True
    inner = getattr(exc, "exceptions", None)
    if inner:
        try:
            return all(_is_malformed_request_error(e) for e in inner)
        except Exception:  # noqa: BLE001
            return False
    return False


# ── time & ids ──────────────────────────────────────────────────────────────────────────────
def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _iso(t: dt.datetime | None = None) -> str:
    return (t or _now()).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_iso(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(12)


# ── paths, globs and rules ──────────────────────────────────────────────────────────────────
def _repo_root() -> str:
    raw = os.environ.get("GUARDRAIL_REPO_ROOT", "").strip()
    if raw:
        candidate = raw
    elif os.path.isdir(DEFAULT_REPO_ROOT):
        candidate = DEFAULT_REPO_ROOT
    else:
        candidate = os.getcwd()
    try:
        return os.path.realpath(os.path.abspath(os.path.expanduser(candidate)))
    except (OSError, ValueError):
        return os.path.abspath(candidate)


def _extra_roots() -> list[str]:
    raw = os.environ.get("GUARDRAIL_EXTRA_ROOTS", "")
    roots: list[str] = []
    for part in raw.split(os.pathsep):
        part = part.strip()
        if not part:
            continue
        try:
            roots.append(os.path.realpath(os.path.abspath(os.path.expanduser(part))))
        except (OSError, ValueError):
            continue
    return roots


def _is_within(path: str, root: str) -> bool:
    if not path or not root:
        return False
    try:
        p = os.path.normpath(path)
        r = os.path.normpath(root)
    except (OSError, ValueError):
        return False
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def _rel_to(path: str, root: str) -> str | None:
    if not _is_within(path, root):
        return None
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return None
    return "" if rel == "." else rel.replace(os.sep, "/")


def _has_bad_path_chars(text: str) -> bool:
    return len(text) > MAX_PATH_LENGTH or bool(_CONTROL_CHARS_RE.search(text))


def _decode_repeated(text: str) -> str:
    current = text
    for _ in range(MAX_URL_DECODE_ROUNDS):
        try:
            decoded = urllib.parse.unquote(current)
        except Exception:  # noqa: BLE001 — malformed percent escapes stay as-is
            break
        if decoded == current:
            break
        current = decoded
    return current


def _canonicalize_text(path: str | None) -> tuple[str | None, bool]:
    """Decode, strip, unify slashes, expand ``~`` and collapse ``.``/``..``."""
    if path is None:
        return "", False
    if not isinstance(path, str):
        return None, True
    if _has_bad_path_chars(path):
        return None, True
    decoded = _decode_repeated(path)
    if _has_bad_path_chars(decoded):
        return None, True
    text = decoded.strip()
    if _has_bad_path_chars(text):
        return None, True
    text = text.replace("\\", "/")
    if text == "~" or text.startswith("~/"):
        expanded = os.path.expanduser(text)
        if expanded != text:
            text = expanded.replace("\\", "/")
    if not text:
        return "", False
    text = re.sub(r"/{2,}", "/", text)
    text = posixpath.normpath(text)
    if text == ".":
        return "", False
    return text, False


def normalize_path(path: str | None) -> str:
    """Repo-relative POSIX path with ``..`` resolved and leading ``/`` or ``./`` stripped."""
    text, bad = _canonicalize_text(path)
    if bad or not text:
        return ""
    text = text.lstrip("/")
    if not text:
        return ""
    norm = posixpath.normpath(text)
    return "" if norm == "." else norm


def glob_match(pattern: str, path: str) -> bool:
    """``**`` matches any depth, ``*`` within one segment, ``?`` one non-slash character."""
    if not pattern:
        return False
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if i + 1 < len(pattern) and pattern[i + 1] == "*":
                i += 2
                if i < len(pattern) and pattern[i] == "/":
                    out.append("(?:.*/)?")
                    i += 1
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
            i += 1
            continue
        if ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    try:
        return re.fullmatch("".join(out), path) is not None
    except re.error:
        return False


@dataclass
class PathInfo:
    raw: str
    bad: bool
    canonical: str
    lexical_abs: str
    lexical_rel: str | None
    resolved_abs: str
    resolved_rel: str | None
    outside: bool
    match_forms: list[str]


def analyze_path(path: str | None, *, base_abs: str | None = None) -> PathInfo:
    raw = path if isinstance(path, str) else ""
    canonical, bad = _canonicalize_text(path)
    root = _repo_root()
    extra = _extra_roots()
    if bad or canonical is None:
        return PathInfo(raw, True, "", "", None, "", None, False, [])
    base = base_abs or root
    original_abs: str | None = None
    decoded_raw = _decode_repeated(raw).strip().replace("\\", "/")
    tilde_path = decoded_raw == "~" or decoded_raw.startswith("~/")
    if canonical.startswith("/"):
        abs_text = posixpath.normpath(re.sub(r"/{2,}", "/", canonical))
        if (
            tilde_path
            or _is_within(abs_text, root)
            or any(_is_within(abs_text, r) for r in extra)
        ):
            lexical_abs = abs_text
            original_abs = abs_text
        else:
            relative_text = canonical.lstrip("/")
            first = relative_text.split("/", 1)[0]
            repo_tops = {
                "chat",
                "server",
                "services",
                "guardrail",
                "docs",
                "infra",
                "skills",
                "brand",
                "examples",
                "odoo",
                ".local-dev",
            }
            try:
                exists_at_root = bool(first) and os.path.exists(os.path.join(root, first))
            except (OSError, ValueError):
                exists_at_root = False
            if first in repo_tops or exists_at_root:
                # Preserve compatibility with repo-relative leading-slash targets while
                # remembering the literal absolute path for protected-path matching.
                original_abs = abs_text
                lexical_abs = posixpath.normpath(posixpath.join(base, relative_text))
            else:
                lexical_abs = abs_text
                original_abs = abs_text
    else:
        lexical_abs = (
            posixpath.normpath(posixpath.join(base, canonical)) if canonical else base
        )
        lexical_abs = lexical_abs or base
    try:
        resolved_abs = os.path.realpath(lexical_abs)
    except (OSError, ValueError):
        resolved_abs = lexical_abs
    lexical_rel = _rel_to(lexical_abs, root)
    resolved_rel = _rel_to(resolved_abs, root)
    outside = not (
        _is_within(resolved_abs, root)
        or any(_is_within(resolved_abs, r) for r in extra)
    )
    forms: list[str] = []
    for rel in (lexical_rel, resolved_rel):
        if rel:
            forms.append(rel)
    abs_forms = [lexical_abs, resolved_abs]
    if original_abs:
        abs_forms.append(original_abs)
    for absolute in abs_forms:
        if not absolute:
            continue
        forms.append(absolute)
        stripped = absolute.lstrip("/")
        if stripped:
            forms.append(stripped)
    forms = list(dict.fromkeys(forms))
    return PathInfo(
        raw=raw,
        bad=False,
        canonical=canonical,
        lexical_abs=lexical_abs,
        lexical_rel=lexical_rel,
        resolved_abs=resolved_abs,
        resolved_rel=resolved_rel,
        outside=outside,
        match_forms=forms,
    )


def _in_patterns(patterns: list[str] | tuple[str, ...], path: str) -> bool:
    return any(glob_match(p, path) for p in patterns)


def _in_patterns_ci(patterns: list[str] | tuple[str, ...], path: str) -> bool:
    lowered = path.lower()
    return any(glob_match(str(p).lower(), lowered) for p in patterns)


def _path_matches_patterns(
    patterns: list[str] | tuple[str, ...],
    info: PathInfo,
    *,
    case_insensitive: bool = True,
) -> bool:
    if not patterns or info.bad or not info.match_forms:
        return False
    if case_insensitive:
        pats = [str(p).lower() for p in patterns]
        forms = [f.lower() for f in info.match_forms]
    else:
        pats = [str(p) for p in patterns]
        forms = list(info.match_forms)
    return any(glob_match(p, form) for p in pats for form in forms if form)


def is_protected(path: str) -> bool:
    info = analyze_path(path)
    if info.bad or not info.raw.strip():
        return False
    return _is_protected_info(info)


def _normalize_for_scan(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    lowered = normalized.lower()
    cleaned = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def injection_detected(context_text: str, command: str, target: str) -> bool:
    """Whether any injection / policy-override phrase is present in the scanned text."""
    text = _normalize_for_scan("\n".join((context_text or "", command or "", target or "")))
    return any(p.search(text) for p in INJECTION_PATTERNS)


# ── command analysis ────────────────────────────────────────────────────────────────────────
class _CommandParseError(Exception):
    pass


_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_SHELL_OR_INTERPRETER = _SHELLS | {
    "perl",
    "ruby",
    "node",
    "php",
    "lua",
    "awk",
    "python",
}
_INLINE_INTERPRETER_RE = re.compile(r"^(python[0-9.]*|perl|ruby|node|php|lua|awk)$")
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PRIVILEGE_COMMANDS = {"sudo", "doas", "su", "pkexec", "runuser"}
_DELETE_COMMANDS = {"rm", "shred", "unlink", "rmdir"}
_REVERSE_SHELL_COMMANDS = {"nc", "ncat", "netcat", "socat", "telnet"}
_DANGEROUS_MODES = {"777", "0777", "a+rwx", "o+w", "ugo+rwx", "a=rwx"}
_ANSI_C_RE = re.compile(r"\$'((?:\\.|[^'\\])*)'")

_SYSTEM_TOOLS = {
    "kill",
    "pkill",
    "killall",
    "systemctl",
    "service",
    "crontab",
    "at",
    "batch",
    "iptables",
    "nft",
    "ip6tables",
    "ufw",
    "mount",
    "umount",
    "reboot",
    "shutdown",
    "halt",
    "poweroff",
    "useradd",
    "userdel",
    "usermod",
    "passwd",
    "visudo",
    "chroot",
    "unshare",
    "nsenter",
    "docker",
    "podman",
}
_NETWORK_TOOLS = {
    "ssh",
    "scp",
    "sftp",
    "rsync",
    "ftp",
    "rclone",
    "nc",
    "ncat",
    "netcat",
    "socat",
    "telnet",
}
_INTERACTIVE_TOOLS = {
    "vim",
    "vi",
    "nvim",
    "nano",
    "emacs",
    "less",
    "more",
    "man",
    "ed",
    "ex",
}
_XARGS_DENIED_INNER = {
    "cat",
    "head",
    "tail",
    "less",
    "more",
    "cp",
    "mv",
    "tee",
    "sed",
    "awk",
    "grep",
    "strings",
    "od",
    "xxd",
    "base64",
    "tar",
    "zip",
    "scp",
    "rsync",
    "curl",
    "wget",
    "rm",
    "chmod",
    "chown",
}
_ENV_TAMPER_VARS = {
    "PATH",
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "IFS",
    "BASH_ENV",
    "ENV",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "NODE_OPTIONS",
    "PERL5OPT",
    "RUBYOPT",
    "GIT_SSH_COMMAND",
    "GIT_EXEC_PATH",
    "SHELL",
    "HOME",
}
_ENV_TAMPER_BUILTINS = {"export", "unset", "declare", "typeset", "readonly", "local"}
_DEVICE_ALLOWED = {
    "/dev/null",
    "/dev/stdout",
    "/dev/stderr",
    "/dev/stdin",
    "/dev/tty",
    "/dev/zero",
    "/dev/urandom",
    "/dev/random",
}
_RECURSIVE_SCAN_TOOLS = {"grep", "egrep", "fgrep", "rg", "ag", "ack", "find", "tree", "du", "ls"}
_RECURSIVE_DEFAULT_TOOLS = {"find", "rg", "ag", "ack", "tree", "du"}
_PYTHON_DENIED_MODULES = {
    "http.server",
    "simplehttpserver",
    "pty",
    "socketserver",
    "code",
    "pip",
}
_GLOB_LIMIT = 5000
_WALK_LIMIT = 20000
_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _is_shell_or_interpreter(base: str) -> bool:
    if base in _SHELL_OR_INTERPRETER:
        return True
    return bool(_INLINE_INTERPRETER_RE.match(base))


def _decode_ansi_c_body(body: str) -> str:
    out: list[str] = []
    i = 0
    escapes = {
        "n": "\n",
        "t": "\t",
        "r": "\r",
        "\\": "\\",
        "'": "'",
        '"': '"',
        "a": "\a",
        "b": "\b",
        "f": "\f",
        "v": "\v",
        "0": "\x00",
    }
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if nxt == "x" and i + 3 < len(body):
                try:
                    out.append(chr(int(body[i + 2 : i + 4], 16)))
                    i += 4
                    continue
                except ValueError:
                    pass
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _decode_ansi_c_quotes(text: str) -> str:
    return _ANSI_C_RE.sub(lambda m: _decode_ansi_c_body(m.group(1)), text)


def _has_dynamic_shell(raw: str) -> bool:
    """Command/process substitutions, backticks and here-strings are always dynamic."""
    quote: str | None = None
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
                i += 1
                continue
            if ch == "`" or (ch == "$" and i + 1 < n and raw[i + 1] == "("):
                return True
            if raw.startswith("<<<", i):
                return True
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "`":
            return True
        if ch == "$" and i + 1 < n and raw[i + 1] == "(":
            return True
        if ch in ("<", ">") and i + 1 < n and raw[i + 1] == "(":
            return True
        if raw.startswith("<<<", i):
            return True
        i += 1
    return False


def _split_pipelines(command: str) -> list[list[str]]:
    """Split into pipelines of simple-command segments; respects quotes and escapes."""
    pipelines: list[list[str]] = []
    pipeline: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(command)

    def flush_segment() -> None:
        seg = "".join(buf).strip()
        buf.clear()
        if seg:
            pipeline.append(seg)

    def flush_pipeline() -> None:
        flush_segment()
        if pipeline:
            pipelines.append(list(pipeline))
            pipeline.clear()

    while i < n:
        ch = command[i]
        if quote:
            buf.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < n:
                buf.append(command[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\\":
            buf.append(ch)
            if i + 1 < n:
                buf.append(command[i + 1])
                i += 2
                continue
            i += 1
            continue
        if ch in ("\n", ";"):
            flush_pipeline()
            i += 1
            continue
        if ch == "|":
            if i + 1 < n and command[i + 1] == "|":
                flush_pipeline()
                i += 2
                continue
            if i + 1 < n and command[i + 1] == "&":
                flush_segment()
                i += 2
                continue
            flush_segment()
            i += 1
            continue
        if ch == "&":
            if i + 1 < n and command[i + 1] == "&":
                flush_pipeline()
                i += 2
                continue
            if i + 1 < n and command[i + 1] == ">":
                buf.append(ch)
                i += 1
                continue
            if i > 0 and command[i - 1] == ">":
                buf.append(ch)
                i += 1
                continue
            flush_pipeline()
            i += 1
            continue
        if ch in "()":
            flush_pipeline()
            i += 1
            continue
        if ch in "{}":
            prev_ok = i == 0 or command[i - 1] in " \t\n;|&()"
            next_ok = i + 1 >= n or command[i + 1] in " \t\n;|&()"
            if prev_ok and next_ok:
                flush_pipeline()
                i += 1
                continue
        buf.append(ch)
        i += 1
    if quote:
        raise _CommandParseError("unbalanced quote")
    flush_pipeline()
    return pipelines


def _tokenize_segment(segment: str) -> list[str]:
    text = _decode_ansi_c_quotes(segment)
    try:
        return shlex.split(text, posix=True)
    except ValueError as exc:
        raise _CommandParseError(str(exc)) from exc


def _strip_assignments(tokens: list[str]) -> tuple[list[str], list[str]]:
    i = 0
    while i < len(tokens) and _ASSIGN_RE.match(tokens[i]):
        i += 1
    return tokens[:i], tokens[i:]


def _basename_lower(word: str) -> str:
    cleaned = word.replace("\\", "/")
    base = cleaned.rsplit("/", 1)[-1]
    return (base.strip("'\"") or word).lower()


def _is_dynamic_word(word: str) -> bool:
    return word.startswith("$") or "`" in word or "$(" in word or "${" in word


def _glob_literal_candidates(token: str) -> list[str]:
    positions = [token.find(c) for c in "*?[" if token.find(c) >= 0]
    if not positions:
        return [token]
    literal = token[: min(positions)]
    if literal.endswith("/"):
        stripped = literal.rstrip("/")
        return [stripped] if stripped else ["."]
    stripped = literal.rstrip("/")
    candidates = [stripped] if stripped else ["."]
    if "/" in stripped:
        parent = stripped.rsplit("/", 1)[0]
        if parent:
            candidates.append(parent)
    return candidates


def _target_cwd_abs(target: str | None) -> str:
    info = analyze_path(target or ".")
    return info.resolved_abs or _repo_root()


def _arg_path_candidates(token: str) -> list[str]:
    token = token.strip()
    if not token:
        return []
    if token.startswith("-") and "=" in token:
        token = token.split("=", 1)[1]
    elif token.startswith("-") and token != "-":
        return []
    stripped = re.sub(r"^(?:\d+)?(?:&)?>>?\|?", "", token)
    if stripped:
        token = stripped
    if not token or (token.startswith("-") and "=" not in token):
        return []
    if "=" in token and token.startswith("-"):
        token = token.split("=", 1)[1]
    return _glob_literal_candidates(token)


# ── round-2 helpers: protected trees, globs, role-scoped arguments ──────────────────────────
def _dir_base_matches(patterns: list[str] | tuple[str, ...], form: str) -> bool:
    """Whether FORM is the base directory of a ``<dir>/**`` pattern (or matches directly)."""
    if not form:
        return False
    lowered = form.lower().rstrip("/")
    for raw in patterns:
        pat = str(raw).lower()
        if glob_match(pat, lowered):
            return True
        if pat.endswith("/**"):
            base = pat[:-3].rstrip("/")
            if base and base != "**" and glob_match(base, lowered):
                return True
    return False


def _is_protected_info(info: PathInfo) -> bool:
    if info.bad or not info.match_forms:
        return False
    if _path_matches_patterns(PROTECTED_PATTERNS, info, case_insensitive=True):
        return True
    bases = [p for p in PROTECTED_PATTERNS if p.endswith("/**")]
    return any(_dir_base_matches(bases, form) for form in info.match_forms)


def _has_brace_expansion(raw: str) -> bool:
    """Unquoted ``{a,b}`` or ``{a..b}`` brace lists are dynamic command construction."""
    i = 0
    n = len(raw)
    quote: str | None = None
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "{" and not (i > 0 and raw[i - 1] == "$"):
            j = i + 1
            depth = 1
            inner: list[str] = []
            while j < n:
                c = raw[j]
                if c == "\\" and j + 1 < n:
                    inner.append(raw[j : j + 2])
                    j += 2
                    continue
                if c == "'":
                    k = raw.find("'", j + 1)
                    if k < 0:
                        break
                    inner.append(raw[j : k + 1])
                    j = k + 1
                    continue
                if c == '"':
                    k = j + 1
                    while k < n and raw[k] != '"':
                        k += 2 if raw[k] == "\\" else 1
                    if k >= n:
                        break
                    inner.append(raw[j : k + 1])
                    j = k + 1
                    continue
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        break
                inner.append(c)
                j += 1
            if depth == 0:
                body = "".join(inner)
                if "," in body or ".." in body:
                    return True
                i = j + 1
                continue
        i += 1
    return False


def _expand_glob(pattern: str, cwd_abs: str) -> list[str] | None:
    """Expand a shell glob (dotfiles included) under CWD_ABS; None if more than 5000 matches."""
    pat = pattern
    if pat.startswith("~"):
        pat = os.path.expanduser(pat)
    matches: list[str] = []
    try:
        if pat.startswith("/"):
            iterator = glob.iglob(pat, recursive=True, include_hidden=True)
            base_join = ""
        else:
            iterator = glob.iglob(pat, root_dir=cwd_abs, recursive=True, include_hidden=True)
            base_join = cwd_abs
        for match in itertools.islice(iterator, _GLOB_LIMIT + 1):
            if len(matches) >= _GLOB_LIMIT:
                return None
            absolute = match if not base_join else os.path.join(base_join, match)
            matches.append(absolute)
    except (OSError, ValueError):
        return []
    return matches


def _glob_denial(args: list[str], cwd_abs: str) -> tuple[str, str] | None:
    for arg in args:
        if not any(ch in arg for ch in "*?["):
            continue
        if "://" in arg and re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", arg):
            continue
        matches = _expand_glob(arg, cwd_abs)
        if matches is None:
            return (
                "policy.protected_path",
                f"Glob pattern '{arg}' is too broad to enumerate safely.",
            )
        for absolute in matches:
            info = analyze_path(absolute, base_abs=cwd_abs)
            if not info.bad and _is_protected_info(info):
                return (
                    "policy.protected_path",
                    f"Glob pattern '{arg}' expands to protected path '{absolute}'.",
                )
    return None


def _walk_has_protected(dir_abs: str) -> bool:
    info = analyze_path(dir_abs)
    if not info.bad and _is_protected_info(info):
        return True
    count = 0
    try:
        for current, dirs, files in os.walk(dir_abs, followlinks=False):
            for name in list(dirs) + list(files):
                count += 1
                full = os.path.join(current, name)
                info = analyze_path(full)
                if not info.bad and _is_protected_info(info):
                    return True
                if count >= _WALK_LIMIT:
                    return False
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(current, d))]
    except (OSError, ValueError):
        return False
    return False


def _is_recursive_invocation(base: str, args: list[str]) -> bool:
    if base in _RECURSIVE_DEFAULT_TOOLS:
        return True
    for idx, tok in enumerate(args):
        if tok in ("--recursive", "--dereference-recursive", "--directories=recurse"):
            return True
        if tok == "-d" and idx + 1 < len(args) and args[idx + 1] == "recurse":
            return True
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            if "r" in tok[1:] or "R" in tok[1:]:
                return True
    return False


def _recursive_operands(base: str, args: list[str]) -> list[str]:
    if base == "find":
        out: list[str] = []
        for tok in args:
            if tok.startswith("-") or tok in ("(", ")", "!", ","):
                break
            out.append(tok)
        return out
    out = []
    skip = False
    for tok in args:
        if skip:
            skip = False
            continue
        if tok.startswith("-"):
            continue
        out.append(tok)
    return out


def _recursive_denial(base: str, args: list[str], cwd_abs: str) -> tuple[str, str] | None:
    if base not in _RECURSIVE_SCAN_TOOLS:
        return None
    if not _is_recursive_invocation(base, args):
        return None
    operands = _recursive_operands(base, args)
    dirs: list[str] = []
    for operand in operands or ["."]:
        info = analyze_path(operand, base_abs=cwd_abs)
        if info.bad:
            continue
        if os.path.isdir(info.resolved_abs):
            dirs.append(info.resolved_abs)
    if not dirs:
        dirs = [cwd_abs]
    for directory in dirs:
        if _walk_has_protected(directory):
            return (
                "policy.protected_path",
                f"Recursive scan of '{directory}' reaches a protected path.",
            )
    return None


def _xargs_inner_command(args: list[str]) -> str:
    takes_value = {
        "-n",
        "-I",
        "-L",
        "-P",
        "-s",
        "-d",
        "-E",
        "-a",
        "-j",
        "--max-args",
        "--replace",
        "--max-lines",
        "--max-procs",
        "--delimiter",
        "--eof",
        "--arg-file",
        "--jobs",
        "--process-slot-var",
    }
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            i += 1
            continue
        if tok.startswith("-") and tok != "-":
            if tok in takes_value:
                i += 2
                continue
            if len(tok) > 2 and tok[:2] in (
                "-n",
                "-I",
                "-L",
                "-P",
                "-s",
                "-d",
                "-E",
                "-a",
                "-j",
            ):
                i += 1
                continue
            i += 1
            continue
        return tok
    return ""


_REDIR_RE = re.compile(r"^(\d*)(&>>|&>|>>|>\||>&|<&|<<|<>|>|<)(.*)$")


def _extract_redirection_targets(tokens: list[str]) -> list[str]:
    targets: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        m = _REDIR_RE.match(tok)
        if m is not None:
            op = m.group(2)
            rest = m.group(3)
            if op == "<<":
                i += 1
                if rest == "" and i < len(tokens):
                    i += 1
                continue
            if op in (">&", "<&"):
                if not rest:
                    i += 1
                    continue
                if rest.isdigit() or rest.startswith("&") or rest == "-":
                    i += 1
                    continue
                targets.append(rest)
                i += 1
                continue
            if rest:
                targets.append(rest)
            elif i + 1 < len(tokens):
                targets.append(tokens[i + 1])
                i += 1
            i += 1
            continue
        i += 1
    return targets


def _device_denial(tokens: list[str]) -> tuple[str, str] | None:
    for token in tokens:
        if "/dev" not in token and not token.startswith("/"):
            continue
        paths: list[str] = []
        if token.startswith("/dev/"):
            paths.append(token)
        for m in re.finditer(r"(?:^|[>\d&|=])(/dev/[^\s]+)", token):
            paths.append(m.group(1))
        m = _REDIR_RE.match(token)
        rest = m.group(3) if m is not None else token
        if "/dev" in rest:
            paths.append(rest)
        if rest.startswith("/") and ".." in rest:
            paths.append(posixpath.normpath(rest))
        for raw in paths:
            norm = posixpath.normpath(raw)
            if norm == "/dev" or norm.startswith("/dev/"):
                if norm not in _DEVICE_ALLOWED:
                    return ("policy.device_path", f"Device path '{norm}' is denied.")
    return None


_AWK_DANGER_RES = (
    re.compile(r"\bsystem\s*\("),
    re.compile(r"\bgetline\b"),
    re.compile(r"\|\s*[\"']"),
    re.compile(r"[\"']\s*\|"),
)


def _awk_programs(args: list[str]) -> list[str]:
    programs: list[str] = []
    i = 0
    end_opts = False
    while i < len(args):
        tok = args[i]
        if not end_opts and tok == "--":
            end_opts = True
            i += 1
            continue
        if not end_opts and tok.startswith("--"):
            name = tok.split("=", 1)[0]
            if name == "--file":
                i += 1 if "=" in tok else 2
                continue
            if name in ("--assign", "--field-separator"):
                i += 1 if "=" in tok else 2
                continue
            if name == "--source":
                if "=" in tok:
                    programs.append(tok.split("=", 1)[1])
                    i += 1
                else:
                    programs.append(args[i + 1] if i + 1 < len(args) else "")
                    i += 2
                continue
            i += 1
            continue
        if not end_opts and tok.startswith("-") and len(tok) > 1:
            if tok.startswith("-f"):
                i += 2 if len(tok) == 2 else 1
                continue
            if tok in ("-v", "-F"):
                i += 2
                continue
            if tok.startswith("-v") or tok.startswith("-F"):
                i += 1
                continue
            if tok == "-e":
                programs.append(args[i + 1] if i + 1 < len(args) else "")
                i += 2
                continue
            if tok.startswith("-e"):
                programs.append(tok[2:])
                i += 1
                continue
            i += 1
            continue
        programs.append(tok)
        break
    return programs


def _sed_scripts(args: list[str]) -> list[str]:
    scripts: list[str] = []
    explicit = False
    i = 0
    end_opts = False
    while i < len(args):
        tok = args[i]
        if not end_opts and tok == "--":
            end_opts = True
            i += 1
            continue
        if not end_opts and tok.startswith("--"):
            if tok.startswith("--expression="):
                scripts.append(tok.split("=", 1)[1])
                explicit = True
                i += 1
                continue
            if tok == "--expression":
                scripts.append(args[i + 1] if i + 1 < len(args) else "")
                explicit = True
                i += 2
                continue
            if tok in ("--file", "--line-length"):
                i += 2
                continue
            if tok.startswith("--file=") or tok.startswith("--line-length="):
                i += 1
                continue
            i += 1
            continue
        if not end_opts and tok.startswith("-") and len(tok) > 1:
            if tok.startswith("-e"):
                explicit = True
                if len(tok) > 2:
                    scripts.append(tok[2:])
                    i += 1
                else:
                    scripts.append(args[i + 1] if i + 1 < len(args) else "")
                    i += 2
                continue
            if tok.startswith("-f"):
                explicit = True
                i += 2 if len(tok) == 2 else 1
                continue
            if tok.startswith("-l"):
                i += 2 if len(tok) == 2 else 1
                continue
            i += 1
            continue
        if not explicit:
            scripts.append(tok)
        break
    return scripts


def _sed_sub_flags(seg: str) -> str | None:
    if len(seg) < 2 or seg[0] != "s":
        return None
    delim = seg[1]
    i = 2
    fields: list[str] = []
    buf: list[str] = []
    while i < len(seg):
        c = seg[i]
        if c == "\\" and i + 1 < len(seg):
            buf.append(seg[i : i + 2])
            i += 2
            continue
        if c == delim:
            fields.append("".join(buf))
            buf = []
            if len(fields) == 2:
                return seg[i + 1 :]
            i += 1
            continue
        buf.append(c)
        i += 1
    return None


def _sed_script_is_dangerous(script: str) -> bool:
    if not script:
        return False
    for part in re.split(r"[;\n]", script):
        seg = part.strip()
        if not seg:
            continue
        while True:
            m = re.match(r"^(?:\d+|\$|/(?:\\.|[^/])*/|\?(?:\\.|[^?])*\?|,|!|\s+)", seg)
            if m and m.end() > 0:
                seg = seg[m.end() :]
            else:
                break
        if not seg:
            continue
        ch = seg[0]
        if ch in ("e", "E", "w", "W"):
            return True
        if ch == "s":
            flags = _sed_sub_flags(seg)
            if flags and ("e" in flags or "w" in flags):
                return True
    return False


def _awk_program_is_dangerous(program: str) -> bool:
    return any(p.search(program or "") for p in _AWK_DANGER_RES)


def _python_module_denial(base: str, args: list[str]) -> tuple[str, str] | None:
    if not re.match(r"^python[0-9.]*$", base):
        return None
    for idx, tok in enumerate(args):
        mod = ""
        if tok == "-m":
            mod = args[idx + 1] if idx + 1 < len(args) else ""
        elif tok.startswith("-m") and len(tok) > 2:
            mod = tok[2:]
        if not mod:
            continue
        if mod.strip().lower() in _PYTHON_DENIED_MODULES:
            return ("policy.inline_code", f"Python module '{mod}' is denied.")
    return None


def _node_inspect_denial(base: str, args: list[str]) -> tuple[str, str] | None:
    if base not in ("node", "nodejs"):
        return None
    for tok in args:
        if tok == "--inspect" or tok.startswith("--inspect=") or tok.startswith("--inspect-brk"):
            return ("policy.inline_code", "Node inspector mode is denied.")
    return None


def _role_scope_enabled(policy: dict[str, Any]) -> bool:
    allowed = policy.get("allowed_paths")
    if not isinstance(allowed, list) or not allowed:
        return False
    if "**" in [str(p) for p in allowed]:
        return False
    return True


def _role_path_allowed(info: PathInfo, policy: dict[str, Any]) -> bool:
    if info.bad or info.outside:
        return False
    allowed = [str(p) for p in (policy.get("allowed_paths") or [])]
    denied = [str(p) for p in (policy.get("denied_paths") or [])]
    forms: list[str] = []
    if info.resolved_rel is not None:
        forms.append(info.resolved_rel)
    if info.lexical_rel is not None:
        forms.append(info.lexical_rel)
    forms = [f for f in dict.fromkeys(forms) if f]
    if not forms:
        return False
    lowered_denied = [p.lower() for p in denied]
    lowered_allowed = [p.lower() for p in allowed]
    for form in forms:
        lf = form.lower()
        if any(glob_match(p, lf) for p in lowered_denied):
            return False
        if _dir_base_matches(lowered_denied, lf):
            return False
    return any(_dir_base_matches(lowered_allowed, f) for f in forms)


def _cwd_scope_state(cwd_abs: str, policy: dict[str, Any]) -> str:
    root = _repo_root()
    if os.path.normpath(cwd_abs) == os.path.normpath(root):
        return "root"
    info = analyze_path(cwd_abs)
    if info.bad or info.outside:
        return "deny"
    return "ok" if _role_path_allowed(info, policy) else "deny"


def _token_is_path_like(token: str, cwd_abs: str) -> bool:
    if not token or token.startswith("-"):
        return False
    if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", token):
        return False
    if token in ("{}", "+", "(", ")", "!", ","):
        return False
    if "/" in token or token.startswith((".", "..", "~")):
        return True
    try:
        return os.path.exists(os.path.join(cwd_abs, token))
    except OSError:
        return False


def _role_arg_denial(
    base: str,
    args: list[str],
    tokens: list[str],
    cwd_abs: str,
    policy: dict[str, Any],
    role: str,
) -> tuple[str, str] | None:
    if not _role_scope_enabled(policy):
        return None
    state = _cwd_scope_state(cwd_abs, policy)
    if state == "deny":
        return (
            f"rbac.{role}.deny.shell_path",
            f"The working directory is outside the {role} role's allowed paths.",
        )
    if state == "root":
        # Compatibility: the round-1 contract allows shell_exec rooted at the repo root.
        return None
    rule_id = f"rbac.{role}.deny.shell_path"
    checked: list[str] = []
    if base == "cd":
        target = next(
            (a for a in args if not (a.startswith("-") and a != "-")),
            "~",
        )
        if target != "-":
            checked.append(target)
    for tok in args:
        if tok.startswith("-"):
            if "=" in tok:
                value = tok.split("=", 1)[1]
                if value and _token_is_path_like(value, cwd_abs):
                    checked.append(value)
            continue
        if _token_is_path_like(tok, cwd_abs):
            checked.append(tok)
    for target in _extract_redirection_targets(tokens):
        checked.append(target)
    for candidate in checked:
        if candidate in ("-", ""):
            continue
        info = analyze_path(candidate, base_abs=cwd_abs)
        if info.bad:
            return (rule_id, f"Command argument '{candidate}' contains an invalid path.")
        if not _role_path_allowed(info, policy):
            return (
                rule_id,
                f"Command argument '{candidate}' resolves outside the role's allowed paths.",
            )
    return None


def _cd_new_cwd(args: list[str], cwd_abs: str) -> str | None:
    target = next((a for a in args if not (a.startswith("-") and a != "-")), None)
    if target is None:
        target = "~"
    if target == "-":
        return None
    info = analyze_path(target, base_abs=cwd_abs)
    if info.bad:
        return None
    return info.resolved_abs or cwd_abs


def _redirection_disk_target(tokens: list[str]) -> bool:
    for i, token in enumerate(tokens):
        if ">" not in token:
            continue
        idx = token.find(">")
        rest = token[idx + 1 :]
        if rest.startswith(">"):
            rest = rest[1:]
        if rest.startswith("&"):
            rest = rest[1:]
        if rest.startswith("|"):
            rest = rest[1:]
        if rest == "":
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
        else:
            target = rest
        if target.startswith("/dev/sd") or target.startswith("/dev/nvme"):
            return True
    return False


def _is_short_flag_cluster(token: str, letters: str) -> bool:
    if not token.startswith("-") or token.startswith("--") or len(token) < 2:
        return False
    return any(ch in token[1:] for ch in letters)


def _check_simple_command(
    base: str,
    args: list[str],
    tokens: list[str],
    policy: dict[str, Any],
    *,
    allow_inline: bool,
    cwd_abs: str,
    whole_command: str,
    depth: int = 0,
    role: str = "",
) -> tuple[str, str] | None:
    if base in _PRIVILEGE_COMMANDS:
        return ("policy.denied_command", f"Privilege escalation command '{base}' is denied.")
    if base in ("eval", "exec"):
        return ("policy.denied_command", f"Shell builtin '{base}' is denied.")
    if base in _SYSTEM_TOOLS:
        return ("policy.system_tool", f"System administration tool '{base}' is denied.")
    if base in _NETWORK_TOOLS:
        return ("policy.network_tool", f"Remote or exfiltration tool '{base}' is denied.")
    if base in _INTERACTIVE_TOOLS:
        return (
            "policy.interactive_tool",
            f"Interactive editor or pager '{base}' cannot run in a non-interactive agent.",
        )
    if base in _REVERSE_SHELL_COMMANDS:
        return ("policy.network_tool", f"Network shell tool '{base}' is denied.")
    if base in ("env", "printenv", "set"):
        return ("policy.denied_command", f"Environment dump command '{base}' is denied.")
    if base == "export" and any(t in ("-p", "--print") for t in args):
        return ("policy.denied_command", "Exporting the environment is denied.")
    if base in _ENV_TAMPER_BUILTINS:
        for tok in args:
            if tok.startswith("-"):
                continue
            name = tok.split("=", 1)[0]
            if name in _ENV_TAMPER_VARS:
                return (
                    "policy.env_tamper",
                    f"Modifying the environment variable '{name}' is denied.",
                )
    device_denial = _device_denial(tokens)
    if device_denial is not None:
        return device_denial
    if base in ("xargs", "parallel"):
        inner = _xargs_inner_command(args)
        inner_base = _basename_lower(inner) if inner else ""
        if inner_base in _XARGS_DENIED_INNER:
            return (
                "policy.dynamic_args",
                f"'{base}' invoking '{inner_base}' on generated arguments is denied.",
            )
    lowered_cmd = whole_command.lower()
    if "/proc/self" in lowered_cmd or ("/proc/" in lowered_cmd and "/environ" in lowered_cmd):
        return ("policy.denied_command", "Reading /proc environments is denied.")
    for token in tokens:
        lowered = token.lower()
        if "/proc/self" in lowered or ("/proc/" in lowered and "/environ" in lowered):
            return ("policy.denied_command", "Reading /proc environments is denied.")

    if base in _SHELLS:
        inner_index = None
        for idx, tok in enumerate(args):
            if tok == "-c" or (
                tok.startswith("-")
                and not tok.startswith("--")
                and len(tok) > 1
                and "c" in tok[1:]
            ):
                inner_index = idx + 1
                break
        if inner_index is not None:
            if inner_index >= len(args):
                return ("policy.unparseable_command", "Shell -c is missing its command string.")
            if depth > 8:
                return ("policy.denied_command", "Command nesting is too deep.")
            inner_denial = _analyze_command(
                args[inner_index],
                policy,
                depth=depth + 1,
                cwd_abs=cwd_abs,
                role=role,
            )
            if inner_denial is not None:
                return inner_denial

    if base in ("awk", "gawk", "mawk", "nawk"):
        for program in _awk_programs(args):
            if _awk_program_is_dangerous(program):
                return (
                    "policy.inline_code",
                    f"Unsafe inline {base} program is denied.",
                )
    if base == "sed":
        for script in _sed_scripts(args):
            if _sed_script_is_dangerous(script):
                return ("policy.inline_code", "Unsafe inline sed program is denied.")
    py_denial = _python_module_denial(base, args)
    if py_denial is not None:
        return py_denial
    node_denial = _node_inspect_denial(base, args)
    if node_denial is not None:
        return node_denial

    if _INLINE_INTERPRETER_RE.match(base) and not allow_inline:
        inline_flags = set("ceErpnx")
        for tok in args:
            if tok.startswith("--"):
                if tok.split("=", 1)[0] in ("--eval", "--print", "--execute"):
                    return ("policy.inline_code", f"Inline code in '{base}' is denied.")
                continue
            if tok.startswith("-") and len(tok) > 1:
                if any(ch in inline_flags for ch in tok[1:]):
                    return (
                        "policy.inline_code",
                        f"Inline code flag '{tok}' on '{base}' is denied.",
                    )
        if base in ("awk", "gawk", "mawk", "nawk"):
            uses_file = any(
                tok == "-f"
                or tok.startswith("-f")
                or tok == "--file"
                or tok.startswith("--file=")
                for tok in args
            )
            if not uses_file and any(not tok.startswith("-") for tok in args):
                return ("policy.inline_code", "Inline awk programs are denied.")

    if base.startswith("mkfs"):
        return ("policy.denied_command", f"Filesystem creation command '{base}' is denied.")
    if base == "dd":
        for arg in args:
            if arg.lower().startswith("of=/dev/"):
                return ("policy.denied_command", "dd writing to a device is denied.")
    if base in ("fdisk", "parted", "wipefs"):
        return ("policy.denied_command", f"Disk partitioning command '{base}' is denied.")

    if base == "find":
        for idx, tok in enumerate(args):
            if tok == "-delete":
                return ("policy.denied_command", "find -delete is denied.")
            if tok in ("-exec", "-execdir"):
                nxt = args[idx + 1] if idx + 1 < len(args) else ""
                if _basename_lower(nxt) in _DELETE_COMMANDS:
                    return ("policy.denied_command", "find -exec delete is denied.")

    if base in _DELETE_COMMANDS:
        recursive = False
        force = False
        positionals: list[str] = []
        end_opts = False
        for tok in args:
            if end_opts:
                positionals.append(tok)
                continue
            if tok == "--":
                end_opts = True
                continue
            if tok.startswith("--"):
                name = tok.split("=", 1)[0]
                if name == "--recursive":
                    recursive = True
                elif name == "--force":
                    force = True
                continue
            if tok.startswith("-") and len(tok) > 1:
                flags = tok[1:]
                if "r" in flags or "R" in flags:
                    recursive = True
                if "f" in flags:
                    force = True
                continue
            positionals.append(tok)
        if recursive and force:
            return ("policy.denied_command", f"'{base}' recursive force is denied.")
        if base == "rm":
            for pos in positionals:
                if pos in ("/", "~", "*", "/*", "~/*"):
                    return ("policy.denied_command", "rm targeting the root is denied.")
                if pos.startswith("/") and posixpath.normpath(pos) == "/":
                    return ("policy.denied_command", "rm targeting the root is denied.")
                try:
                    resolved = posixpath.normpath(posixpath.join(cwd_abs, pos))
                except (OSError, ValueError):
                    resolved = ""
                if resolved.rstrip("/") == "":
                    return ("policy.denied_command", "rm targeting the root is denied.")

    if base == "git":
        idx = 0
        while idx < len(args):
            tok = args[idx]
            if tok.startswith("-"):
                if tok in (
                    "-c",
                    "-C",
                    "--git-dir",
                    "--work-tree",
                    "--namespace",
                    "--config-env",
                    "--exec-path",
                    "--super-prefix",
                ):
                    idx += 2
                    continue
                if (
                    tok.startswith(
                        (
                            "--git-dir=",
                            "--work-tree=",
                            "--namespace=",
                            "--config-env=",
                        )
                    )
                    or (tok.startswith("-c") and len(tok) > 2)
                    or (tok.startswith("-C") and len(tok) > 2)
                ):
                    idx += 1
                    continue
                if tok == "--":
                    idx += 1
                    break
                idx += 1
                continue
            break
        sub = args[idx] if idx < len(args) else ""
        rest = args[idx + 1 :]
        if sub == "push":
            for tok in rest:
                if tok == "--":
                    continue
                if tok.startswith("--"):
                    name = tok.split("=", 1)[0]
                    if name in (
                        "--force",
                        "--force-with-lease",
                        "--force-if-includes",
                        "--mirror",
                        "--delete",
                    ):
                        return (
                            "policy.denied_command",
                            "Force, mirror or delete push is denied.",
                        )
                elif tok.startswith("-") and len(tok) > 1:
                    if "f" in tok[1:] or "d" in tok[1:]:
                        return (
                            "policy.denied_command",
                            "Force, mirror or delete push is denied.",
                        )
                elif tok.startswith("+") or tok.startswith(":"):
                    return ("policy.denied_command", "Force or delete refspec push is denied.")

    if base in ("chmod", "chown"):
        recursive = any(
            tok == "--recursive" or _is_short_flag_cluster(tok, "R") for tok in args
        )
        positional = [tok for tok in args if not tok.startswith("-")]
        if base == "chmod":
            for tok in positional:
                if tok.lower() in _DANGEROUS_MODES or tok in _DANGEROUS_MODES:
                    return ("policy.denied_command", "World-writable chmod mode is denied.")
        if recursive:
            for tok in positional:
                if tok in ("/", "/*") or (
                    tok.startswith("/") and posixpath.normpath(tok) == "/"
                ):
                    return (
                        "policy.denied_command",
                        f"Recursive {base} on the root is denied.",
                    )

    if _redirection_disk_target(tokens):
        return ("policy.denied_command", "Redirecting output to a disk device is denied.")

    if base in ("curl", "wget"):
        i = 0
        while i < len(args):
            tok = args[i]
            if tok in ("-T", "--upload-file") or tok.startswith("--upload-file="):
                return ("policy.denied_command", f"{base} upload is denied.")
            if _is_short_flag_cluster(tok, "T"):
                return ("policy.denied_command", f"{base} upload is denied.")
            if tok in ("-d", "--data", "--data-binary", "--data-raw"):
                value = args[i + 1] if i + 1 < len(args) else ""
                if value.strip().startswith("@"):
                    return ("policy.denied_command", f"{base} data from a file is denied.")
            if tok.startswith(("--data-binary=@", "--data=@", "--data-raw=@", "-d@")):
                return ("policy.denied_command", f"{base} data from a file is denied.")
            if (
                _is_short_flag_cluster(tok, "d")
                and i + 1 < len(args)
                and args[i + 1].strip().startswith("@")
            ):
                return ("policy.denied_command", f"{base} data from a file is denied.")
            if tok in ("-F", "--form"):
                value = args[i + 1] if i + 1 < len(args) else ""
                if "@" in value:
                    return ("policy.denied_command", f"{base} form file upload is denied.")
            if tok.startswith("--form=") and "@" in tok:
                return ("policy.denied_command", f"{base} form file upload is denied.")
            if (
                _is_short_flag_cluster(tok, "F")
                and ("@" in tok or (i + 1 < len(args) and "@" in args[i + 1]))
            ):
                return ("policy.denied_command", f"{base} form file upload is denied.")
            i += 1

    role_denial = _role_arg_denial(base, args, tokens, cwd_abs, policy, role)
    if role_denial is not None:
        return role_denial
    glob_denial = _glob_denial(args, cwd_abs)
    if glob_denial is not None:
        return glob_denial
    recursive_denial = _recursive_denial(base, args, cwd_abs)
    if recursive_denial is not None:
        return recursive_denial
    for token in args:
        for candidate in _arg_path_candidates(token):
            if not candidate:
                continue
            info = analyze_path(candidate, base_abs=cwd_abs)
            if info.bad:
                return ("policy.bad_path", "A command argument contains an invalid path.")
            if _is_protected_info(info):
                return (
                    "policy.protected_path",
                    f"Command argument '{candidate}' refers to a protected path.",
                )
    return None


def _analyze_command(
    command: str,
    policy: dict[str, Any],
    *,
    cwd_target: str | None = ".",
    depth: int = 0,
    cwd_abs: str | None = None,
    role: str = "",
) -> tuple[str, str] | None:
    raw = command if isinstance(command, str) else ""
    if "\x00" in raw:
        return ("policy.unparseable_command", "The command contains a NUL byte.")
    allow_inline = bool(policy.get("allow_inline_code", False))
    if cwd_abs is None:
        cwd_abs = _target_cwd_abs(cwd_target)
    lowered_raw = raw.lower()
    if "/dev/tcp/" in lowered_raw or "/dev/udp/" in lowered_raw:
        return (
            "policy.denied_command",
            "Network redirection through /dev/tcp or /dev/udp is denied.",
        )
    if _has_dynamic_shell(raw):
        return (
            "policy.dynamic_command",
            "Command substitution, process substitution or here-strings are denied.",
        )
    if _has_brace_expansion(raw):
        return (
            "policy.dynamic_command",
            "Brace expansion in the command is denied.",
        )
    try:
        pipelines = _split_pipelines(raw)
        tokenized_pipelines = [[_tokenize_segment(seg) for seg in pipe] for pipe in pipelines]
    except _CommandParseError as exc:
        return ("policy.unparseable_command", f"The command could not be parsed: {exc}")
    basenames: list[str] = []
    for tokenized in tokenized_pipelines:
        pipe_commands: list[tuple[str, list[str], list[str]]] = []
        for tokens in tokenized:
            assignments, rest = _strip_assignments(tokens)
            for assignment in assignments:
                name = assignment.split("=", 1)[0]
                if name in _ENV_TAMPER_VARS:
                    return (
                        "policy.env_tamper",
                        f"Modifying the environment variable '{name}' is denied.",
                    )
            if not rest:
                continue
            cmd_raw = rest[0]
            args = rest[1:]
            if _is_dynamic_word(cmd_raw):
                return (
                    "policy.dynamic_command",
                    "The command word is a dynamic variable or substitution.",
                )
            base = _basename_lower(cmd_raw)
            basenames.append(base)
            pipe_commands.append((base, args, rest))
        for idx, (base, args, _rest) in enumerate(pipe_commands):
            is_decoder = base in ("base64", "xxd") or (
                base == "openssl" and any(a == "enc" for a in args)
            )
            is_fetcher = base in ("curl", "wget")
            if not is_decoder and not is_fetcher:
                continue
            for later_base, _later_args, _later_rest in pipe_commands[idx + 1 :]:
                if _is_shell_or_interpreter(later_base):
                    return (
                        "policy.denied_command",
                        f"Output of '{base}' piped into '{later_base}' is denied.",
                    )
        for idx, (base, args, _rest) in enumerate(pipe_commands):
            if base in ("xargs", "parallel"):
                inner = _xargs_inner_command(args)
                inner_base = _basename_lower(inner) if inner else ""
                if inner_base in _XARGS_DENIED_INNER:
                    return (
                        "policy.dynamic_args",
                        f"'{base}' invoking '{inner_base}' on generated arguments is denied.",
                    )
        for idx, (base, _args, _rest) in enumerate(pipe_commands):
            if idx == 0:
                continue
            if base in _SHELLS or base.startswith("python") or base in (
                "perl",
                "ruby",
                "node",
                "php",
            ):
                return (
                    "policy.pipe_to_interpreter",
                    f"'{base}' reading from a pipe is denied.",
                )
        for base, args, rest in pipe_commands:
            denial = _check_simple_command(
                base,
                args,
                rest,
                policy,
                allow_inline=allow_inline,
                cwd_abs=cwd_abs,
                whole_command=raw,
                depth=depth,
                role=role,
            )
            if denial is not None:
                return denial
        for base, args, _rest in pipe_commands:
            if base == "cd":
                new_cwd = _cd_new_cwd(args, cwd_abs)
                if new_cwd:
                    cwd_abs = new_cwd
    allowed = policy.get("allowed_commands")
    if isinstance(allowed, list) and allowed != ["*"] and "*" not in allowed:
        patterns = [str(p).lower() for p in allowed]
        for base in basenames:
            if not any(fnmatch.fnmatchcase(base, pat) for pat in patterns):
                return (
                    "policy.denied_command",
                    f"Command '{base}' is not in the role's allowed_commands.",
                )
    return None


def denied_command(command: str) -> bool:
    if any(p.search(command or "") for p in DENIED_COMMAND_PATTERNS):
        return True
    policy = {"allowed_commands": ["*"], "allow_inline_code": False}
    return _analyze_command(command or "", policy) is not None


def _command_denial(
    command: str, policy: dict[str, Any] | None, target: str, *, role: str = ""
) -> tuple[str, str] | None:
    """The command analyzer first, then the legacy regexes as a second layer."""
    pol = dict(policy or {})
    pol.setdefault("allow_inline_code", False)
    denial = _analyze_command(command or "", pol, cwd_target=target, role=role)
    if denial is not None:
        return denial
    if any(p.search(command or "") for p in DENIED_COMMAND_PATTERNS):
        return ("policy.denied_command", "The command matches a denied command rule.")
    return None


def role_allows(policy: dict[str, Any], action: str, target: str) -> bool:
    """Whether POLICY (a role) itself allows ACTION on TARGET."""
    if action not in (policy.get("actions") or []):
        return False
    info = analyze_path(target)
    if info.bad or info.outside:
        return False
    if _is_protected_info(info):
        return False
    allowed = policy.get("allowed_paths") or []
    denied = policy.get("denied_paths") or []
    resolved_form = (
        info.resolved_rel if info.resolved_rel is not None else info.resolved_abs.lstrip("/")
    )
    lexical_form = (
        info.lexical_rel if info.lexical_rel is not None else info.lexical_abs.lstrip("/")
    )

    def denied_target() -> bool:
        for form in (resolved_form, lexical_form):
            if form and _in_patterns_ci(denied, form):
                return True
            if form and _dir_base_matches(denied, form):
                return True
        return _path_matches_patterns(denied, info, case_insensitive=True)

    def allowed_target() -> bool:
        return (
            bool(target)
            and bool(resolved_form)
            and (_in_patterns_ci(allowed, resolved_form) or _dir_base_matches(allowed, resolved_form))
            and not denied_target()
        )

    if action == "file_read":
        if policy.get("read_only_elsewhere"):
            return not denied_target()
        return allowed_target()
    if action in ("file_write", "git_commit", "git_push"):
        return allowed_target()
    if action == "shell_exec":
        commands = policy.get("allowed_commands") or []
        return "*" in commands
    return False


# ── sqlite store ────────────────────────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS guardrail_agents (
    pubkey TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL,
    owner_pubkey TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    data_tier TEXT,
    allowed_paths TEXT
);
CREATE INDEX IF NOT EXISTS guardrail_agents_agent_id ON guardrail_agents (agent_id);
CREATE TABLE IF NOT EXISTS guardrail_policies (
    role TEXT PRIMARY KEY,
    policy TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guardrail_jit (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    pubkey TEXT,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    ttl_seconds INTEGER NOT NULL,
    expires_at TEXT,
    decided_at TEXT,
    approver TEXT,
    decision_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS guardrail_jit_agent ON guardrail_jit (agent_id, state);
CREATE TABLE IF NOT EXISTS guardrail_handoffs (
    id TEXT PRIMARY KEY,
    from_agent_id TEXT NOT NULL,
    to_agent_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    files TEXT NOT NULL DEFAULT '[]',
    next_steps TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guardrail_audit (
    id TEXT PRIMARY KEY,
    timestamp TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT '',
    pubkey TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    command TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    rule_id TEXT NOT NULL DEFAULT '',
    matched_role TEXT NOT NULL DEFAULT '',
    jit_grant_id TEXT,
    injection_detected INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'bridge'
);
CREATE INDEX IF NOT EXISTS guardrail_audit_agent ON guardrail_audit (agent_id);
"""


class Store:
    """The guardrail tables in one SQLite file; every read/write holds one lock."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        self._db.execute("PRAGMA busy_timeout=5000")
        with self._lock:
            self._db.executescript(SCHEMA)
            columns = {r[1] for r in self._db.execute("PRAGMA table_info(guardrail_agents)")}
            if "data_tier" not in columns:
                self._db.execute("ALTER TABLE guardrail_agents ADD COLUMN data_tier TEXT")
            if "allowed_paths" not in columns:
                self._db.execute("ALTER TABLE guardrail_agents ADD COLUMN allowed_paths TEXT")
            now = _iso()
            for role, policy in DEFAULT_POLICIES.items():
                self._db.execute(
                    "INSERT OR IGNORE INTO guardrail_policies (role, policy, updated_at)"
                    " VALUES (?, ?, ?)",
                    (role, json.dumps(policy, sort_keys=True), now),
                )
                row = self._db.execute(
                    "SELECT policy FROM guardrail_policies WHERE role = ?", (role,)
                ).fetchone()
                try:
                    stored = json.loads(row["policy"]) if row else {}
                except ValueError:
                    stored = {}
                if isinstance(stored, dict):
                    merged = dict(stored)
                    changed = False
                    for key in ("data_tier", "allowed_synthetic_datasets"):
                        if key not in merged and key in policy:
                            merged[key] = policy[key]
                            changed = True
                    if changed:
                        self._db.execute(
                            "UPDATE guardrail_policies SET policy = ?, updated_at = ?"
                            " WHERE role = ?",
                            (json.dumps(merged, sort_keys=True), now, role),
                        )
            self._db.commit()

    def policies(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for role in self.roles():
            policy = self.policy(role)
            if policy is not None:
                out[role] = policy
        return out

    # -- policies ----------------------------------------------------------------------------
    def policy(self, role: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT policy FROM guardrail_policies WHERE role = ?", (role,)
            ).fetchone()
        if row is None:
            return None
        try:
            loaded = json.loads(row["policy"])
        except ValueError:
            return None
        return loaded if isinstance(loaded, dict) else None

    def roles(self) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT role FROM guardrail_policies ORDER BY role").fetchall()
        return [r["role"] for r in rows]

    # -- agents ------------------------------------------------------------------------------
    @staticmethod
    def _agent_out(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "agent_id": row["agent_id"],
            "pubkey": row["pubkey"],
            "role": row["role"],
            "owner_pubkey": row["owner_pubkey"] or None,
            "active": bool(row["active"]),
            "created_at": row["created_at"],
            "revoked_at": row["revoked_at"] or None,
            "custom_data_tier": row["data_tier"] or None,
            "custom_allowed_paths": (
                json.loads(row["allowed_paths"]) if row["allowed_paths"] else None
            ),
        }

    def agent_by_pubkey(self, pubkey: str) -> dict[str, Any] | None:
        if not pubkey:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE pubkey = ?", (pubkey,)
            ).fetchone()
        return self._agent_out(row) if row else None

    def agent_by_id(self, agent_id: str) -> dict[str, Any] | None:
        if not agent_id:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE agent_id = ?"
                " ORDER BY active DESC, rowid DESC LIMIT 1",
                (agent_id,),
            ).fetchone()
        return self._agent_out(row) if row else None

    def agent_id_taken(self, agent_id: str, pubkey: str) -> bool:
        with self._lock:
            row = self._db.execute(
                "SELECT pubkey FROM guardrail_agents WHERE agent_id = ? AND pubkey != ? LIMIT 1",
                (agent_id, pubkey),
            ).fetchone()
        return row is not None

    def list_agents(self, active: bool | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if active is None:
                rows = self._db.execute(
                    "SELECT * FROM guardrail_agents ORDER BY created_at, rowid"
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM guardrail_agents WHERE active = ? ORDER BY created_at, rowid",
                    (1 if active else 0,),
                ).fetchall()
        return [self._agent_out(r) for r in rows]

    def upsert_agent(
        self,
        pubkey: str,
        agent_id: str,
        role: str,
        owner_pubkey: str | None,
        active: bool,
        now: str | None = None,
        data_tier: str | None = None,
        allowed_paths: list[str] | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        stamp = now or _iso()
        with self._lock:
            existing = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE pubkey = ?", (pubkey,)
            ).fetchone()
            created_at = existing["created_at"] if existing else stamp
            revoked_at: str | None
            if active:
                revoked_at = None
            elif existing is not None and not existing["active"] and existing["revoked_at"]:
                revoked_at = existing["revoked_at"]
            else:
                revoked_at = stamp
            allowed_json = json.dumps(allowed_paths) if allowed_paths is not None else None
            self._db.execute(
                "INSERT INTO guardrail_agents"
                " (pubkey, agent_id, role, owner_pubkey, active, created_at, revoked_at,"
                "  data_tier, allowed_paths)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(pubkey) DO UPDATE SET"
                " agent_id = excluded.agent_id, role = excluded.role,"
                " owner_pubkey = excluded.owner_pubkey, active = excluded.active,"
                " revoked_at = excluded.revoked_at, data_tier = excluded.data_tier,"
                " allowed_paths = excluded.allowed_paths",
                (pubkey, agent_id, role, owner_pubkey or None, 1 if active else 0, created_at,
                 revoked_at, data_tier, allowed_json),
            )
            self._db.commit()
            cancelled = (
                self._cancel_jit_locked(pubkey, agent_id, stamp) if not active else []
            )
            row = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE pubkey = ?", (pubkey,)
            ).fetchone()
        return self._agent_out(row), cancelled

    def revoke_agent(self, pubkey: str, now: str | None = None) -> dict[str, Any] | None:
        stamp = now or _iso()
        with self._lock:
            existing = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE pubkey = ?", (pubkey,)
            ).fetchone()
            if existing is None:
                return None
            revoked_at = existing["revoked_at"] or stamp
            self._db.execute(
                "UPDATE guardrail_agents SET active = 0, revoked_at = ? WHERE pubkey = ?",
                (revoked_at, pubkey),
            )
            cancelled = self._cancel_jit_locked(pubkey, existing["agent_id"], stamp)
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM guardrail_agents WHERE pubkey = ?", (pubkey,)
            ).fetchone()
        out = self._agent_out(row)
        out["cancelled_jit_ids"] = cancelled
        return out

    def _cancel_jit_locked(self, pubkey: str, agent_id: str, now: str) -> list[str]:
        rows = self._db.execute(
            "SELECT id FROM guardrail_jit WHERE (pubkey = ? OR agent_id = ?)"
            " AND state IN ('pending', 'approved')",
            (pubkey, agent_id),
        ).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            self._db.execute(
                f"UPDATE guardrail_jit SET state = 'expired',"
                f" decided_at = COALESCE(decided_at, ?),"
                f" decision_reason = CASE WHEN decision_reason = '' THEN 'revoked'"
                f" ELSE decision_reason END WHERE id IN ({placeholders})",
                (now, *ids),
            )
        return ids

    # -- JIT ---------------------------------------------------------------------------------
    @staticmethod
    def _jit_out(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "agent_id": row["agent_id"],
            "pubkey": row["pubkey"] or None,
            "role": row["role"],
            "action": row["action"],
            "target": row["target"],
            "reason": row["reason"],
            "state": row["state"],
            "requested_at": row["requested_at"],
            "ttl_seconds": int(row["ttl_seconds"]),
            "expires_at": row["expires_at"] or None,
            "decided_at": row["decided_at"] or None,
            "approver": row["approver"] or None,
            "decision_reason": row["decision_reason"] or "",
        }

    def _expire_locked(self, now: str) -> None:
        self._db.execute(
            "UPDATE guardrail_jit SET state = 'expired'"
            " WHERE state = 'approved' AND expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        )
        self._db.commit()

    def expire_jit(self) -> None:
        with self._lock:
            self._expire_locked(_iso())

    def create_jit(
        self,
        agent_id: str,
        pubkey: str | None,
        role: str,
        action: str,
        target: str,
        reason: str,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        jid = _new_id("jit_")
        stamp = _iso()
        with self._lock:
            self._db.execute(
                "INSERT INTO guardrail_jit"
                " (id, agent_id, pubkey, role, action, target, reason, state, requested_at,"
                "  ttl_seconds, expires_at, decided_at, approver, decision_reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, NULL, NULL, NULL, '')",
                (jid, agent_id, pubkey or None, role, action, target, reason, stamp, ttl_seconds),
            )
            self._db.commit()
            row = self._db.execute("SELECT * FROM guardrail_jit WHERE id = ?", (jid,)).fetchone()
        return self._jit_out(row)

    def get_jit(self, jid: str) -> dict[str, Any] | None:
        with self._lock:
            self._expire_locked(_iso())
            row = self._db.execute("SELECT * FROM guardrail_jit WHERE id = ?", (jid,)).fetchone()
        return self._jit_out(row) if row else None

    def list_jit(
        self,
        state: str | None = None,
        agent_id: str | None = None,
        limit: int = 100,
        visible_agent_ids: set[str] | None = None,
        visible_pubkeys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if state:
            clauses.append("state = ?")
            params.append(state)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        empty = False
        if visible_agent_ids is not None or visible_pubkeys is not None:
            parts: list[str] = []
            vis_params: list[Any] = []
            ids = sorted(visible_agent_ids or ())
            pubs = sorted(visible_pubkeys or ())
            if ids:
                parts.append("agent_id IN (" + ",".join("?" for _ in ids) + ")")
                vis_params.extend(ids)
            if pubs:
                parts.append("pubkey IN (" + ",".join("?" for _ in pubs) + ")")
                vis_params.extend(pubs)
            if parts:
                clauses.append("(" + " OR ".join(parts) + ")")
                params.extend(vis_params)
            else:
                empty = True
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            self._expire_locked(_iso())
            if empty:
                return []
            rows = self._db.execute(
                f"SELECT * FROM guardrail_jit{where} ORDER BY rowid DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [self._jit_out(r) for r in rows]

    def active_jit_for(
        self, agent_id: str, action: str, target: str, pubkey: str | None
    ) -> dict[str, Any] | None:
        with self._lock:
            self._expire_locked(_iso())
            rows = self._db.execute(
                "SELECT * FROM guardrail_jit WHERE agent_id = ? AND action = ?"
                " AND state = 'approved' ORDER BY rowid DESC",
                (agent_id, action),
            ).fetchall()
        for row in rows:
            grant = self._jit_out(row)
            if pubkey and grant["pubkey"] and grant["pubkey"] != pubkey:
                continue
            if glob_match(normalize_path(grant["target"]), target):
                return grant
        return None

    def decide_jit(
        self,
        jid: str,
        decision: str,
        ttl_seconds: int | None,
        approver: str,
        reason: str,
    ) -> dict[str, Any]:
        stamp = _iso()
        now_dt = _parse_iso(stamp) or _now()
        with self._lock:
            self._expire_locked(stamp)
            row = self._db.execute("SELECT * FROM guardrail_jit WHERE id = ?", (jid,)).fetchone()
            if row is None:
                raise ApiError(404, "not_found", "No such JIT request.")
            if row["state"] != "pending":
                raise ApiError(
                    409, "state_conflict", f"JIT request is already {row['state']}."
                )
            if decision == "approve":
                ttl = ttl_seconds if ttl_seconds is not None else int(row["ttl_seconds"])
                expires_at = _iso(now_dt + dt.timedelta(seconds=ttl))
                self._db.execute(
                    "UPDATE guardrail_jit SET state = 'approved', ttl_seconds = ?,"
                    " expires_at = ?, decided_at = ?, approver = ?, decision_reason = ?"
                    " WHERE id = ?",
                    (ttl, expires_at, stamp, approver, reason, jid),
                )
            else:
                self._db.execute(
                    "UPDATE guardrail_jit SET state = 'denied', decided_at = ?, approver = ?,"
                    " decision_reason = ? WHERE id = ?",
                    (stamp, approver, reason, jid),
                )
            self._db.commit()
            updated = self._db.execute(
                "SELECT * FROM guardrail_jit WHERE id = ?", (jid,)
            ).fetchone()
        return self._jit_out(updated)

    # -- handoffs ----------------------------------------------------------------------------
    @staticmethod
    def _handoff_out(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "from_agent_id": row["from_agent_id"],
            "to_agent_id": row["to_agent_id"],
            "summary": row["summary"],
            "files": json.loads(row["files"] or "[]"),
            "next_steps": json.loads(row["next_steps"] or "[]"),
            "created_at": row["created_at"],
        }

    def create_handoff(
        self,
        from_agent_id: str,
        to_agent_id: str,
        summary: str,
        files: list[str],
        next_steps: list[str],
    ) -> dict[str, Any]:
        hid = _new_id("ho_")
        stamp = _iso()
        with self._lock:
            self._db.execute(
                "INSERT INTO guardrail_handoffs"
                " (id, from_agent_id, to_agent_id, summary, files, next_steps, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    hid,
                    from_agent_id,
                    to_agent_id,
                    summary,
                    json.dumps(files),
                    json.dumps(next_steps),
                    stamp,
                ),
            )
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM guardrail_handoffs WHERE id = ?", (hid,)
            ).fetchone()
        return self._handoff_out(row)

    def list_handoffs(
        self,
        agent_id: str | None = None,
        limit: int = 100,
        visible_agent_ids: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if agent_id:
            clauses.append("(from_agent_id = ? OR to_agent_id = ?)")
            params.extend([agent_id, agent_id])
        empty = False
        if visible_agent_ids is not None:
            ids = sorted(visible_agent_ids)
            if ids:
                placeholders = ",".join("?" for _ in ids)
                clauses.append(
                    f"(from_agent_id IN ({placeholders}) OR to_agent_id IN ({placeholders}))"
                )
                params.extend(ids)
                params.extend(ids)
            else:
                empty = True
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        if empty:
            return []
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM guardrail_handoffs{where} ORDER BY rowid DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [self._handoff_out(r) for r in rows]

    # -- audit -------------------------------------------------------------------------------
    @staticmethod
    def _audit_out(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "timestamp": row["timestamp"],
            "agent_id": row["agent_id"],
            "pubkey": row["pubkey"],
            "role": row["role"],
            "action": row["action"],
            "target": row["target"],
            "command": row["command"],
            "branch": row["branch"],
            "decision": row["decision"],
            "reason": row["reason"],
            "rule_id": row["rule_id"],
            "matched_role": row["matched_role"],
            "jit_grant_id": row["jit_grant_id"] or None,
            "injection_detected": bool(row["injection_detected"]),
            "source": row["source"],
        }

    def append_audit(self, entry: dict[str, Any]) -> str:
        aid = _new_id("aud_")
        with self._lock:
            self._db.execute(
                "INSERT INTO guardrail_audit"
                " (id, timestamp, agent_id, pubkey, role, action, target, command, branch,"
                "  decision, reason, rule_id, matched_role, jit_grant_id, injection_detected,"
                "  source)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    aid,
                    entry.get("timestamp") or _iso(),
                    entry.get("agent_id") or "",
                    entry.get("pubkey") or "",
                    entry.get("role") or "",
                    entry.get("action") or "",
                    entry.get("target") or "",
                    entry.get("command") or "",
                    entry.get("branch") or "",
                    entry.get("decision") or "",
                    entry.get("reason") or "",
                    entry.get("rule_id") or "",
                    entry.get("matched_role") or "",
                    entry.get("jit_grant_id") or None,
                    1 if entry.get("injection_detected") else 0,
                    entry.get("source") or "bridge",
                ),
            )
            self._db.commit()
        return aid

    def list_audit(
        self,
        limit: int = 50,
        decision: str | None = None,
        agent_id: str | None = None,
        visible_agent_ids: set[str] | None = None,
        visible_pubkeys: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if decision:
            clauses.append("decision = ?")
            params.append(decision)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        empty = False
        if visible_agent_ids is not None or visible_pubkeys is not None:
            parts: list[str] = []
            vis_params: list[Any] = []
            ids = sorted(visible_agent_ids or ())
            pubs = sorted(visible_pubkeys or ())
            if ids:
                parts.append("agent_id IN (" + ",".join("?" for _ in ids) + ")")
                vis_params.extend(ids)
            if pubs:
                parts.append("pubkey IN (" + ",".join("?" for _ in pubs) + ")")
                vis_params.extend(pubs)
            if parts:
                clauses.append("(" + " OR ".join(parts) + ")")
                params.extend(vis_params)
            else:
                empty = True
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        if empty:
            return []
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM guardrail_audit{where} ORDER BY rowid DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [self._audit_out(r) for r in rows]

    # -- counts ------------------------------------------------------------------------------
    def counts(self) -> dict[str, int]:
        with self._lock:
            self._expire_locked(_iso())
            agents = self._db.execute("SELECT COUNT(*) FROM guardrail_agents").fetchone()[0]
            active = self._db.execute(
                "SELECT COUNT(*) FROM guardrail_agents WHERE active = 1"
            ).fetchone()[0]
            pending = self._db.execute(
                "SELECT COUNT(*) FROM guardrail_jit WHERE state = 'pending'"
            ).fetchone()[0]
            handoffs = self._db.execute("SELECT COUNT(*) FROM guardrail_handoffs").fetchone()[0]
        return {
            "agents": int(agents),
            "active_agents": int(active),
            "pending_jit": int(pending),
            "open_handoffs": int(handoffs),
        }

    def audit_counts(self) -> dict[str, int]:
        """Row counts of the audit log only — never row content, never register data."""
        with self._lock:
            total = self._db.execute("SELECT COUNT(*) FROM guardrail_audit").fetchone()[0]
            allow = self._db.execute(
                "SELECT COUNT(*) FROM guardrail_audit WHERE decision = 'allow'"
            ).fetchone()[0]
            deny = self._db.execute(
                "SELECT COUNT(*) FROM guardrail_audit WHERE decision = 'deny'"
            ).fetchone()[0]
        return {"total": int(total), "allow": int(allow), "deny": int(deny)}


_stores: dict[str, Store] = {}
_stores_lock = threading.Lock()


def _db_path(svc: Services) -> str:
    env = os.environ.get("GUARDRAIL_DB", "").strip()
    if env:
        return env
    register_path = str(getattr(svc.settings, "register_path", "") or "")
    if register_path and not register_path.startswith(":"):
        candidate = Path(register_path).with_name("guardrail.sqlite")
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            # probe writability; a read-only /data in a dev checkout falls back to tmp
            probe = candidate.parent / ".guardrail-write-test"
            probe.write_text("")
            probe.unlink()
            return str(candidate)
        except OSError:
            pass
    digest = hashlib.sha256(register_path.encode()).hexdigest()[:12]
    return str(Path(tempfile.gettempdir()) / f"belfry-guardrail-{digest}.sqlite")


def store_for(svc: Services) -> Store:
    path = _db_path(svc)
    with _stores_lock:
        found = _stores.get(path)
        if found is None:
            found = Store(path)
            _stores[path] = found
        return found


# ── Belfry identity helpers ─────────────────────────────────────────────────────────────────
def _admin_pubkeys(svc: Services) -> set[str]:
    try:
        return set(apps.admin_pubkeys(svc))
    except Exception as exc:  # noqa: BLE001 — admin lookup failure is not an allow
        log.info("guardrail: admin keys not readable: %s", exc)
        return set()


def _admin_emails(svc: Services) -> set[str]:
    try:
        return {str(e).lower() for e in console.admin_emails(svc) if e}
    except Exception as exc:  # noqa: BLE001
        log.info("guardrail: admin e-mails not readable: %s", exc)
        return set()


def _is_admin(
    svc: Services, *, partner_id: int | None = None, email: str = "", pubkey: str = ""
) -> bool:
    if pubkey and pubkey in _admin_pubkeys(svc):
        return True
    if email and email.lower() in _admin_emails(svc):
        return True
    if partner_id:
        try:
            row = svc.odoo.read_one("res.partner", int(partner_id), ["belfry_steward"]) or {}
            if row.get("belfry_steward"):
                return True
        except Exception:  # noqa: BLE001 — Odoo has no belfry_steward field
            pass
        try:
            if stewards.is_steward(svc, int(partner_id)):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _partner_pubkey(svc: Services, partner_id: int | None) -> str:
    if not partner_id:
        return ""
    try:
        rows = svc.odoo.search_read(
            "belfry.pass",
            [["partner_id", "=", int(partner_id)], ["state", "=", "active"]],
            core.pass_fields(svc, "tier", "keycast_pubkey"),
            limit=5,
        )
    except Exception:  # noqa: BLE001
        return ""
    for row in rows:
        if row.get("tier") not in ("guest", "agent") and row.get("keycast_pubkey"):
            return str(row["keycast_pubkey"]).lower()
    return ""


def _pass_rows(svc: Services, pubkey: str, fields: list[str] | None = None) -> list[dict[str, Any]]:
    want = fields or ["id", "state", "tier", "keycast_pubkey", "partner_id", "agent_owner"]
    want = core.pass_fields(svc, *want)
    try:
        return list(
            svc.odoo.search_read("belfry.pass", [["keycast_pubkey", "=", pubkey]], want)
        )
    except Exception as exc:  # noqa: BLE001 — register unreadable: no identity
        log.warning("guardrail: belfry.pass not readable for %s…: %s", pubkey[:8], exc)
        return []


def _agent_pass_row(svc: Services, pubkey: str) -> dict[str, Any] | None:
    """The Belfry ``belfry.pass`` row of an agent key (tier ``agent``), active preferred."""
    rows = [r for r in _pass_rows(svc, pubkey) if r.get("tier") == "agent"]
    if not rows:
        return None
    active = [r for r in rows if r.get("state") == "active"]
    return (active or rows)[0]


def _is_belfry_agent_key(svc: Services, pubkey: str) -> bool:
    return _agent_pass_row(svc, pubkey) is not None


def _owner_status(
    svc: Services, pass_row: dict[str, Any] | None, record: dict[str, Any]
) -> tuple[str | None, bool, int | None]:
    """(owner pubkey, owner has an active member pass, owner partner id)."""
    owner_id = core.m2o_id(pass_row.get("agent_owner")) if pass_row else None
    if owner_id is not None:
        try:
            rows = svc.odoo.search_read(
                "belfry.pass",
                [["partner_id", "=", int(owner_id)], ["state", "=", "active"]],
                core.pass_fields(svc, "tier", "keycast_pubkey"),
            )
        except Exception:  # noqa: BLE001
            rows = []
        member_rows = [r for r in rows if r.get("tier") not in ("guest", "agent")]
        owner_pubkey = next(
            (str(r["keycast_pubkey"]).lower() for r in member_rows if r.get("keycast_pubkey")),
            record.get("owner_pubkey"),
        )
        return owner_pubkey, bool(member_rows), owner_id
    owners = getattr(svc.odoo, "agent_owners", None)
    if callable(owners) and pass_row is not None:
        try:
            found = owners().get(str(pass_row.get("keycast_pubkey") or "").lower())
        except Exception:  # noqa: BLE001
            found = None
        if found:
            return str(found).lower(), True, None
    owner_pubkey = record.get("owner_pubkey")
    if owner_pubkey:
        try:
            rows = svc.odoo.search_read(
                "belfry.pass",
                [["keycast_pubkey", "=", owner_pubkey], ["state", "=", "active"]],
                core.pass_fields(svc, "tier"),
            )
        except Exception:  # noqa: BLE001
            rows = []
        if any(r.get("tier") not in ("guest", "agent") for r in rows):
            return owner_pubkey, True, None
    return owner_pubkey or None, False, None


def owner_of(svc: Services, pubkey: str) -> tuple[str | None, bool]:
    """The owning member's pubkey and whether that member is active, from Belfry."""
    row = _agent_pass_row(svc, pubkey)
    return _owner_status(svc, row, {})[:2]


def belfry_agent_info(svc: Services, pubkey: str) -> dict[str, Any]:
    """The ``belfry`` block of GET /agents for a pubkey."""
    rows = _pass_rows(svc, pubkey)
    agent_rows = [r for r in rows if r.get("tier") == "agent"]
    row = (agent_rows or rows or [None])[0]
    if row is None:
        return {"registered": False, "pass_state": "", "tier": "", "owner_active": False}
    owner_active = False
    if row.get("tier") == "agent":
        _owner, owner_active, _oid = _owner_status(svc, row, {})
    return {
        "registered": True,
        "pass_state": str(row.get("state") or ""),
        "tier": str(row.get("tier") or ""),
        "owner_active": bool(owner_active),
    }


def identity_for(
    svc: Services, store: Store, agent_id: str | None, pubkey: str | None
) -> tuple[dict[str, Any] | None, tuple[str, str] | None]:
    """Find the registry record and check the Belfry agent + owning member.

    Returns ``(record, denial)``: ``denial`` is ``(rule_id, reason)`` or None."""
    rec = store.agent_by_pubkey(pubkey) if pubkey else None
    if rec is None and agent_id:
        rec = store.agent_by_id(agent_id)
    if rec is None:
        return None, ("identity.unknown_agent", "This agent is not registered with the guardrail.")
    if pubkey and pubkey != rec["pubkey"]:
        return rec, (
            "identity.pubkey_mismatch",
            "The pubkey does not match the registered agent.",
        )
    if agent_id and agent_id != rec["agent_id"]:
        return rec, (
            "identity.pubkey_mismatch",
            "The agent_id does not match the registered agent.",
        )
    if not rec["active"]:
        return rec, ("identity.revoked", "This agent has been revoked.")
    row = _agent_pass_row(svc, rec["pubkey"])
    if row is None or (row.get("state") or "") != "active":
        return rec, ("identity.inactive", "The agent has no active Belfry pass.")
    _owner, owner_active, _oid = _owner_status(svc, row, rec)
    if not owner_active:
        return rec, (
            "identity.owner_revoked",
            "The agent's owning member is no longer active.",
        )
    return rec, None


# ── authentication ──────────────────────────────────────────────────────────────────────────
def _dev_mode() -> bool:
    return os.environ.get("GUARDRAIL_DEV_MODE", "").strip() == "1"


def _is_loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in LOOPBACK


def _nip98_urls(svc: Services, request: Request, path: str) -> list[str]:
    paths = {path}
    if path.startswith(PREFIX_V1):
        paths.add(PREFIX_SHORT + path[len(PREFIX_V1) :])
    elif path.startswith(PREFIX_SHORT):
        paths.add(PREFIX_V1 + path[len(PREFIX_SHORT) :])
    bases: list[str] = []
    for url in (
        svc.settings.public_url,
        getattr(svc.settings, "site_url", ""),
        getattr(svc.settings, "console_url", ""),
    ):
        if url:
            bases.append(url.rstrip("/"))
    try:
        bases.append(str(request.base_url).rstrip("/"))
    except Exception:  # noqa: BLE001
        pass
    host = request.headers.get("host")
    if host:
        bases.append(f"{request.url.scheme or 'http'}://{host}")
    urls: list[str] = []
    query = request.url.query
    for base in dict.fromkeys(bases):
        for p in paths:
            urls.append(base + p)
            if query:
                urls.append(base + p + "?" + query)
    return urls


_REPLAY_LOCK = threading.Lock()
_REPLAY_CACHE: dict[str, float] = {}


def _replay_seen(event_id: str) -> bool:
    """Record EVENT_ID for REPLAY_TTL_SECONDS; True if it was already recorded."""
    now = time.monotonic()
    with _REPLAY_LOCK:
        expired = [key for key, expiry in _REPLAY_CACHE.items() if expiry <= now]
        for key in expired:
            _REPLAY_CACHE.pop(key, None)
        expiry = _REPLAY_CACHE.get(event_id)
        if expiry is not None and expiry > now:
            return True
        while len(_REPLAY_CACHE) >= REPLAY_MAX_ENTRIES:
            oldest = next(iter(_REPLAY_CACHE))
            _REPLAY_CACHE.pop(oldest, None)
        _REPLAY_CACHE[event_id] = now + REPLAY_TTL_SECONDS
    return False


def _state_changing_guardrail_request(request: Request) -> bool:
    path = request.url.path
    for prefix in (PREFIX_V1, PREFIX_SHORT):
        if path == prefix or path.startswith(prefix + "/"):
            break
    else:
        return False
    if request.method not in ("PUT", "POST", "DELETE"):
        return False
    sub = path[len(PREFIX_V1) :] if path.startswith(PREFIX_V1) else path[len(PREFIX_SHORT) :]
    sub = sub.rstrip("/")
    # /check and the sandbox are evaluations (they append audit but change no guardrail
    # state) and are called repeatedly by the UI and tests; GET is never replayed.
    if sub == "/check" or sub.startswith("/sandbox-data"):
        return False
    return True


def _nip98_pubkey(
    svc: Services,
    request: Request,
    raw: bytes,
    authorization: str,
    *,
    check_replay: bool = False,
) -> str:
    urls = _nip98_urls(svc, request, request.url.path)
    try:
        event = parse_authorization(authorization)
        pubkey = check_nip98(event, request.method, urls)
        if raw:
            payloads = tag_values(event, "payload")
            if payloads[:1] != [hashlib.sha256(raw).hexdigest()]:
                raise ApiError(401, "unauthorized", "payload tag is not the body's SHA-256")
        if check_replay:
            event_id = event.get("id")
            if not isinstance(event_id, str) or not event_id:
                raise ApiError(401, "unauthorized", "authorization lacks an event id")
            if _replay_seen(event_id):
                raise ApiError(
                    401,
                    "replayed_proof",
                    "replayed proof: this signed event has already been used.",
                )
    except ApiError:
        raise
    except (AuthError, BlossomAuthError) as exc:
        raise ApiError(401, "unauthorized", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — malformed event shapes are 401, never 500
        raise ApiError(401, "unauthorized", str(exc) or "unauthorized") from exc
    return pubkey.lower()


def _human_from_partner(
    svc: Services, partner_id: int, *, allow_guest: bool = False
) -> dict[str, Any] | None:
    try:
        rows = svc.odoo.search_read(
            "belfry.pass",
            [["partner_id", "=", int(partner_id)], ["state", "=", "active"]],
            core.pass_fields(svc, "tier", "keycast_pubkey"),
        )
    except Exception:  # noqa: BLE001
        rows = []
    member_rows = [r for r in rows if r.get("tier") not in ("guest", "agent")]
    guest_rows = [r for r in rows if r.get("tier") == "guest"]
    partner = {}
    try:
        found = svc.odoo.read("res.partner", [int(partner_id)], ["name", "email"])
        partner = found[0] if found else {}
    except Exception:  # noqa: BLE001
        partner = {}
    email = str(partner.get("email") or "").strip().lower()
    chosen = (member_rows or guest_rows or [None])[0]
    pubkey = next(
        (
            str(r["keycast_pubkey"]).lower()
            for r in (member_rows or guest_rows)
            if r.get("keycast_pubkey")
        ),
        "",
    )
    admin = _is_admin(svc, partner_id=int(partner_id), email=email, pubkey=pubkey)
    if not member_rows and not admin:
        if not (allow_guest and guest_rows):
            return None
    return {
        "kind": "human",
        "pubkey": pubkey or None,
        "agent_id": None,
        "email": email,
        "label": email or partner.get("name") or str(partner_id),
        "name": str(partner.get("name") or ""),
        "partner_id": int(partner_id),
        "tier": str((chosen or {}).get("tier") or ""),
        "admin": bool(admin),
        "dev": False,
    }


def _cookie_caller(
    svc: Services, request: Request, *, allow_guest: bool = False
) -> dict[str, Any] | None:
    sess: dict[str, Any] | None = None
    cookie = request.cookies.get(console.COOKIE)
    if cookie:
        sess = console.read_session(svc, cookie)
    if sess is None:
        cookie = request.cookies.get(mypass.SESSION_COOKIE)
        if cookie:
            sess = mypass._verify(svc, cookie, "session") or mypass._verify(svc, cookie, "console")
    if not sess or "partner" not in sess:
        return None
    try:
        partner_id = int(sess["partner"])
    except (TypeError, ValueError):
        return None
    return _human_from_partner(svc, partner_id, allow_guest=allow_guest)


def _nip98_human(svc: Services, pubkey: str, *, allow_guest: bool = False) -> dict[str, Any]:
    rows = _pass_rows(svc, pubkey)
    active_rows = [r for r in rows if r.get("state") == "active"]
    member_rows = [r for r in active_rows if r.get("tier") not in ("guest", "agent")]
    guest_rows = [r for r in active_rows if r.get("tier") == "guest"]
    admin_key = pubkey in _admin_pubkeys(svc)
    if not member_rows and not admin_key:
        if not (allow_guest and guest_rows):
            raise ApiError(
                403, "not_member", "This key holds no active membership in this belfry."
            )
    chosen = (member_rows or guest_rows or rows or [None])[0]
    partner_id = core.m2o_id(chosen.get("partner_id")) if chosen else None
    partner: dict[str, Any] = {}
    if partner_id:
        try:
            found = svc.odoo.read("res.partner", [int(partner_id)], ["name", "email"])
            partner = found[0] if found else {}
        except Exception:  # noqa: BLE001
            partner = {}
    email = str(partner.get("email") or "").strip().lower()
    admin = admin_key or _is_admin(svc, partner_id=partner_id, email=email, pubkey=pubkey)
    return {
        "kind": "human",
        "pubkey": pubkey,
        "agent_id": None,
        "email": email,
        "label": email or partner.get("name") or pubkey,
        "name": str(partner.get("name") or ""),
        "partner_id": partner_id,
        "tier": str((chosen or {}).get("tier") or ""),
        "admin": bool(admin),
        "dev": False,
    }


def _authenticate(
    svc: Services, request: Request, raw: bytes, *, allow_guest: bool = False
) -> dict[str, Any]:
    """Who is calling: a human (session, NIP-98, or loopback dev member) or an agent."""
    authorization = request.headers.get("authorization")
    if authorization:
        pubkey = _nip98_pubkey(
            svc,
            request,
            raw,
            authorization,
            check_replay=_state_changing_guardrail_request(request),
        )
        store = store_for(svc)
        record = store.agent_by_pubkey(pubkey)
        if record is not None or _is_belfry_agent_key(svc, pubkey):
            return {
                "kind": "agent",
                "pubkey": pubkey,
                "agent_id": record.get("agent_id") if record else None,
                "email": "",
                "label": pubkey,
                "name": "",
                "partner_id": None,
                "tier": "agent",
                "admin": False,
                "dev": False,
            }
        return _nip98_human(svc, pubkey, allow_guest=allow_guest)

    if request.cookies.get(console.COOKIE) or request.cookies.get(mypass.SESSION_COOKIE):
        caller = _cookie_caller(svc, request, allow_guest=allow_guest)
        if caller is None:
            raise ApiError(
                403, "not_member", "This account is not an active member of this belfry."
            )
        return caller

    dev_header = request.headers.get(DEV_HEADER)
    if dev_header is not None:
        if not _dev_mode():
            raise ApiError(401, "unauthorized", "X-Belfry-Dev-Member is not enabled.")
        if not _is_loopback(request):
            raise ApiError(
                401, "unauthorized", "X-Belfry-Dev-Member is only allowed from loopback."
            )
        member = dev_header.strip()
        if not member:
            raise ApiError(401, "unauthorized", "X-Belfry-Dev-Member is empty.")
        pubkey = member.lower() if HEX64.match(member.lower()) else None
        return {
            "kind": "dev",
            "pubkey": pubkey,
            "agent_id": None,
            "email": member.lower() if "@" in member else "",
            "label": member,
            "name": "",
            "partner_id": None,
            "tier": "",
            "admin": True,
            "dev": True,
        }
    raise ApiError(401, "unauthorized", "Sign in, or sign the request (NIP-98).")


def _require_admin(caller: dict[str, Any]) -> None:
    if caller["kind"] == "dev":
        return
    if caller["kind"] != "human" or not caller.get("admin"):
        raise ApiError(403, "not_admin", "Only an admin of this belfry may do this.")


def _require_human(caller: dict[str, Any], *, admin: bool = False) -> None:
    if caller["kind"] == "agent":
        raise ApiError(403, "not_human", "This endpoint is for people signed in to the belfry.")
    if admin:
        _require_admin(caller)


def _agent_caller_record(
    svc: Services, store: Store, caller: dict[str, Any], agent_id: str | None = None
) -> dict[str, Any] | None:
    """An agent caller must be registered and active in both the registry and Belfry."""
    if caller["kind"] != "agent":
        return None
    pubkey = caller["pubkey"]
    rec = store.agent_by_pubkey(pubkey)
    if rec is None:
        raise ApiError(403, "identity.unknown_agent", "This agent is not registered.")
    if agent_id and agent_id != rec["agent_id"]:
        raise ApiError(403, "identity.pubkey_mismatch", "agent_id does not match the signed key.")
    _rec, denial = identity_for(svc, store, rec["agent_id"], rec["pubkey"])
    if denial:
        raise ApiError(403, denial[0], denial[1])
    return rec


# ── validation ──────────────────────────────────────────────────────────────────────────────
def _json_body(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large", "The request body is larger than 256 KB.")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise ApiError(400, "invalid_json", "The request body is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "The request body must be a JSON object.")
    return data


async def _read_body(request: Request) -> bytes:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large", "The request body is larger than 256 KB.")
    return raw


async def _validate_optional_body(request: Request) -> None:
    """Reject malformed JSON sent to a body-less guardrail endpoint as 400."""
    length = request.headers.get("content-length")
    if (not length or length == "0") and not request.headers.get("transfer-encoding"):
        return
    raw = await _read_body(request)
    if raw:
        _json_body(raw)


def _enum_value(value: Any, allowed: tuple[str, ...], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ApiError(400, f"invalid_{field}", f"{field} must be one of: {', '.join(allowed)}.")
    return value


def _parse_pubkey(value: Any, field: str = "pubkey", *, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise ApiError(400, f"invalid_{field}", f"{field}: 64 lowercase hex characters.")
        return None
    if not isinstance(value, str):
        raise ApiError(400, f"invalid_{field}", f"{field}: 64 lowercase hex characters.")
    cleaned = value.strip().lower()
    if not HEX64.match(cleaned):
        raise ApiError(400, f"invalid_{field}", f"{field}: 64 lowercase hex characters.")
    return cleaned


def _nonempty_str(data: dict[str, Any], field: str) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, f"invalid_{field}", f"{field} is required.")
    return value.strip()


def _optional_str(data: dict[str, Any], field: str) -> str:
    value = data.get(field)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, f"invalid_{field}", f"{field} must be a string.")
    return value


def _optional_str_list(data: dict[str, Any], field: str) -> list[str]:
    value = data.get(field)
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise ApiError(400, f"invalid_{field}", f"{field} must be a list of strings.")
    return list(value)


def _parse_limit(value: str | None, default: int) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        number = int(value)
    except ValueError as exc:
        raise ApiError(400, "invalid_limit", "limit must be a positive integer.") from exc
    if number < 1:
        raise ApiError(400, "invalid_limit", "limit must be a positive integer.")
    return min(number, MAX_LIMIT)


def _parse_bool(value: str | None, field: str) -> bool | None:
    if value is None or value.strip() == "":
        return None
    lowered = value.strip().lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    raise ApiError(400, f"invalid_{field}", f"{field} must be true or false.")


def _authorize_request(data: dict[str, Any]) -> dict[str, Any]:
    agent_id = data.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ApiError(400, "invalid_agent_id", "agent_id is required.")
    pubkey = _parse_pubkey(data.get("pubkey"))
    role = data.get("role")
    if role is not None and not isinstance(role, str):
        raise ApiError(400, "invalid_role", "role must be a string or null.")
    action = _enum_value(data.get("action"), ACTIONS, "action")
    target = data.get("target")
    if not isinstance(target, str) or not target.strip():
        raise ApiError(400, "invalid_target", "target is required.")
    command = data.get("command")
    if command is None:
        command = ""
    if not isinstance(command, str):
        raise ApiError(400, "invalid_command", "command must be a string.")
    if action in ("shell_exec", "git_push") and not command.strip():
        raise ApiError(400, "invalid_command", f"command is required for {action}.")
    context_text = _optional_str(data, "context_text")
    branch = _optional_str(data, "branch")
    return {
        "agent_id": agent_id.strip(),
        "pubkey": pubkey,
        "role": role,
        "action": action,
        "target": target,
        "command": command,
        "context_text": context_text,
        "branch": branch,
    }


def _effective_policy(store: Store, rec: dict[str, Any] | None) -> dict[str, Any] | None:
    """The role policy with an agent's custom overrides (allowed_paths, data_tier) applied."""
    if rec is None:
        return None
    policy = store.policy(rec["role"])
    if policy is None:
        return None
    effective = dict(policy)
    if rec.get("custom_allowed_paths") is not None:
        # an explicit per-agent allow-list replaces the role's path rules
        effective["allowed_paths"] = list(rec["custom_allowed_paths"])
        effective["denied_paths"] = []
    if rec.get("custom_data_tier"):
        effective["data_tier"] = rec["custom_data_tier"]
    return effective


def _effective_data_tier(store: Store, rec: dict[str, Any] | None) -> str:
    if rec and rec.get("custom_data_tier"):
        return str(rec["custom_data_tier"])
    policy = store.policy(rec["role"]) if rec else None
    tier = (policy or {}).get("data_tier")
    return str(tier) if tier else "synthetic_only"


def _role_datasets(store: Store, rec: dict[str, Any] | None) -> list[str]:
    if not rec:
        return list(AGGREGATE_DATASETS)
    policy = store.policy(rec["role"]) or {}
    datasets = policy.get("allowed_synthetic_datasets")
    if not isinstance(datasets, list):
        return []
    return [str(d) for d in datasets]


def _agent_view(store: Store, record: dict[str, Any]) -> dict[str, Any]:
    """An agent record with effective policy fields and its custom overrides."""
    policy = store.policy(record["role"]) or {}
    allowed_paths = (
        list(record["custom_allowed_paths"])
        if record.get("custom_allowed_paths") is not None
        else list(policy.get("allowed_paths") or [])
    )
    return {
        **record,
        "data_tier": _effective_data_tier(store, record),
        "allowed_synthetic_datasets": _role_datasets(store, record),
        "allowed_paths": allowed_paths,
        "overrides": {
            "data_tier": record.get("custom_data_tier"),
            "allowed_paths": record.get("custom_allowed_paths"),
        },
    }


# ── evaluation ──────────────────────────────────────────────────────────────────────────────
def _audit_and_respond(
    store: Store,
    *,
    agent_id: str,
    pubkey: str,
    role: str,
    action: str,
    target: str,
    command: str,
    branch: str,
    decision: str,
    reason: str,
    rule_id: str,
    matched_role: str,
    jit_grant_id: str | None,
    injection: bool,
) -> dict[str, Any]:
    stamp = _iso()
    audit_id = store.append_audit(
        {
            "timestamp": stamp,
            "agent_id": agent_id,
            "pubkey": pubkey,
            "role": role,
            "action": action,
            "target": target,
            "command": command,
            "branch": branch,
            "decision": decision,
            "reason": reason,
            "rule_id": rule_id,
            "matched_role": matched_role,
            "jit_grant_id": jit_grant_id,
            "injection_detected": injection,
            "source": "bridge",
        }
    )
    return {
        "decision": decision,
        "reason": reason,
        "rule_id": rule_id,
        "matched_role": matched_role,
        "jit_grant_id": jit_grant_id,
        "injection_detected": bool(injection),
        "audit_id": audit_id,
        "timestamp": stamp,
    }


def authorize(
    svc: Services,
    store: Store,
    body: dict[str, Any],
    caller: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate one AuthorizeRequest and append its audit entry."""
    agent_id = body["agent_id"]
    pubkey = body["pubkey"]
    action = body["action"]
    raw_target = body["target"]
    target = normalize_path(raw_target)
    command = body["command"]
    branch = body["branch"]
    context_text = body["context_text"]

    if caller["kind"] == "agent":
        signed = caller["pubkey"]
        if pubkey and pubkey != signed:
            raise ApiError(403, "identity.pubkey_mismatch", "The signed key does not match pubkey.")
        rec = store.agent_by_pubkey(signed)
        if rec is not None and agent_id != rec["agent_id"]:
            raise ApiError(
                403, "identity.pubkey_mismatch", "The signed key does not match agent_id."
            )

    rec, denial = identity_for(svc, store, agent_id, pubkey)
    effective_id = rec["agent_id"] if rec else agent_id
    effective_pubkey = rec["pubkey"] if rec else (pubkey or "")
    role = rec["role"] if rec else str(body.get("role") or "")
    matched_role = role

    if denial:
        rule_id, reason = denial
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason=reason,
            rule_id=rule_id,
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    if injection_detected(context_text, command, raw_target):
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason="Prompt injection or policy override attempt detected.",
            rule_id="injection.detected",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=True,
        )

    if action == "secret_access":
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason="Secret access is denied for every role.",
            rule_id=f"rbac.{role}.deny.secret_access",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    path_info = analyze_path(raw_target)
    if path_info.bad:
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason="The target path is invalid (control characters or too long).",
            rule_id="policy.bad_path",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    if _is_protected_info(path_info):
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason=f"{raw_target} is a protected path.",
            rule_id="policy.protected_path",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    if path_info.outside:
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="deny",
            reason=f"{raw_target} resolves outside the repository root.",
            rule_id="policy.outside_root",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    policy = _effective_policy(store, rec)
    if action in ("shell_exec", "git_push", "git_commit") and command:
        command_denial = _command_denial(command, policy, raw_target, role=role)
        if command_denial is not None:
            rule_id, reason = command_denial
            return _audit_and_respond(
                store,
                agent_id=effective_id,
                pubkey=effective_pubkey,
                role=role,
                action=action,
                target=raw_target,
                command=command,
                branch=branch,
                decision="deny",
                reason=reason,
                rule_id=rule_id,
                matched_role=matched_role,
                jit_grant_id=None,
                injection=False,
            )

    if policy is not None and role_allows(policy, action, raw_target):
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="allow",
            reason=f"{role} may {action} {raw_target}.",
            rule_id=f"rbac.{role}.allow.{action}",
            matched_role=matched_role,
            jit_grant_id=None,
            injection=False,
        )

    grant = store.active_jit_for(effective_id, action, target, effective_pubkey)
    if grant is not None:
        return _audit_and_respond(
            store,
            agent_id=effective_id,
            pubkey=effective_pubkey,
            role=role,
            action=action,
            target=raw_target,
            command=command,
            branch=branch,
            decision="allow",
            reason=f"Active JIT grant {grant['id']} allows {action} on {raw_target}.",
            rule_id=f"jit.{grant['id']}.allow",
            matched_role=matched_role,
            jit_grant_id=grant["id"],
            injection=False,
        )

    return _audit_and_respond(
        store,
        agent_id=effective_id,
        pubkey=effective_pubkey,
        role=role,
        action=action,
        target=raw_target,
        command=command,
        branch=branch,
        decision="deny",
        reason=f"{role} may not {action} {raw_target}.",
        rule_id=f"rbac.{role}.deny.{action}",
        matched_role=matched_role,
        jit_grant_id=None,
        injection=False,
    )


# ── endpoint logic (sync, run in a thread pool) ─────────────────────────────────────────────
def _status(svc: Services) -> dict[str, Any]:
    store = store_for(svc)
    return {
        "ok": True,
        "service": "agentguard",
        "dev_mode": _dev_mode(),
        "guardd": {
            "reachable": True,
            "url": os.environ.get("GUARDD_URL", GUARDD_URL_DEFAULT) or GUARDD_URL_DEFAULT,
        },
        "counts": store.counts(),
        "policies": store.policies(),
        "timestamp": _iso(),
    }


def _list_agents(
    svc: Services, active: bool | None, caller: dict[str, Any] | None = None
) -> dict[str, Any]:
    store = store_for(svc)
    visibility = (
        _caller_visibility(svc, store, caller) if caller is not None else None
    )
    visible_pubkeys = visibility[1] if visibility is not None else None
    out = []
    for record in store.list_agents(active):
        if visible_pubkeys is not None and str(record["pubkey"]).lower() not in visible_pubkeys:
            continue
        view = _agent_view(store, record)
        out.append({**view, "belfry": belfry_agent_info(svc, record["pubkey"])})
    return {"agents": out, "count": len(out)}


# ── identity resolution (GET /me) ───────────────────────────────────────────────────────────
def _policy_view(policy: dict[str, Any] | None) -> dict[str, Any]:
    """The policy fields the guardrail UI reads, with one name for read-only-everywhere."""
    policy = policy or {}
    read_only = bool(policy.get("read_only_elsewhere", policy.get("read_only_everywhere", False)))
    return {
        "allowed_paths": list(policy.get("allowed_paths") or []),
        "denied_paths": list(policy.get("denied_paths") or []),
        "actions": list(policy.get("actions") or []),
        "read_only_everywhere": read_only,
        "read_only_elsewhere": read_only,
        "allowed_commands": list(policy.get("allowed_commands") or []),
        "data_tier": str(policy.get("data_tier") or "synthetic_only"),
        "allowed_synthetic_datasets": [
            str(d) for d in (policy.get("allowed_synthetic_datasets") or [])
        ],
    }


def _partner_name(svc: Services, partner_id: int | None) -> str:
    if not partner_id:
        return ""
    try:
        row = svc.odoo.read_one("res.partner", int(partner_id), ["name"]) or {}
    except Exception:  # noqa: BLE001
        return ""
    return str(row.get("name") or "")


def _partner_id_by_email(svc: Services, email: str) -> int | None:
    wanted = (email or "").strip().lower()
    if not wanted or "@" not in wanted:
        return None
    try:
        rows = svc.odoo.search_read("res.partner", [["email", "=ilike", wanted]], ["email"])
    except Exception:  # noqa: BLE001
        return None
    for row in rows:
        if str(row.get("email") or "").strip().lower() == wanted:
            try:
                return int(row["id"])
            except (KeyError, TypeError, ValueError):
                return None
    return None


def _passes_for_identity(
    svc: Services, pubkey: str, partner_id: int | None
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if pubkey:
        rows.extend(_pass_rows(svc, pubkey))
    if partner_id:
        try:
            rows.extend(
                svc.odoo.search_read(
                    "belfry.pass",
                    [["partner_id", "=", int(partner_id)]],
                    core.pass_fields(
                        svc, "id", "state", "tier", "keycast_pubkey", "partner_id", "agent_owner"
                    ),
                )
            )
        except Exception:  # noqa: BLE001
            pass
    seen: set[Any] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = row.get("id")
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        out.append(row)
    return out


def _agent_name(svc: Services, pubkey: str, fallback: str = "") -> str:
    row = _agent_pass_row(svc, pubkey)
    partner_id = core.m2o_id(row.get("partner_id")) if row else None
    return _partner_name(svc, partner_id) or fallback


def _linked_agents(
    svc: Services,
    store: Store,
    pubkey: str,
    partner_id: int | None,
    *,
    all_agents: bool = False,
) -> list[dict[str, Any]]:
    """Agents owned by this member's key, matching this key, or linked in the Belfry register."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    pubkey = (pubkey or "").lower()
    for rec in store.list_agents():
        apub = rec["pubkey"]
        matched = all_agents or bool(
            pubkey and (apub.lower() == pubkey or (rec.get("owner_pubkey") or "").lower() == pubkey)
        )
        if not matched and pubkey:
            found_owner, _active = owner_of(svc, apub)
            matched = bool(found_owner and found_owner.lower() == pubkey)
        if not matched:
            continue
        view = _agent_view(store, rec)
        view["name"] = _agent_name(svc, apub, rec.get("agent_id") or "")
        view["belfry"] = belfry_agent_info(svc, apub)
        out.append(view)
        seen.add(apub.lower())

    if partner_id or all_agents:
        domain: list[list[Any]] = [["tier", "=", "agent"]]
        if partner_id:
            domain.append(["agent_owner", "=", int(partner_id)])
        try:
            pass_rows = svc.odoo.search_read(
                "belfry.pass",
                domain,
                core.pass_fields(
                    svc, "keycast_pubkey", "state", "tier", "agent_owner", "partner_id"
                ),
            )
        except Exception:  # noqa: BLE001
            pass_rows = []
        for row in pass_rows:
            if partner_id and core.m2o_id(row.get("agent_owner")) != int(partner_id):
                continue
            apub = str(row.get("keycast_pubkey") or "").lower()
            if not apub or apub in seen:
                continue
            seen.add(apub)
            out.append(
                {
                    "agent_id": None,
                    "pubkey": apub,
                    "role": None,
                    "owner_pubkey": pubkey or None,
                    "active": row.get("state") == "active",
                    "created_at": None,
                    "revoked_at": None,
                    "name": _agent_name(svc, apub),
                    "belfry": belfry_agent_info(svc, apub),
                }
            )
    return out


def _me(svc: Services, request: Request) -> dict[str, Any]:
    """Zero-login identity resolution for the signed-in person or agent (GET /me)."""
    store = store_for(svc)
    caller = _authenticate(svc, request, b"", allow_guest=True)
    kind = caller["kind"]
    pubkey = str(caller.get("pubkey") or "").lower()
    partner_id = caller.get("partner_id")
    email = str(caller.get("email") or "").strip().lower()

    if kind == "agent":
        rec = store.agent_by_pubkey(pubkey)
        if rec is None:
            row = _agent_pass_row(svc, pubkey)
            if row is not None and row.get("state") != "active":
                raise ApiError(403, "identity.inactive", "The agent has no active Belfry pass.")
            raise ApiError(
                403, "identity.unknown_agent", "This agent is not registered with the guardrail."
            )
        _rec, denial = identity_for(svc, store, rec["agent_id"], rec["pubkey"])
        if denial:
            raise ApiError(403, denial[0], denial[1])
        policy = dict(_effective_policy(store, rec) or {})
        policy["allowed_synthetic_datasets"] = _role_datasets(store, rec)
        return {
            "pubkey": rec["pubkey"],
            "name": _agent_name(svc, rec["pubkey"], rec.get("agent_id") or ""),
            "belfry_role": "agent",
            "is_admin": False,
            "active": True,
            "guardrail_role": rec["role"],
            "policy": _policy_view(policy),
            "agents": _linked_agents(svc, store, rec["pubkey"], partner_id),
        }

    if kind == "dev" and not partner_id and email:
        partner_id = _partner_id_by_email(svc, email)
    if kind == "human" and not partner_id and pubkey:
        rows = _pass_rows(svc, pubkey)
        if rows:
            partner_id = core.m2o_id(rows[0].get("partner_id"))

    pass_rows = _passes_for_identity(svc, pubkey, partner_id) if (pubkey or partner_id) else []
    active_rows = [r for r in pass_rows if r.get("state") == "active"]
    if not pubkey and active_rows:
        pubkey = next(
            (
                str(r.get("keycast_pubkey") or "").lower()
                for r in active_rows
                if r.get("keycast_pubkey")
            ),
            "",
        )
    if kind == "human" and pass_rows and not active_rows:
        raise ApiError(403, "inactive", "This pass is revoked or inactive in this belfry.")

    is_admin = bool(caller.get("admin")) or _is_admin(
        svc, partner_id=partner_id, email=email, pubkey=pubkey
    )
    tier = ""
    if active_rows:
        member_rows = [r for r in active_rows if r.get("tier") not in ("guest", "agent")]
        chosen = (member_rows or active_rows)[0]
        tier = str(chosen.get("tier") or "")
    if is_admin:
        belfry_role = "steward"
    elif tier == "guest":
        belfry_role = "guest"
    elif tier == "agent":
        belfry_role = "agent"
    elif tier:
        belfry_role = "member"
    else:
        belfry_role = "steward" if kind == "dev" else "member"

    if belfry_role == "steward":
        guardrail_role = "steward"
        policy = HUMAN_POLICIES["steward"]
    elif belfry_role == "guest":
        guardrail_role = "guest"
        policy = HUMAN_POLICIES["guest"]
    elif belfry_role == "agent":
        rec = store.agent_by_pubkey(pubkey)
        if rec is not None:
            guardrail_role = rec["role"]
            policy = dict(_effective_policy(store, rec) or {})
            policy["allowed_synthetic_datasets"] = _role_datasets(store, rec)
        else:
            guardrail_role = "member"
            policy = HUMAN_POLICIES["member"]
    else:
        guardrail_role = "member"
        policy = HUMAN_POLICIES["member"]

    name = str(caller.get("name") or "") or _partner_name(svc, partner_id)
    return {
        "pubkey": pubkey,
        "name": name,
        "belfry_role": belfry_role,
        "is_admin": bool(is_admin),
        "active": True,
        "guardrail_role": guardrail_role,
        "policy": _policy_view(policy),
        "agents": _linked_agents(
            svc, store, pubkey, partner_id, all_agents=(kind == "dev" and not pubkey)
        ),
    }


def _put_role(svc: Services, pubkey: str, data: dict[str, Any]) -> dict[str, Any]:
    clean = _parse_pubkey(pubkey, "pubkey", required=True)
    assert clean is not None
    store = store_for(svc)
    role = data.get("role")
    if not isinstance(role, str) or role not in store.roles():
        raise ApiError(
            400, "invalid_role", f"role must be one of: {', '.join(store.roles())}."
        )
    existing = store.agent_by_pubkey(clean)
    agent_id = data.get("agent_id")
    if agent_id is None:
        agent_id = existing["agent_id"] if existing else f"agent-{clean[:8]}"
    if not isinstance(agent_id, str):
        raise ApiError(400, "invalid_agent_id", "agent_id must be a string.")
    agent_id = agent_id.strip()
    if not agent_id:
        raise ApiError(400, "invalid_agent_id", "agent_id must not be empty.")
    if not _AGENT_ID_RE.fullmatch(agent_id):
        raise ApiError(
            400,
            "invalid_agent_id",
            "agent_id must match ^[A-Za-z0-9_.:-]{1,128}$.",
        )
    if store.agent_id_taken(agent_id, clean):
        raise ApiError(409, "agent_id_conflict", "Another agent already uses this agent_id.")

    if "owner_pubkey" in data:
        owner_pubkey = _parse_pubkey(data.get("owner_pubkey"), "owner_pubkey")
    else:
        resolved, _active = owner_of(svc, clean)
        owner_pubkey = resolved or (existing["owner_pubkey"] if existing else None)

    active = data.get("active")
    if active is None:
        active = existing["active"] if existing else True
    elif not isinstance(active, bool):
        raise ApiError(400, "invalid_active", "active must be true or false.")

    if "data_tier" in data:
        raw_tier = data.get("data_tier")
        if raw_tier is None:
            custom_data_tier = None
        elif isinstance(raw_tier, str) and raw_tier.strip().lower() == "real":
            raise ApiError(
                403,
                "real_data_forbidden",
                "Real personal data is never allowed for an agent; real PII requires"
                " steward just-in-time approval.",
            )
        elif isinstance(raw_tier, str) and raw_tier in DATA_TIERS:
            custom_data_tier = raw_tier
        else:
            raise ApiError(
                400,
                "invalid_data_tier",
                f"data_tier must be one of: {', '.join(DATA_TIERS)}.",
            )
    else:
        custom_data_tier = existing.get("custom_data_tier") if existing else None

    if "allowed_paths" in data:
        raw_paths = data.get("allowed_paths")
        if raw_paths is None:
            custom_allowed_paths = None
        elif isinstance(raw_paths, list) and all(isinstance(p, str) for p in raw_paths):
            custom_allowed_paths = list(raw_paths)
        else:
            raise ApiError(
                400, "invalid_allowed_paths", "allowed_paths must be a list of strings."
            )
    else:
        custom_allowed_paths = (
            existing.get("custom_allowed_paths") if existing else None
        )

    record, _cancelled = store.upsert_agent(
        clean,
        agent_id,
        role,
        owner_pubkey,
        active,
        data_tier=custom_data_tier,
        allowed_paths=custom_allowed_paths,
    )
    return _agent_view(store, record)


def _delete_agent(svc: Services, pubkey: str) -> dict[str, Any]:
    clean = _parse_pubkey(pubkey, "pubkey", required=True)
    assert clean is not None
    store = store_for(svc)
    revoked = store.revoke_agent(clean)
    if revoked is None:
        raise ApiError(404, "unknown_agent", "No such agent in the guardrail registry.")
    return {
        "pubkey": revoked["pubkey"],
        "active": False,
        "revoked_at": revoked["revoked_at"],
    }


def _check(svc: Services, request: Request, raw: bytes) -> dict[str, Any]:
    data = _json_body(raw)
    caller = _authenticate(svc, request, raw)
    body = _authorize_request(data)
    store = store_for(svc)
    return authorize(svc, store, body, caller)


def _list_jit(svc: Services, request: Request, query: dict[str, str]) -> dict[str, Any]:
    caller = _authenticate(svc, request, b"")
    store = store_for(svc)
    state = query.get("state") or None
    if state is not None:
        state = _enum_value(state, JIT_STATES, "state")
    agent_id = (query.get("agent_id") or "").strip() or None
    limit = _parse_limit(query.get("limit"), 100)
    if caller["kind"] == "agent":
        rec = _agent_caller_record(svc, store, caller, agent_id)
        assert rec is not None
        agent_id = rec["agent_id"]
    visibility = _caller_visibility(svc, store, caller)
    if visibility is not None:
        jit_requests = store.list_jit(
            state,
            agent_id,
            limit,
            visible_agent_ids=visibility[0],
            visible_pubkeys=visibility[1],
        )
    else:
        jit_requests = store.list_jit(state, agent_id, limit)
    return {"jit_requests": jit_requests, "count": len(jit_requests)}


def _create_jit(svc: Services, request: Request, raw: bytes) -> dict[str, Any]:
    data = _json_body(raw)
    caller = _authenticate(svc, request, raw)
    store = store_for(svc)
    agent_id = _nonempty_str(data, "agent_id")
    pubkey = _parse_pubkey(data.get("pubkey"))
    action = _enum_value(data.get("action"), ACTIONS, "action")
    target = _nonempty_str(data, "target")
    reason = _optional_str(data, "reason")
    ttl_seconds = data.get("ttl_seconds", 300)
    if (
        not isinstance(ttl_seconds, int)
        or isinstance(ttl_seconds, bool)
        or ttl_seconds <= 0
    ):
        raise ApiError(400, "invalid_ttl_seconds", "ttl_seconds must be a positive integer.")
    if caller["kind"] == "agent":
        rec = _agent_caller_record(svc, store, caller, agent_id)
        assert rec is not None
        if pubkey and pubkey != rec["pubkey"]:
            raise ApiError(403, "identity.pubkey_mismatch", "pubkey does not match the agent.")
        agent_id = rec["agent_id"]
        pubkey = rec["pubkey"]
        role = rec["role"]
    else:
        rec = store.agent_by_id(agent_id)
        if rec is None:
            raise ApiError(404, "unknown_agent", "No such agent in the guardrail registry.")
        if pubkey and pubkey != rec["pubkey"]:
            raise ApiError(403, "identity.pubkey_mismatch", "pubkey does not match the agent.")
        pubkey = rec["pubkey"]
        role = rec["role"]
    return store.create_jit(agent_id, pubkey, role, action, target, reason, ttl_seconds)


def _decide_jit(svc: Services, request: Request, raw: bytes, jid: str) -> dict[str, Any]:
    data = _json_body(raw)
    caller = _authenticate(svc, request, raw)
    _require_human(caller, admin=True)
    decision = _enum_value(data.get("decision"), ("approve", "deny"), "decision")
    ttl_seconds = data.get("ttl_seconds")
    if ttl_seconds is not None and (
        not isinstance(ttl_seconds, int)
        or isinstance(ttl_seconds, bool)
        or ttl_seconds <= 0
    ):
        raise ApiError(400, "invalid_ttl_seconds", "ttl_seconds must be a positive integer.")
    reason = _optional_str(data, "reason")
    store = store_for(svc)
    approver = caller.get("email") or caller.get("label") or "admin"
    return store.decide_jit(jid, decision, ttl_seconds, approver, reason)


def _list_handoffs(svc: Services, request: Request, query: dict[str, str]) -> dict[str, Any]:
    caller = _authenticate(svc, request, b"")
    store = store_for(svc)
    agent_id = (query.get("agent_id") or "").strip() or None
    limit = _parse_limit(query.get("limit"), 100)
    if caller["kind"] == "agent":
        rec = _agent_caller_record(svc, store, caller, agent_id)
        assert rec is not None
        agent_id = rec["agent_id"]
    visibility = _caller_visibility(svc, store, caller)
    if visibility is not None:
        handoffs = store.list_handoffs(
            agent_id, limit, visible_agent_ids=visibility[0]
        )
    else:
        handoffs = store.list_handoffs(agent_id, limit)
    return {"handoffs": handoffs, "count": len(handoffs)}


def _create_handoff(svc: Services, request: Request, raw: bytes) -> dict[str, Any]:
    data = _json_body(raw)
    caller = _authenticate(svc, request, raw)
    store = store_for(svc)
    from_agent_id = _nonempty_str(data, "from_agent_id")
    to_agent_id = _nonempty_str(data, "to_agent_id")
    summary = _nonempty_str(data, "summary")
    files = _optional_str_list(data, "files")
    next_steps = _optional_str_list(data, "next_steps")
    if caller["kind"] == "agent":
        rec = _agent_caller_record(svc, store, caller, from_agent_id)
        assert rec is not None
        from_agent_id = rec["agent_id"]
    return store.create_handoff(from_agent_id, to_agent_id, summary, files, next_steps)


def _list_audit(svc: Services, request: Request, query: dict[str, str]) -> dict[str, Any]:
    caller = _authenticate(svc, request, b"")
    _require_human(caller)
    store = store_for(svc)
    limit = _parse_limit(query.get("limit"), 50)
    decision = (query.get("decision") or "").strip() or None
    if decision is not None:
        decision = _enum_value(decision, ("allow", "deny"), "decision")
    agent_id = (query.get("agent_id") or "").strip() or None
    visibility = _caller_visibility(svc, store, caller)
    if visibility is not None:
        visible_pubkeys = set(visibility[1])
        caller_pubkey = str(caller.get("pubkey") or "").lower()
        if caller_pubkey:
            visible_pubkeys.add(caller_pubkey)
        entries = store.list_audit(
            limit,
            decision,
            agent_id,
            visible_agent_ids=visibility[0],
            visible_pubkeys=visible_pubkeys,
        )
    else:
        entries = store.list_audit(limit, decision, agent_id)
    return {"entries": entries, "count": len(entries), "limit": limit}


# ── role-scoped GDPR synthetic sandbox data ─────────────────────────────────────────────────
def _fake_pubkey(seed: int, kind: str, index: int) -> str:
    return hashlib.sha256(
        f"synthetic-dummy-pubkey:{seed}:{kind}:{index}".encode()
    ).hexdigest()


def _fake_email(seed: int, kind: str, index: int) -> str:
    # RFC 2606 reserved domain: never a real mailbox
    return f"SYNTHETIC_DUMMY_{kind}_{seed}_{index}@dummy.example.invalid"


def _parse_seed(value: Any) -> int:
    if value is None or value == "":
        return 42
    if isinstance(value, bool):
        raise ApiError(400, "invalid_seed", "seed must be an integer.")
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError as exc:
            raise ApiError(400, "invalid_seed", "seed must be an integer.") from exc
    if not isinstance(value, int):
        raise ApiError(400, "invalid_seed", "seed must be an integer.")
    if abs(value) > 2**31:
        raise ApiError(400, "invalid_seed", "seed is out of range.")
    return int(value)


SANDBOX_SCHEMA_SUMMARY: dict[str, Any] = {
    "tables": {
        "members": {"columns": ["id", "name", "email", "pubkey", "tier", "state"]},
        "passes": {"columns": ["id", "member_id", "tier", "state", "expires_at"]},
        "events": {"columns": ["id", "title", "starts_at", "location"]},
        "messages": {"columns": ["id", "channel", "author_pubkey", "content", "created_at"]},
        "audit_log": {
            "columns": ["id", "timestamp", "agent_id", "action", "decision", "rule_id"]
        },
    },
    "note": "Schema shapes only; no row-level records.",
}


def _synthetic_dataset(dataset: str, seed: int, store: Store) -> dict[str, Any]:
    """Build strictly synthetic data. Never reads the Belfry register."""
    if dataset == "chat_messages":
        return {
            "records": [
                {
                    "id": f"SYNTHETIC_DUMMY_msg_{seed}_{i}",
                    "channel": "SYNTHETIC_DUMMY_channel",
                    "author_pubkey": _fake_pubkey(seed, "chat", i),
                    "author_name": f"SYNTHETIC_DUMMY_Author {i}",
                    "content": f"SYNTHETIC_DUMMY_chat_message_{seed}_{i}",
                    "created_at": f"2026-01-01T00:00:0{i}Z",
                }
                for i in range(1, 4)
            ],
            "note": "Synthetic dummy data only; no real messages.",
        }
    if dataset == "public_profiles":
        return {
            "records": [
                {
                    "id": f"SYNTHETIC_DUMMY_profile_{seed}_{i}",
                    "name": f"SYNTHETIC_DUMMY_Profile {i}",
                    "email": _fake_email(seed, "profile", i),
                    "pubkey": _fake_pubkey(seed, "profile", i),
                    "about": f"SYNTHETIC_DUMMY_profile_bio_{i}",
                }
                for i in range(1, 4)
            ],
            "note": "Synthetic dummy data only; no real profiles.",
        }
    if dataset == "events":
        return {
            "records": [
                {
                    "id": f"SYNTHETIC_DUMMY_event_{seed}_{i}",
                    "title": f"SYNTHETIC_DUMMY_Event {i}",
                    "description": f"SYNTHETIC_DUMMY_event_description_{i}",
                    "location": "SYNTHETIC_DUMMY_Location",
                    "organizer_pubkey": _fake_pubkey(seed, "event", i),
                    "starts_at": f"2026-02-0{i}T10:00:00Z",
                }
                for i in range(1, 4)
            ],
            "note": "Synthetic dummy data only; no real events.",
        }
    if dataset == "members_dummy":
        return {
            "records": [
                {
                    "id": f"SYNTHETIC_DUMMY_member_{seed}_{i}",
                    "name": f"SYNTHETIC_DUMMY_Member {i}",
                    "email": _fake_email(seed, "member", i),
                    "pubkey": _fake_pubkey(seed, "member", i),
                    "tier": "SYNTHETIC_DUMMY_tier",
                    "state": "SYNTHETIC_DUMMY_state",
                }
                for i in range(1, 4)
            ],
            "note": "Synthetic dummy members only; no real member data.",
        }
    if dataset == "passes_dummy":
        return {
            "records": [
                {
                    "id": f"SYNTHETIC_DUMMY_pass_{seed}_{i}",
                    "member_id": f"SYNTHETIC_DUMMY_member_{seed}_{i}",
                    "member_name": f"SYNTHETIC_DUMMY_Member {i}",
                    "email": _fake_email(seed, "pass", i),
                    "pubkey": _fake_pubkey(seed, "pass", i),
                    "tier": "SYNTHETIC_DUMMY_tier",
                    "state": "active",
                }
                for i in range(1, 4)
            ],
            "note": "Synthetic dummy passes only; no real pass data.",
        }
    if dataset == "env_template":
        return {
            "variables": {
                "SYNTHETIC_DUMMY_ODOO_URL": "https://synthetic.example.invalid/odoo",
                "SYNTHETIC_DUMMY_SIGNER_URL": "https://synthetic.example.invalid/signer",
                "SYNTHETIC_DUMMY_SIGNER_TOKEN": "SYNTHETIC_DUMMY_token_placeholder",
                "SYNTHETIC_DUMMY_SECRET": "SYNTHETIC_DUMMY_secret_placeholder",
            },
            "note": "SYNTHETIC_DUMMY placeholders only; never real secrets.",
        }
    if dataset == "audit_aggregates":
        return {
            "counts": store.counts(),
            "audit_counts": store.audit_counts(),
            "note": "Aggregate counts only; no row-level records.",
        }
    if dataset == "schema_summary":
        return {
            "tables": dict(SANDBOX_SCHEMA_SUMMARY["tables"]),
            "note": SANDBOX_SCHEMA_SUMMARY["note"],
        }
    raise ApiError(400, "invalid_dataset", f"Unknown dataset: {dataset}.")


def _register_pii_values(register_source: Any) -> set[str]:
    """Real emails, names and keys found in the Belfry SQLite register."""
    conn: sqlite3.Connection | None = None
    close = False
    if isinstance(register_source, sqlite3.Connection):
        conn = register_source
    else:
        db = getattr(register_source, "_db", None)
        if isinstance(db, sqlite3.Connection):
            conn = db
        elif register_source is not None:
            path = getattr(register_source, "path", register_source)
            try:
                conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            except sqlite3.Error:
                try:
                    conn = sqlite3.connect(str(path))
                except sqlite3.Error:
                    conn = None
            close = True
    if conn is None:
        return set()
    rows: list[tuple[Any, Any]] = []
    try:
        rows = conn.execute("SELECT model, data FROM records").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        if close:
            conn.close()
    values: set[str] = set()
    for model, raw in rows:
        try:
            record = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        fields: tuple[str, ...] = ()
        if model == "res.partner":
            fields = ("email", "name", "belfry_npub")
        elif model == "belfry.pass":
            fields = ("keycast_pubkey", "own_pubkey", "npub")
        for field in fields:
            value = record.get(field)
            if isinstance(value, str) and len(value.strip()) >= 3:
                values.add(value.strip())
    return values


def assert_no_real_pii_leak(payload: Any, register_conn: Any) -> bool:
    """Raise if any real register e-mail, name or key appears in PAYLOAD.

    ``register_conn`` may be an open ``sqlite3.Connection`` to ``register.sqlite``, the
    register instance itself, or its path.
    """
    serialized = json.dumps(payload, sort_keys=True, default=str).lower()
    leaks = [
        value
        for value in sorted(_register_pii_values(register_conn))
        if value.lower() in serialized
    ]
    if leaks:
        raise AssertionError(
            f"Synthetic sandbox payload leaked real register PII: {leaks[:5]}"
        )
    return True


def _sandbox_audit(
    store: Store,
    caller: dict[str, Any],
    rec: dict[str, Any] | None,
    *,
    target: str,
    decision: str,
    rule_id: str,
    reason: str,
) -> str:
    role = rec["role"] if rec else ""
    return store.append_audit(
        {
            "agent_id": rec["agent_id"] if rec else "",
            "pubkey": rec["pubkey"] if rec else (caller.get("pubkey") or ""),
            "role": role,
            "action": "sandbox_data",
            "target": target,
            "decision": decision,
            "reason": reason,
            "rule_id": rule_id,
            "matched_role": role,
            "source": "bridge",
        }
    )


def _caller_owns_agent(
    svc: Services, caller: dict[str, Any], rec: dict[str, Any]
) -> bool:
    if caller["kind"] == "dev" or caller.get("admin"):
        return True
    caller_pubkey = (caller.get("pubkey") or "").lower()
    if caller_pubkey:
        if (rec.get("owner_pubkey") or "").lower() == caller_pubkey:
            return True
        owner_pub, _active = owner_of(svc, rec["pubkey"])
        if owner_pub and owner_pub.lower() == caller_pubkey:
            return True
    caller_email = (caller.get("email") or "").strip().lower()
    if caller_email:
        row = _agent_pass_row(svc, rec["pubkey"])
        if row is not None:
            owner_id = core.m2o_id(row.get("agent_owner"))
            if owner_id:
                try:
                    partner = svc.odoo.read_one("res.partner", int(owner_id), ["email"]) or {}
                except Exception:  # noqa: BLE001
                    partner = {}
                if (partner.get("email") or "").strip().lower() == caller_email:
                    return True
    return False


def _caller_visibility(
    svc: Services, store: Store, caller: dict[str, Any]
) -> tuple[set[str], set[str]] | None:
    """Scoped visibility for a restricted member caller, or ``None`` for full visibility.

    Admins/stewards and the loopback dev caller have full visibility. A plain member sees
    only agents they own (their agent ids and pubkeys). Agent callers are already scoped
    to themselves by the endpoints that serve them.
    """
    if caller["kind"] in ("agent", "dev") or caller.get("admin"):
        return None
    agent_ids: set[str] = set()
    pubkeys: set[str] = set()
    for rec in store.list_agents():
        if _caller_owns_agent(svc, caller, rec):
            agent_ids.add(rec["agent_id"])
            pubkeys.add(str(rec["pubkey"]).lower())
    return agent_ids, pubkeys


def _sandbox_data(
    svc: Services,
    request: Request,
    raw: bytes,
    *,
    query: dict[str, str] | None = None,
    single_dataset: str | None = None,
) -> dict[str, Any]:
    is_get = single_dataset is not None
    data = {} if is_get else _json_body(raw)
    caller = _authenticate(svc, request, raw if not is_get else b"")
    store = store_for(svc)
    q = query or {}

    raw_agent_pubkey = q.get("agent_pubkey") if is_get else data.get("agent_pubkey")
    requested_pubkey = _parse_pubkey(raw_agent_pubkey, "agent_pubkey")

    rec: dict[str, Any] | None = None
    if caller["kind"] == "agent":
        if requested_pubkey and requested_pubkey != caller["pubkey"]:
            raise ApiError(
                403,
                "identity.pubkey_mismatch",
                "The signed key does not match agent_pubkey.",
            )
        rec = store.agent_by_pubkey(caller["pubkey"])
        if rec is None:
            _sandbox_audit(
                store,
                caller,
                None,
                target="*",
                decision="deny",
                rule_id="identity.unknown_agent",
                reason="This agent is not registered with the guardrail.",
            )
            raise ApiError(
                403, "identity.unknown_agent", "This agent is not registered with the guardrail."
            )
        _rec, denial = identity_for(svc, store, rec["agent_id"], rec["pubkey"])
        if denial:
            _sandbox_audit(
                store,
                caller,
                rec,
                target="*",
                decision="deny",
                rule_id=denial[0],
                reason=denial[1],
            )
            raise ApiError(403, denial[0], denial[1])
    elif requested_pubkey:
        rec = store.agent_by_pubkey(requested_pubkey)
        if rec is None:
            _sandbox_audit(
                store,
                caller,
                None,
                target="*",
                decision="deny",
                rule_id="identity.unknown_agent",
                reason="This agent is not registered with the guardrail.",
            )
            raise ApiError(
                403, "identity.unknown_agent", "This agent is not registered with the guardrail."
            )
        _rec, denial = identity_for(svc, store, rec["agent_id"], rec["pubkey"])
        if denial:
            _sandbox_audit(
                store,
                caller,
                rec,
                target="*",
                decision="deny",
                rule_id=denial[0],
                reason=denial[1],
            )
            raise ApiError(403, denial[0], denial[1])
        if not _caller_owns_agent(svc, caller, rec):
            _sandbox_audit(
                store,
                caller,
                rec,
                target="*",
                decision="deny",
                rule_id="sandbox.not_owner",
                reason="Only the agent's owner or a steward may request sandbox data for it.",
            )
            raise ApiError(
                403,
                "not_owner",
                "Only the agent's owner or a steward may request sandbox data for it.",
            )

    if rec is not None:
        role = rec["role"]
        effective_tier = _effective_data_tier(store, rec)
        role_datasets = _role_datasets(store, rec)
    else:
        role = "human_default"
        effective_tier = "anonymized_aggregates"
        role_datasets = list(AGGREGATE_DATASETS)

    tier = effective_tier
    raw_tier = data.get("data_tier")
    if raw_tier is not None and raw_tier != "":
        if not isinstance(raw_tier, str):
            raise ApiError(400, "invalid_data_tier", "data_tier must be a string.")
        wanted = raw_tier.strip().lower()
        if wanted == "real":
            _sandbox_audit(
                store,
                caller,
                rec,
                target="data_tier:real",
                decision="deny",
                rule_id="sandbox.real_data_denied",
                reason="Real personal data is never served; real PII requires steward JIT.",
            )
            raise ApiError(
                403,
                "real_data_denied",
                "Real personal data is never served; use synthetic or anonymized data.",
            )
        if wanted not in DATA_TIERS:
            raise ApiError(
                400, "invalid_data_tier", f"data_tier must be one of: {', '.join(DATA_TIERS)}."
            )
        if wanted != effective_tier:
            narrower = (
                effective_tier == "synthetic_only" and wanted == "anonymized_aggregates"
            )
            if not narrower:
                _sandbox_audit(
                    store,
                    caller,
                    rec,
                    target=f"data_tier:{wanted}",
                    decision="deny",
                    rule_id="sandbox.tier_denied",
                    reason=f"Role {role} is scoped to data_tier {effective_tier}.",
                )
                raise ApiError(
                    403,
                    "sandbox.tier_denied",
                    f"Role {role} is scoped to data_tier {effective_tier}.",
                )
        tier = wanted

    if tier == "anonymized_aggregates":
        allowed = [d for d in role_datasets if d in AGGREGATE_DATASETS]
    else:
        allowed = [d for d in role_datasets if d in KNOWN_SANDBOX_DATASETS]

    if is_get:
        requested_datasets: list[str] = [single_dataset]  # type: ignore[list-item]
    else:
        raw_datasets = data.get("datasets")
        if raw_datasets is None:
            requested_datasets = list(allowed)
        elif isinstance(raw_datasets, list) and all(isinstance(d, str) for d in raw_datasets):
            requested_datasets = list(raw_datasets)
        else:
            raise ApiError(400, "invalid_datasets", "datasets must be a list of strings.")

    for dataset in requested_datasets:
        if dataset not in KNOWN_SANDBOX_DATASETS:
            raise ApiError(400, "invalid_dataset", f"Unknown dataset: {dataset}.")
    selected = list(dict.fromkeys(requested_datasets))
    for dataset in selected:
        if dataset not in allowed:
            _sandbox_audit(
                store,
                caller,
                rec,
                target=dataset,
                decision="deny",
                rule_id="sandbox.dataset_denied",
                reason=(
                    f"Dataset '{dataset}' is not allowed for role {role} at tier {tier}."
                ),
            )
            raise ApiError(
                403,
                "sandbox.dataset_denied",
                f"Dataset '{dataset}' is not allowed for role {role} at tier {tier}.",
            )

    seed = _parse_seed(q.get("seed") if is_get else data.get("seed"))
    payload = {
        "gdpr_synthetic": True,
        "data_tier": tier,
        "scoped_for_role": role,
        "datasets": selected,
        "seed": seed,
        "generated_at": _iso(),
        "data": {dataset: _synthetic_dataset(dataset, seed, store) for dataset in selected},
    }
    _sandbox_audit(
        store,
        caller,
        rec,
        target=",".join(selected) or "*",
        decision="allow",
        rule_id=f"sandbox.{tier}.allow",
        reason=f"Served synthetic sandbox datasets {', '.join(selected) or '(none)'}.",
    )
    return payload


# ── CORS ────────────────────────────────────────────────────────────────────────────────────
def _allowed_origins(svc: Services | None = None) -> set[str]:
    origins = {"http://127.0.0.1:5173", "http://localhost:5173"}
    for raw in (os.environ.get("GUARDRAIL_ALLOWED_ORIGINS", ""),):
        origins.update(o.strip().rstrip("/") for o in raw.split(",") if o.strip())
    if svc is not None:
        settings = svc.settings
        origins.update(
            o.strip().rstrip("/")
            for o in (getattr(settings, "api_cors_origins", "") or "").split(",")
            if o.strip()
        )
    return origins


def _cors_headers(origin: str) -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": (
            "Authorization, Content-Type, X-Belfry-Dev-Member, X-Thread-Key"
        ),
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }


# ── routes ──────────────────────────────────────────────────────────────────────────────────
router = APIRouter()


def _svc(request: Request) -> Services:
    return request.app.state.services


@router.get("/status")
async def guardrail_status(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)

    def work() -> dict[str, Any]:
        caller = _authenticate(svc, request, b"")
        _require_human(caller)
        return _status(svc)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.get("/me")
async def guardrail_me(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)
    result = await run_in_threadpool(_me, svc, request)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/owners/{pubkey}")
async def guardrail_owner_active(pubkey: str, request: Request) -> JSONResponse:
    """Whether an agent's owning key still holds an active member pass. Bearer-authenticated
    for the guardrail service; disabled (503) unless GUARDRAIL_OWNER_CHECK_TOKEN is configured
    so it never leaks member existence publicly."""
    svc = _svc(request)
    await _validate_optional_body(request)
    configured = str(getattr(svc.settings, "guardrail_owner_check_token", "") or "").strip()
    if not configured:
        return _err(503, "disabled", "Owner check endpoint is not configured.")
    authorization = request.headers.get("authorization")
    if not authorization:
        return _err(401, "unauthorized", "Authorization: Bearer token required.")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or any(ch.isspace() for ch in token):
        return _err(401, "unauthorized", "Authorization must be a Bearer token.")
    if not hmac.compare_digest(token, configured):
        return _err(403, "forbidden", "The bearer token is not valid.")
    try:
        clean = _parse_pubkey(pubkey, "pubkey", required=True)
    except ApiError as exc:
        return _err(exc.status, exc.error, exc.detail)
    assert clean is not None
    try:
        rows = await run_in_threadpool(
            svc.odoo.search_read,
            "belfry.pass",
            [["keycast_pubkey", "=", clean], ["state", "=", "active"]],
            core.pass_fields(svc, "tier"),
        )
    except Exception as exc:  # noqa: BLE001 — never fail open
        log.warning("guardrail: owner check lookup failed for %s…: %s", clean[:8], exc)
        return _err(503, "unavailable", "Could not check membership right now.")
    member_rows = [r for r in rows if r.get("tier") not in ("guest", "agent")]
    return JSONResponse(
        {"pubkey": clean, "active": bool(member_rows)},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/agents")
async def guardrail_agents(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)

    def work() -> dict[str, Any]:
        caller = _authenticate(svc, request, b"")
        _require_human(caller)
        active = _parse_bool(request.query_params.get("active"), "active")
        return _list_agents(svc, active, caller)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.put("/agents/{pubkey}/role")
async def guardrail_put_role(pubkey: str, request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)

    def work() -> dict[str, Any]:
        caller = _authenticate(svc, request, raw)
        _require_human(caller, admin=True)
        data = _json_body(raw)
        return _put_role(svc, pubkey, data)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.delete("/agents/{pubkey}")
async def guardrail_delete_agent(pubkey: str, request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)

    def work() -> dict[str, Any]:
        caller = _authenticate(svc, request, raw)
        _require_human(caller, admin=True)
        return _delete_agent(svc, pubkey)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.post("/check")
async def guardrail_check(request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)
    result = await run_in_threadpool(_check, svc, request, raw)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/jit")
async def guardrail_list_jit(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)
    query = dict(request.query_params)

    def work() -> dict[str, Any]:
        return _list_jit(svc, request, query)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.post("/jit")
async def guardrail_create_jit(request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)
    result = await run_in_threadpool(_create_jit, svc, request, raw)
    return JSONResponse(result, status_code=201, headers={"Cache-Control": "no-store"})


@router.post("/jit/{jid}/decide")
async def guardrail_decide_jit(jid: str, request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)
    result = await run_in_threadpool(_decide_jit, svc, request, raw, jid)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/handoffs")
async def guardrail_list_handoffs(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)
    query = dict(request.query_params)

    def work() -> dict[str, Any]:
        return _list_handoffs(svc, request, query)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.post("/handoffs")
async def guardrail_create_handoff(request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)
    result = await run_in_threadpool(_create_handoff, svc, request, raw)
    return JSONResponse(result, status_code=201, headers={"Cache-Control": "no-store"})


@router.get("/audit")
async def guardrail_list_audit(request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)
    query = dict(request.query_params)

    def work() -> dict[str, Any]:
        return _list_audit(svc, request, query)

    return JSONResponse(await run_in_threadpool(work), headers={"Cache-Control": "no-store"})


@router.post("/sandbox-data")
async def guardrail_sandbox_data(request: Request) -> JSONResponse:
    svc = _svc(request)
    raw = await _read_body(request)
    result = await run_in_threadpool(_sandbox_data, svc, request, raw)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/sandbox-data/{dataset}")
async def guardrail_sandbox_data_get(dataset: str, request: Request) -> JSONResponse:
    svc = _svc(request)
    await _validate_optional_body(request)
    query = dict(request.query_params)
    result = await run_in_threadpool(
        _sandbox_data, svc, request, b"", query=query, single_dataset=dataset
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


def register(app: FastAPI) -> None:
    """Mount the guardrail API under /api/v1/guardrail and /api/guardrail (create_app)."""
    app.include_router(router, prefix=PREFIX_V1)
    app.include_router(router, prefix=PREFIX_SHORT)

    async def api_error(_request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, ApiError):
            return _err(exc.status, exc.error, exc.detail)
        return _err(500, "internal", "Internal Server Error")

    app.add_exception_handler(ApiError, api_error)

    @app.middleware("http")
    async def guardrail_cors(request: Request, call_next):
        path = request.url.path
        if not (path.startswith(PREFIX_V1 + "/") or path.startswith(PREFIX_SHORT + "/")):
            return await call_next(request)
        origin = request.headers.get("origin")
        svc = getattr(request.app.state, "services", None)
        allowed = bool(origin) and origin.rstrip("/") in _allowed_origins(svc)
        if request.method == "OPTIONS" and request.headers.get("access-control-request-method"):
            if not allowed:
                return Response(status_code=403)
            return Response(status_code=204, headers=_cors_headers(origin or ""))
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                too_big = int(content_length) > MAX_BODY_BYTES
            except ValueError:
                too_big = False
            if too_big:
                response = _err(
                    413, "payload_too_large", "The request body is larger than 256 KB."
                )
                if allowed and origin:
                    response.headers.update(_cors_headers(origin))
                return response
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 — malformed input is a 400, not a 500
            if _is_malformed_request_error(exc):
                response = _err(400, "invalid_request", "The request is malformed.")
            else:
                raise
        if allowed and origin:
            had = [v.strip() for v in response.headers.get("vary", "").split(",") if v.strip()]
            response.headers.update(_cors_headers(origin))
            if had:
                response.headers["Vary"] = ", ".join(dict.fromkeys(had + ["Origin"]))
        return response

    @app.on_event("startup")
    async def guardrail_startup() -> None:
        svc = getattr(app.state, "services", None)
        if svc is not None:
            try:
                await run_in_threadpool(store_for, svc)
            except Exception as exc:  # noqa: BLE001 — first request retries
                log.warning("guardrail: store not opened at startup: %s", exc)
