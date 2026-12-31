"""Tests for scripts/register_commands.py. Nothing here talks to Discord."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import register_commands as reg  # noqa: E402

EXISTING_OPTIONS = [
    {"type": 4, "name": "amount", "description": "How many", "required": True},
    {"type": 3, "name": "type", "description": "Drink type", "required": True},
]
LOG_COMMAND = {"id": "123", "name": "log", "options": EXISTING_OPTIONS}


def test_commands_url_global_and_guild():
    assert reg.commands_url("app") == "https://discord.com/api/v10/applications/app/commands"
    assert reg.commands_url("app", "g1") == (
        "https://discord.com/api/v10/applications/app/guilds/g1/commands"
    )


def test_with_location_option_appends_and_keeps_existing():
    body = reg.with_location_option(LOG_COMMAND)
    assert body["options"][:2] == EXISTING_OPTIONS
    assert body["options"][2] == reg.LOCATION_OPTION
    assert LOG_COMMAND["options"] == EXISTING_OPTIONS  # input not changed


def test_with_location_option_handles_no_options():
    assert reg.with_location_option({"name": "log"}) == {"options": [reg.LOCATION_OPTION]}


def test_with_location_option_skips_when_present():
    command = {"name": "log", "options": EXISTING_OPTIONS + [reg.LOCATION_OPTION]}
    assert reg.with_location_option(command) is None


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("DISCORD_APP_ID", "app")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "token")
    monkeypatch.delenv("DISCORD_GUILD_ID", raising=False)


@pytest.fixture
def calls(monkeypatch):
    made = []

    def fake_call(method, url, token, body=None):
        made.append((method, url, body))
        return [LOG_COMMAND, {"id": "9", "name": "stats"}] if method == "GET" else {}

    monkeypatch.setattr(reg, "call", fake_call)
    return made


def test_main_requires_credentials(monkeypatch, calls):
    monkeypatch.delenv("DISCORD_APP_ID", raising=False)
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert reg.main([]) == 2
    assert calls == []


def test_main_patches_log_command(env, calls):
    assert reg.main([]) == 0
    method, url, body = calls[-1]
    assert method == "PATCH"
    assert url == "https://discord.com/api/v10/applications/app/commands/123"
    assert body["options"][-1]["name"] == "location"


def test_main_dry_run_sends_nothing(env, calls):
    assert reg.main(["--dry-run"]) == 0
    assert [m for m, _, _ in calls] == ["GET"]


def test_main_uses_guild_when_set(env, calls, monkeypatch):
    monkeypatch.setenv("DISCORD_GUILD_ID", "g1")
    assert reg.main([]) == 0
    assert calls[0][1].endswith("/guilds/g1/commands")


def test_main_reports_missing_log_command(env, monkeypatch):
    monkeypatch.setattr(reg, "call", lambda *a, **k: [{"id": "9", "name": "stats"}])
    assert reg.main([]) == 1


def test_main_is_idempotent(env, monkeypatch):
    command = {"id": "123", "name": "log", "options": [reg.LOCATION_OPTION]}
    made = []
    monkeypatch.setattr(reg, "call", lambda m, *a, **k: made.append(m) or [command])
    assert reg.main([]) == 0
    assert made == ["GET"]


def test_main_reports_http_errors(env, monkeypatch):
    import io
    import urllib.error

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b'{"message": "401: Unauthorized"}'))

    monkeypatch.setattr(reg, "call", boom)
    assert reg.main([]) == 1


def test_call_sends_bot_auth(monkeypatch):
    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake_urlopen(request):
        seen["request"] = request
        return FakeResponse()

    monkeypatch.setattr(reg.urllib.request, "urlopen", fake_urlopen)
    assert reg.call("PATCH", "https://example.test", "tok", {"a": 1}) == {"ok": True}
    req = seen["request"]
    assert req.get_method() == "PATCH"
    assert req.get_header("Authorization") == "Bot tok"
    assert req.data == b'{"a": 1}'
