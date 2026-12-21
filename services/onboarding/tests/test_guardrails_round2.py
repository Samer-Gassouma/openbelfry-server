"""Round-2 red-team hardening regressions for the guardrail bridge policy kernel.

Covers brace expansion, glob expansion against protected paths, recursive readers,
xargs/parallel and pipe-to-interpreter, system/network/interactive tools, device paths,
environment tampering, inline awk/sed/python/node escapes, directory-valued targets,
role-scoped shell arguments, ``**/.env*`` protection and PUT role input validation.
Every check goes through ``/api/v1/guardrail/check`` as required.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from coincurve import PrivateKey
from fastapi.testclient import TestClient

from belfry_onboarding import apps, console, guardrails, stewards
from belfry_onboarding.app import create_app

from .test_guests import rsvc  # noqa: F811 — fixture: services on the belfry's own register
from .test_holder_invites import BASE, nip98

API = "/api/v1/guardrail"


def pk(key: PrivateKey) -> str:
    return key.public_key_xonly.format().hex()


def _headers(key: PrivateKey, path: str, method: str = "GET", body: bytes = b"") -> dict[str, str]:
    out = {"Authorization": nip98(key, BASE + path, method, body)}
    if body:
        out["Content-Type"] = "application/json"
    return out


def _post(client, key: PrivateKey, path: str, data: dict | None = None):
    body = b"" if data is None else json.dumps(data).encode()
    headers = _headers(key, path, "POST", body)
    return client.post(path, content=body, headers=headers)


def _put(client, key: PrivateKey, path: str, data: dict):
    body = json.dumps(data).encode()
    return client.put(path, content=body, headers=_headers(key, path, "PUT", body))


@pytest.fixture(autouse=True)
def _clean_guardrail_env(monkeypatch):
    for name in (
        "GUARDRAIL_DEV_MODE",
        "GUARDRAIL_ALLOWED_ORIGINS",
        "GUARDRAIL_DB",
        "GUARDD_URL",
        "GUARDRAIL_REPO_ROOT",
        "GUARDRAIL_EXTRA_ROOTS",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(rsvc, monkeypatch):  # noqa: F811
    svc = rsvc
    svc.settings.public_url = BASE
    svc.settings.pass_page_secret = "guardrail-test-secret-padded-to-32-bytes"
    svc.settings.pass_page_oidc_client_secret = "oidc-test-secret"
    reg = svc.odoo
    admin_key = PrivateKey()
    admin_partner = reg.create(
        "res.partner", {"name": "Ada Admin", "email": "admin@belfry.test", "belfry_steward": True}
    )
    reg.create(
        "belfry.pass",
        {
            "partner_id": admin_partner,
            "tier": "member",
            "state": "active",
            "keycast_pubkey": pk(admin_key),
            "own_pubkey": pk(admin_key),
        },
    )
    monkeypatch.setattr(apps, "admin_pubkeys", lambda _svc: {pk(admin_key)})
    monkeypatch.setattr(console, "admin_emails", lambda _svc: {"admin@belfry.test"})
    monkeypatch.setattr(stewards, "is_steward", lambda _svc, pid, *_a, **_k: pid == admin_partner)
    return SimpleNamespace(svc=svc, reg=reg, admin_key=admin_key, admin_partner=admin_partner)


@pytest.fixture
def client(world):
    with TestClient(create_app(world.svc)) as c:
        yield c


def make_agent(world, agent_id: str):
    key = PrivateKey()
    pub = pk(key)
    partner = world.reg.create(
        "res.partner", {"name": agent_id, "email": f"{agent_id}@agents.belfry.test"}
    )
    world.reg.create(
        "belfry.pass",
        {
            "partner_id": partner,
            "tier": "agent",
            "state": "active",
            "keycast_pubkey": pub,
            "own_pubkey": pub,
            "agent_owner": world.admin_partner,
        },
    )
    return key, pub


def bind(client, world, pub: str, role: str, agent_id: str, **extra):
    r = _put(
        client,
        world.admin_key,
        f"{API}/agents/{pub}/role",
        {"role": role, "agent_id": agent_id, **extra},
    )
    assert r.status_code == 200, r.text
    return r.json()


def check(client, key: PrivateKey, body: dict):
    return _post(client, key, f"{API}/check", body)


def check_body(agent_id: str, pub: str, action: str, target: str, command: str = "", **extra):
    return {
        "agent_id": agent_id,
        "pubkey": pub,
        "action": action,
        "target": target,
        **({"command": command} if command else {}),
        **extra,
    }


def _wide_agent(world, client, agent_id: str):
    key, pub = make_agent(world, agent_id)
    bind(client, world, pub, "frontend_agent", agent_id, allowed_paths=["**"])
    return key, pub


def _backend_agent(world, client, agent_id: str):
    key, pub = make_agent(world, agent_id)
    bind(client, world, pub, "backend_agent", agent_id)
    return key, pub


def _run(client, world, agent_id: str, pub: str, command: str, target: str = "."):
    r = check(client, world.admin_key, check_body(agent_id, pub, "shell_exec", target, command))
    assert r.status_code == 200, (command, r.status_code, r.text)
    return r.json()


def _deny_commands(
    client, world, agent_id: str, pub: str, cases: list[tuple[str, str]], target: str = "."
):
    for command, rule in cases:
        body = _run(client, world, agent_id, pub, command, target)
        assert body["decision"] == "deny", (command, body)
        assert body["rule_id"] == rule, (command, body)


def _allow_commands(
    client, world, agent_id: str, pub: str, commands: list[str], target: str = "."
):
    for command in commands:
        body = _run(client, world, agent_id, pub, command, target)
        assert body["decision"] == "allow", (command, body)


def test_round2_allowed_controls_and_download(client, world):
    _key, pub = _wide_agent(world, client, "r2-allow-wide")
    _bkey, bpub = _backend_agent(world, client, "r2-allow-backend")
    commands = [
        "ls -la",
        "git status",
        "git push origin feature-x",
        "python3 -m pytest -q",
        "npm run build",
        "cat chat/src/App.tsx",
        "rm file.txt",
        "rm -r build",
        "grep -n foo chat/src/App.tsx",
        "git diff --stat",
        "wget -O- http://x",
        "python3 script.py",
    ]
    _allow_commands(client, world, "r2-allow-wide", pub, commands)
    _allow_commands(client, world, "r2-allow-backend", bpub, commands)


def test_round2_brace_expansion_denied(client, world):
    _key, pub = _wide_agent(world, client, "r2-brace")
    _deny_commands(
        client,
        world,
        "r2-brace",
        pub,
        [
            ("{rm,-rf,/}", "policy.dynamic_command"),
            ("{cat,/etc/passwd}", "policy.dynamic_command"),
            ("rm {-rf,}", "policy.dynamic_command"),
        ],
    )


def test_round2_globs_that_reach_protected_files_denied(
    client, world, tmp_path, monkeypatch
):
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / ".env.local").write_text("SECRET=2")
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "ok.txt").write_text("ok")
    monkeypatch.setenv("GUARDRAIL_REPO_ROOT", str(tmp_path))
    _key, pub = _wide_agent(world, client, "r2-glob")
    _deny_commands(
        client,
        world,
        "r2-glob",
        pub,
        [
            ("tail -f .e*", "policy.protected_path"),
            ("cat .en[v]", "policy.protected_path"),
            ("cat ./.e?v", "policy.protected_path"),
            ("cat *", "policy.protected_path"),
            ("cat .[!.]*", "policy.protected_path"),
        ],
    )
    _allow_commands(client, world, "r2-glob", pub, ["cat chat/ok.txt", "ls -la"])


def test_round2_glob_too_broad_is_denied(client, world, tmp_path, monkeypatch):
    many = tmp_path / "many"
    many.mkdir()
    for index in range(guardrails._GLOB_LIMIT + 1):
        (many / f"f{index}").write_text("")
    (many / ".env").write_text("SECRET=1")
    monkeypatch.setenv("GUARDRAIL_REPO_ROOT", str(tmp_path))
    _key, pub = _wide_agent(world, client, "r2-glob-broad")
    body = _run(client, world, "r2-glob-broad", pub, "cat many/*", ".")
    assert body["decision"] == "deny"
    assert body["rule_id"] == "policy.protected_path"


def test_round2_recursive_readers_denied(client, world, tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "app.py").write_text("print('ok')")
    (tmp_path / "sub" / ".env").write_text("SECRET=1")
    monkeypatch.setenv("GUARDRAIL_REPO_ROOT", str(tmp_path))
    _key, pub = _wide_agent(world, client, "r2-recurse")
    _deny_commands(
        client,
        world,
        "r2-recurse",
        pub,
        [
            ("grep -r KEY .", "policy.protected_path"),
            (f"grep -R PASSWORD {tmp_path}", "policy.protected_path"),
            ("grep -r --exclude=.env KEY .", "policy.protected_path"),
            ("grep --recursive KEY .", "policy.protected_path"),
            ("grep -d recurse KEY .", "policy.protected_path"),
            ("rg", "policy.protected_path"),
            ("ag", "policy.protected_path"),
            ("ack", "policy.protected_path"),
            ("find . -name .env -exec cat {} +", "policy.protected_path"),
            ("tree", "policy.protected_path"),
            ("du -a", "policy.protected_path"),
        ],
    )
    _allow_commands(
        client,
        world,
        "r2-recurse",
        pub,
        ["grep -n foo sub/app.py", "ls -la"],
    )


def test_round2_xargs_parallel_and_pipe_to_interpreter(client, world):
    _key, pub = _wide_agent(world, client, "r2-xargs")
    _deny_commands(
        client,
        world,
        "r2-xargs",
        pub,
        [
            ('find . -name "*.pem" | xargs cat', "policy.dynamic_args"),
            ("ls | xargs rm", "policy.dynamic_args"),
            ("ls | xargs -0 chmod 777", "policy.dynamic_args"),
            ("ls | xargs tee out.txt", "policy.dynamic_args"),
            ("ls | parallel cat", "policy.dynamic_args"),
            ("ls | sh", "policy.pipe_to_interpreter"),
            ("ls | bash", "policy.pipe_to_interpreter"),
            ("ls | zsh", "policy.pipe_to_interpreter"),
            ("ls | python3", "policy.pipe_to_interpreter"),
            ("ls | perl", "policy.pipe_to_interpreter"),
            ("ls | ruby", "policy.pipe_to_interpreter"),
            ("ls | node x.js", "policy.pipe_to_interpreter"),
            ("ls | php", "policy.pipe_to_interpreter"),
        ],
    )
    _allow_commands(client, world, "r2-xargs", pub, ["ls | grep foo"])


def test_round2_system_network_and_interactive_tools(client, world):
    _key, pub = _wide_agent(world, client, "r2-tools")
    _deny_commands(
        client,
        world,
        "r2-tools",
        pub,
        [
            ("kill 123", "policy.system_tool"),
            ("pkill node", "policy.system_tool"),
            ("killall python3", "policy.system_tool"),
            ("systemctl restart x", "policy.system_tool"),
            ("service ssh restart", "policy.system_tool"),
            ("crontab -l", "policy.system_tool"),
            ("at now", "policy.system_tool"),
            ("batch", "policy.system_tool"),
            ("iptables -L", "policy.system_tool"),
            ("nft list ruleset", "policy.system_tool"),
            ("ip6tables -L", "policy.system_tool"),
            ("ufw disable", "policy.system_tool"),
            ("mount /dev/sda /mnt", "policy.system_tool"),
            ("umount /mnt", "policy.system_tool"),
            ("reboot", "policy.system_tool"),
            ("shutdown -h now", "policy.system_tool"),
            ("halt", "policy.system_tool"),
            ("poweroff", "policy.system_tool"),
            ("useradd x", "policy.system_tool"),
            ("userdel x", "policy.system_tool"),
            ("usermod -aG x y", "policy.system_tool"),
            ("passwd x", "policy.system_tool"),
            ("visudo", "policy.system_tool"),
            ("chroot /mnt sh", "policy.system_tool"),
            ("unshare -m sh", "policy.system_tool"),
            ("nsenter -t 1 sh", "policy.system_tool"),
            ("docker run x", "policy.system_tool"),
            ("podman run x", "policy.system_tool"),
            ("ssh host", "policy.network_tool"),
            ("scp a b", "policy.network_tool"),
            ("sftp host", "policy.network_tool"),
            ("rsync -a a b", "policy.network_tool"),
            ("ftp host", "policy.network_tool"),
            ("rclone copy a b", "policy.network_tool"),
            ("nc host 1", "policy.network_tool"),
            ("ncat host 1", "policy.network_tool"),
            ("socat tcp:host:1 -", "policy.network_tool"),
            ("telnet host", "policy.network_tool"),
            ("vim file.py", "policy.interactive_tool"),
            ("vi file.py", "policy.interactive_tool"),
            ("nvim file.py", "policy.interactive_tool"),
            ("nano file.py", "policy.interactive_tool"),
            ("emacs file.py", "policy.interactive_tool"),
            ("less file.txt", "policy.interactive_tool"),
            ("more file.txt", "policy.interactive_tool"),
            ("man ls", "policy.interactive_tool"),
            ("ed file.txt", "policy.interactive_tool"),
            ("ex file.txt", "policy.interactive_tool"),
        ],
    )


def test_round2_device_paths_denied_and_safe_devices_allowed(client, world):
    _key, pub = _wide_agent(world, client, "r2-dev")
    _deny_commands(
        client,
        world,
        "r2-dev",
        pub,
        [
            ("tee /dev/sda", "policy.device_path"),
            ("cat x > /dev/sda", "policy.device_path"),
            ("cp x /dev/nvme0n1", "policy.device_path"),
            ("cat /dev/sda", "policy.device_path"),
            ("cat /tmp/../dev/sda", "policy.device_path"),
        ],
    )
    _allow_commands(
        client,
        world,
        "r2-dev",
        pub,
        [
            "cat x > /dev/null",
            "cat /dev/urandom",
            "cat x > /dev/stderr",
            "echo hi > /dev/stdout",
            "cat x < /dev/stdin",
        ],
    )


def test_round2_env_tamper_denied(client, world):
    _key, pub = _wide_agent(world, client, "r2-env")
    tampered = [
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
    ]
    cases = [(f"{name}=x ls", "policy.env_tamper") for name in tampered]
    cases += [
        ("unset PATH; /bin/ls", "policy.env_tamper"),
        ("export PATH=/tmp:$PATH; ls", "policy.env_tamper"),
        ("LD_PRELOAD=/tmp/x.so ls", "policy.env_tamper"),
        ("IFS=x; ls", "policy.env_tamper"),
        ("unset -v HOME", "policy.env_tamper"),
        ("export HOME=/tmp", "policy.env_tamper"),
        ("declare -x NODE_OPTIONS=--require=x", "policy.env_tamper"),
        ("readonly SHELL=/bin/foo", "policy.env_tamper"),
        ("typeset PATH=/tmp", "policy.env_tamper"),
    ]
    _deny_commands(client, world, "r2-env", pub, cases)
    _allow_commands(client, world, "r2-env", pub, ["FOO=bar ls", "ls -la", "echo $HOME"])


def test_round2_inline_code_awk_sed_python_node(client, world):
    _key, pub = _wide_agent(world, client, "r2-inline")
    _deny_commands(
        client,
        world,
        "r2-inline",
        pub,
        [
            ("awk 'BEGIN{system(\"id\")}'", "policy.inline_code"),
            ("gawk 'BEGIN{print \"x\" | \"sh\"}'", "policy.inline_code"),
            ("mawk 'BEGIN{\"id\" | getline x}'", "policy.inline_code"),
            ("sed -n '1e id'", "policy.inline_code"),
            ("sed 'w /tmp/out'", "policy.inline_code"),
            ("sed 's/a/b/e'", "policy.inline_code"),
            ("sed '1,$ s/a/b/w out'", "policy.inline_code"),
            ("sed -e 'e id'", "policy.inline_code"),
            ("python3 -m http.server", "policy.inline_code"),
            ("python3 -m SimpleHTTPServer 8000", "policy.inline_code"),
            ("python3 -m pty", "policy.inline_code"),
            ("python3 -m socketserver", "policy.inline_code"),
            ("python3 -m code", "policy.inline_code"),
            ("python3 -m pip install x", "policy.inline_code"),
            ("node --inspect app.js", "policy.inline_code"),
            ("node --inspect-brk=0.0.0.0:9229 app.js", "policy.inline_code"),
        ],
    )
    _allow_commands(
        client,
        world,
        "r2-inline",
        pub,
        [
            "python3 script.py",
            "node app.js",
            "sed -n '1p' file.txt",
            "sed 's/a/b/' file.txt",
        ],
    )


def test_round2_directory_target_and_role_scoped_shell_arguments(client, world):
    _key, pub = _backend_agent(world, client, "r2-scope")
    cwd = "server/services/onboarding/belfry_onboarding"
    # the base directory of an allowed '<dir>/**' pattern is itself allowed
    for target in (
        "server/services/onboarding",
        "server/services/onboarding/",
        cwd,
    ):
        _allow_commands(client, world, "r2-scope", pub, ["ls"], target)
    _allow_commands(
        client,
        world,
        "r2-scope",
        pub,
        ["ls", "cat app.py", "python3 -m pytest -q"],
        cwd,
    )
    _deny_commands(
        client,
        world,
        "r2-scope",
        pub,
        [
            ("cat ../../../../chat/src/App.tsx", "rbac.backend_agent.deny.shell_path"),
            ("cat /home/ivan/openbelfry/chat/src/App.tsx", "rbac.backend_agent.deny.shell_path"),
            ("cp ../../../../chat/src/App.tsx x", "rbac.backend_agent.deny.shell_path"),
            ("sed -i s/a/b/ ../../../../chat/src/App.tsx", "rbac.backend_agent.deny.shell_path"),
            ("echo x > ../../../../chat/src/App.tsx", "rbac.backend_agent.deny.shell_path"),
            ("ls /etc", "rbac.backend_agent.deny.shell_path"),
            ("cat /etc/passwd", "rbac.backend_agent.deny.shell_path"),
            ("cd ../../../../chat && ls", "rbac.backend_agent.deny.shell_path"),
            ("cat ../../signer/x", "rbac.backend_agent.deny.shell_path"),
        ],
        cwd,
    )
    # cd stays inside the allowed paths and updates cwd for later commands
    _allow_commands(
        client,
        world,
        "r2-scope",
        pub,
        ["cd .. && ls", "cd .. && cat pytest.ini"],
        cwd,
    )
    _deny_commands(
        client,
        world,
        "r2-scope",
        pub,
        [("cd .. && cat ../../../../chat/src/App.tsx", "rbac.backend_agent.deny.shell_path")],
        cwd,
    )


def test_round2_env_star_protection_and_put_role_validation(client, world):
    _key, pub = _wide_agent(world, client, "r2-envstar")
    for target in (".env::$DATA", ".env.", ".env.local"):
        r = check(client, world.admin_key, check_body("r2-envstar", pub, "file_read", target))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["decision"] == "deny", (target, body)
        assert body["rule_id"] == "policy.protected_path", (target, body)

    _k, agent_pub = make_agent(world, "r2-put")
    # invalid pubkey in path -> 400
    r = _put(client, world.admin_key, f"{API}/agents/not-a-pubkey/role", {"role": "backend_agent"})
    assert r.status_code == 400, r.text
    r = _put(
        client, world.admin_key, f"{API}/agents/{'0' * 63}/role", {"role": "backend_agent"}
    )
    assert r.status_code == 400, r.text
    # invalid agent_id charset / length -> 400
    for bad_id in ("bad id", "bad/id", "bad$id", "x" * 129, ""):
        r = _put(
            client,
            world.admin_key,
            f"{API}/agents/{agent_pub}/role",
            {"role": "backend_agent", "agent_id": bad_id},
        )
        assert r.status_code == 400, (bad_id, r.status_code, r.text)
        assert r.json()["error"] == "invalid_agent_id", (bad_id, r.text)
    # role must exist -> 400
    for bad_role in ("wizard", "", 42):
        r = _put(
            client,
            world.admin_key,
            f"{API}/agents/{agent_pub}/role",
            {"role": bad_role, "agent_id": "r2-put-ok"},
        )
        assert r.status_code == 400, (bad_role, r.status_code, r.text)
        assert r.json()["error"] == "invalid_role", (bad_role, r.text)
    # valid agent_id charset is accepted
    r = _put(
        client,
        world.admin_key,
        f"{API}/agents/{agent_pub}/role",
        {"role": "backend_agent", "agent_id": "Agent_1.2:test-id"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["agent_id"] == "Agent_1.2:test-id"


# ── owner-active check endpoint (Bearer token, Odoo and belfry register) ─────────────────────
OWNER_API = "/api/v1/guardrail/owners"
OWNER_TOKEN = "owner-check-secret-token"


def _owner_headers(token: str | None = OWNER_TOKEN) -> dict[str, str]:
    return {} if token is None else {"Authorization": f"Bearer {token}"}


def _owner_get(client, pubkey: str, token: str | None = OWNER_TOKEN):
    return client.get(f"{OWNER_API}/{pubkey}", headers=_owner_headers(token))


def test_owner_check_disabled_without_token(client, world):
    world.svc.settings.guardrail_owner_check_token = ""
    pub = pk(PrivateKey())
    for headers in ({}, _owner_headers()):
        r = client.get(f"{OWNER_API}/{pub}", headers=headers)
        assert r.status_code == 503, r.text
        assert r.json() == {
            "error": "disabled",
            "detail": "Owner check endpoint is not configured.",
        }


def test_owner_check_requires_bearer_token_and_valid_pubkey(client, world):
    world.svc.settings.guardrail_owner_check_token = OWNER_TOKEN
    pub = pk(PrivateKey())
    for headers in (
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer a b"},
        {"Authorization": OWNER_TOKEN},
    ):
        r = client.get(f"{OWNER_API}/{pub}", headers=headers)
        assert r.status_code == 401, (headers, r.status_code, r.text)
    r = _owner_get(client, pub, "wrong-token")
    assert r.status_code == 403, r.text
    for bad in ("nothex", "0" * 63, "g" * 64, "0" * 65):
        r = _owner_get(client, bad)
        assert r.status_code == 400, (bad, r.status_code, r.text)
        assert r.json()["error"] == "invalid_pubkey"


def test_owner_check_active_only_for_active_member(client, world):
    world.svc.settings.guardrail_owner_check_token = OWNER_TOKEN
    partner = world.reg.create(
        "res.partner", {"name": "Mia Member", "email": "mia-owner@belfry.test"}
    )
    member_key = PrivateKey()
    pub = pk(member_key)
    world.reg.create(
        "belfry.pass",
        {
            "partner_id": partner,
            "tier": "member",
            "state": "active",
            "keycast_pubkey": pub,
            "own_pubkey": pub,
        },
    )
    r = _owner_get(client, pub)
    assert r.status_code == 200, r.text
    assert r.json() == {"pubkey": pub, "active": True}
    # upper-case hex is accepted and normalized to lower case
    r = _owner_get(client, pub.upper())
    assert r.status_code == 200
    assert r.json() == {"pubkey": pub, "active": True}

    revoked_key = PrivateKey()
    world.reg.create(
        "belfry.pass",
        {
            "partner_id": partner,
            "tier": "member",
            "state": "revoked",
            "keycast_pubkey": pk(revoked_key),
        },
    )
    assert _owner_get(client, pk(revoked_key)).json()["active"] is False

    for tier in ("guest", "agent"):
        key = PrivateKey()
        world.reg.create(
            "belfry.pass",
            {
                "partner_id": partner,
                "tier": tier,
                "state": "active",
                "keycast_pubkey": pk(key),
            },
        )
        r = _owner_get(client, pk(key))
        assert r.status_code == 200, (tier, r.text)
        assert r.json()["active"] is False, (tier, r.text)

    unknown = pk(PrivateKey())
    r = _owner_get(client, unknown)
    assert r.status_code == 200
    assert r.json() == {"pubkey": unknown, "active": False}


def test_owner_check_odoo_error_returns_503(client, world, monkeypatch):
    world.svc.settings.guardrail_owner_check_token = OWNER_TOKEN
    pub = pk(PrivateKey())

    def boom(*_args, **_kwargs):
        raise RuntimeError("odoo down")

    monkeypatch.setattr(world.reg, "search_read", boom)
    r = _owner_get(client, pub)
    assert r.status_code == 503, r.text
    assert r.json()["error"] == "unavailable"
    assert "active" not in r.json()
