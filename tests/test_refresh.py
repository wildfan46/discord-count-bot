import io
import json
import urllib.error
from unittest import mock

import pytest

import app
import refresh


# --- shared layout ----------------------------------------------------------

def test_refresher_and_bot_agree_on_the_table_layout():
    assert refresh.QUIPS_PK == app.QUIPS_PK
    assert refresh.QUIP_ATTR == app.QUIP_ATTR
    assert refresh.NAME_PLACEHOLDER == app.NAME_PLACEHOLDER
    for tier, count in [("1", 1), ("2", 3), ("5", 6)]:
        assert app.quip_tier(count) == tier
        assert tier in refresh.TIERS


def test_slot_key():
    assert refresh.slot_key("2", 3) == "TIER#2#03"


# --- prompt and schema ------------------------------------------------------

def test_build_prompt_names_tiers_examples_and_count():
    prompt = refresh.build_prompt(7)
    assert "Write 7 new lines for each tier" in prompt
    assert '"5": five or more drinks at once' in prompt
    assert "not necessarily their first" in prompt
    assert "Your liver has entered the chat" in prompt
    assert "{name}" in prompt
    assert "egg them on toward the next round" in prompt
    assert "Never joke about or encourage driving after drinking" in prompt
    assert "playful concern" not in prompt


def test_response_schema_fixes_the_count_per_tier():
    schema = refresh.response_schema(4)
    assert schema["required"] == ["1", "2", "5"]
    assert schema["properties"]["2"]["minItems"] == 4
    assert schema["properties"]["2"]["maxItems"] == 4


# --- ask_gemini -------------------------------------------------------------

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def gemini_payload(parts):
    return {"candidates": [{"content": {"parts": parts}}]}


@pytest.fixture
def urlopen(monkeypatch):
    fake = mock.MagicMock(name="urlopen")
    monkeypatch.setattr(refresh.urllib.request, "urlopen", fake)
    return fake


def test_ask_gemini_sends_json_request_and_parses_answer(urlopen):
    answer = {"1": ["a"], "2": ["b"], "5": ["c"]}
    urlopen.return_value = FakeResponse(json.dumps(gemini_payload([
        {"text": "thinking...", "thought": True},
        {"text": json.dumps(answer)},
    ])).encode())

    assert refresh.ask_gemini("secret", "gemini-test", 1) == answer

    request = urlopen.call_args.args[0]
    assert request.full_url == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent"
    )
    assert request.get_header("X-goog-api-key") == "secret"
    assert "secret" not in request.full_url
    body = json.loads(request.data)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"] == refresh.response_schema(1)
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "Write 1 new lines" in body["contents"][0]["parts"][0]["text"]
    assert urlopen.call_args.kwargs["timeout"] == refresh.HTTP_TIMEOUT_SECONDS


def test_ask_gemini_can_leave_thinking_to_the_model(urlopen):
    urlopen.return_value = FakeResponse(json.dumps(gemini_payload([{"text": "{}"}])).encode())

    assert refresh.ask_gemini("secret", "gemini-test", 1, thinking_level="") == {}

    body = json.loads(urlopen.call_args.args[0].data)
    assert "thinkingConfig" not in body["generationConfig"]


def test_ask_gemini_reports_http_errors(urlopen):
    urlopen.side_effect = urllib.error.HTTPError(
        "url", 429, "Too Many Requests", {}, io.BytesIO(b'{"error": "quota"}')
    )

    with pytest.raises(RuntimeError, match="HTTP 429.*quota"):
        refresh.ask_gemini("secret", "gemini-test", 1)


@pytest.mark.parametrize("payload", [{}, {"candidates": []}, {"candidates": [None]}])
def test_ask_gemini_reports_missing_text(urlopen, payload):
    urlopen.return_value = FakeResponse(json.dumps(payload).encode())

    with pytest.raises(RuntimeError, match="no text"):
        refresh.ask_gemini("secret", "gemini-test", 1)


@pytest.mark.parametrize("text, expected", [
    ('{"a": 1}', '{"a": 1}'),
    ('```json\n{"a": 1}\n```', '{"a": 1}\n'),
    ('```json\n{"a": 1}', '{"a": 1}'),
    ("```", ""),
])
def test_strip_code_fence(text, expected):
    assert refresh.strip_code_fence(text) == expected


# --- clean_quip -------------------------------------------------------------

@pytest.mark.parametrize("line, expected", [
    ("  Your liver filed a complaint.  ", "Your liver filed a complaint"),
    ("Pace yourself, {name}", "Pace yourself, {name}"),
    ("Water is also a drink?", "Water is also a drink?"),
])
def test_clean_quip_keeps_good_lines(line, expected):
    assert refresh.clean_quip(line) == expected


@pytest.mark.parametrize("line", [
    None,
    42,
    "",
    "  .  ",
    "x" * (refresh.MAX_QUIP_LENGTH + 1),
    "Two\nlines",
    "Hey @everyone",
    "See https://example.com",
    "Visit www.example.com",
    "Hi {user}",
    "Unbalanced { brace",
])
def test_clean_quip_rejects_bad_lines(line):
    assert refresh.clean_quip(line) is None


# --- plan_writes ------------------------------------------------------------

def test_plan_writes_fills_slots_and_skips_bad_ones():
    quips = {
        "1": ["First one", "@here bad", "first one", "Third"],
        "2": "not a list",
        "5": ["Grab some water, {name}"],
    }

    items, skipped = refresh.plan_writes(quips, 3)

    assert [(i["SK"], i["quip"]) for i in items] == [
        ("TIER#1#00", "First one"),
        ("TIER#5#00", "Grab some water, {name}"),
    ]
    # Tier 1: bad line and repeat skipped (the 4th line is past the slots).
    # Tier 2: all 3 slots. Tier 5: 2 missing lines.
    assert skipped == 2 + 3 + 2
    assert all(i["PK"] == "QUIPS" and i["updated_at"] for i in items)
    assert items[0]["tier"] == "1"


def test_plan_writes_handles_a_non_object_answer():
    items, skipped = refresh.plan_writes(["not", "an", "object"], 2)
    assert items == []
    assert skipped == 6


# --- lambda_handler ---------------------------------------------------------

@pytest.fixture
def aws(monkeypatch):
    fake_ssm = mock.MagicMock(name="ssm")
    fake_ssm.get_parameter.return_value = {"Parameter": {"Value": "gemini-key"}}
    fake_table = mock.MagicMock(name="table")
    batch = fake_table.batch_writer.return_value.__enter__.return_value
    fake_dynamo = mock.MagicMock(name="dynamodb")
    fake_dynamo.Table.return_value = fake_table
    monkeypatch.setattr(refresh.boto3, "client", mock.MagicMock(return_value=fake_ssm))
    monkeypatch.setattr(refresh.boto3, "resource", mock.MagicMock(return_value=fake_dynamo))
    monkeypatch.setenv("TABLE_NAME", "discord-counts")
    monkeypatch.setenv("GEMINI_KEY_PARAM", "/discord-count-bot/test/GEMINI_API_KEY")
    return {"ssm": fake_ssm, "dynamo": fake_dynamo, "batch": batch}


def test_lambda_handler_writes_lines(aws, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    monkeypatch.setenv("QUIPS_PER_TIER", "2")
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "minimal")
    ask = mock.MagicMock(return_value={"1": ["One", "Two"], "2": ["Three"], "5": []})
    monkeypatch.setattr(refresh, "ask_gemini", ask)

    summary = refresh.lambda_handler({}, None)

    assert summary == {"model": "gemini-custom", "written": 3, "skipped": 3}
    ask.assert_called_once_with("gemini-key", "gemini-custom", 2, "minimal")
    aws["ssm"].get_parameter.assert_called_once_with(
        Name="/discord-count-bot/test/GEMINI_API_KEY", WithDecryption=True
    )
    aws["dynamo"].Table.assert_called_once_with("discord-counts")
    written = [c.kwargs["Item"]["SK"] for c in aws["batch"].put_item.call_args_list]
    assert written == ["TIER#1#00", "TIER#1#01", "TIER#2#00"]


def test_lambda_handler_uses_defaults(aws, monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("QUIPS_PER_TIER", raising=False)
    monkeypatch.delenv("GEMINI_THINKING_LEVEL", raising=False)
    ask = mock.MagicMock(return_value={"1": ["One"]})
    monkeypatch.setattr(refresh, "ask_gemini", ask)

    summary = refresh.lambda_handler({}, None)

    ask.assert_called_once_with(
        "gemini-key", refresh.DEFAULT_MODEL, refresh.DEFAULT_PER_TIER, "low"
    )
    assert summary["written"] == 1


def test_lambda_handler_keeps_old_lines_when_nothing_is_usable(aws, monkeypatch):
    monkeypatch.setattr(refresh, "ask_gemini", mock.MagicMock(return_value={"1": ["@nope"]}))

    with pytest.raises(RuntimeError, match="no usable lines"):
        refresh.lambda_handler({}, None)

    aws["dynamo"].Table.assert_not_called()
