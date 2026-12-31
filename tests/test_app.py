import json
from datetime import datetime, timedelta

import pytest

import app
import config
from conftest import PUBLIC_KEY_HEX, fake_ssm


# --- config -----------------------------------------------------------------

def test_config_reads_discord_key_from_ssm():
    assert app.PUBLIC_KEY_HEX == PUBLIC_KEY_HEX
    assert config.get_config() == {"DISCORD_KEY": PUBLIC_KEY_HEX}
    fake_ssm.get_parameter.assert_called_with(
        Name="/discord-count-bot/test/DISCORD_KEY", WithDecryption=True
    )


# --- normalize_subtype ------------------------------------------------------

@pytest.mark.parametrize("subtype", [None, "", "   ", "none", "None", "NULL", "standard", "Standard"])
def test_normalize_subtype_blank_values_become_standard(subtype):
    assert app.normalize_subtype(subtype) == "Standard"


@pytest.mark.parametrize("subtype, expected", [
    ("IPA", "IPA"),
    ("  Red  ", "Red"),
    ("Nonesuch", "Nonesuch"),
])
def test_normalize_subtype_keeps_real_values(subtype, expected):
    assert app.normalize_subtype(subtype) == expected


# --- get_whimsical_response -------------------------------------------------

@pytest.mark.parametrize("count, choices", [
    (1, [
        "A fine start Sam, but those are rookie numbers.",
        "The journey of a thousand drinks begins with one, Sam.",
        "Hydration is important. Wait, this isn't water.",
        "At least it isn't water I guess",
    ]),
    (3, [
        "Moving into the 'social butterfly' territory.",
        "I'm not saying you're a pro, but I'm impressed.",
        "Your liver has entered the chat.",
    ]),
    (5, [
        "Here is the link for the nearest AA meeting: [Google Maps](https://www.google.com/maps/search/aa+meetings+near+me)",
        "Do you want me to call a cab, or should I just call your mom?",
        "At this point, the DynamoDB table is just concerned for you.",
        "Please remember what a 'vegetable' looks like tomorrow.",
    ]),
    (0, ["Logged it. Keep it classy, Sam"]),
])
def test_whimsical_response_matches_count(count, choices):
    assert app.get_whimsical_response(count, "Sam") in choices


# --- craft_response ---------------------------------------------------------

@pytest.fixture
def fixed_whimsy(monkeypatch):
    monkeypatch.setattr(app, "get_whimsical_response", lambda count, name: "Cheers")


@pytest.mark.parametrize("subtype", [None, "", "none", "Standard"])
def test_craft_response_blank_subtype(fixed_whimsy, subtype):
    assert app.craft_response(2, subtype, "beer", "2026-12-30", "Sam", 10) == (
        "Logged 2 beers for 2026-12-30. Cheers.\nYour YTD count is now 10"
    )


def test_craft_response_beer_with_subtype(fixed_whimsy):
    assert app.craft_response(1, "IPA", "beer", "2026-12-30", "Sam", 4) == (
        "Logged 1 IPAs for 2026-12-30. Cheers.\nYour YTD count is now 4"
    )


def test_craft_response_red_wine(fixed_whimsy):
    assert app.craft_response(2, "Red", "wine", "2026-12-30", "Sam", 7) == (
        "Logged 2 Red wines for 2026-12-30. Cheers.\nYour YTD count is now 7"
    )


def test_craft_response_blank_wine(fixed_whimsy):
    assert app.craft_response(1, "", "wine", "2026-12-30", "Sam", 1) == (
        "Logged 1 wines for 2026-12-30. Cheers.\nYour YTD count is now 1"
    )


# --- parse_user_date --------------------------------------------------------

def test_parse_user_date_absolute():
    assert app.parse_user_date("2026-12-25") == "2026-12-25"


def test_parse_user_date_today():
    assert app.parse_user_date("today") == datetime.now().strftime("%Y-%m-%d")


def test_parse_user_date_yesterday():
    expected = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    assert app.parse_user_date("yesterday") == expected


def test_parse_user_date_unparseable_falls_back_to_today():
    assert app.parse_user_date("qwzx not a date") == datetime.now().strftime("%Y-%m-%d")


# --- handle_log_command -----------------------------------------------------

def log_interaction(options):
    return {
        "type": 2,
        "guild_id": "g1",
        "member": {"user": {"id": "u1"}, "nick": "Sam"},
        "data": {"name": "log", "options": options},
    }


def test_handle_log_command_writes_and_totals(table, fixed_whimsy):
    table.query.return_value = {"Items": [{"amount": 2}, {"amount": 3}, {}]}

    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 2},
        {"name": "type", "value": "beer"},
        {"name": "subtype", "value": "none"},
        {"name": "date", "value": "2026-12-30"},
    ]))

    assert reply == "Logged 2 beers for 2026-12-30. Cheers.\nYour YTD count is now 5"
    metadata, drink = [c.kwargs["Item"] for c in table.put_item.call_args_list]
    assert metadata == {"PK": "SERVER#g1", "SK": "USER#u1#METADATA", "nickname": "Sam"}
    assert drink["PK"] == "SERVER#g1"
    assert drink["SK"].startswith("USER#u1#T")
    assert drink["drink_subtype"] == "Standard"
    assert drink["occurred_at"] == "2026-12-30"


def test_handle_log_command_defaults_date_to_today(table, fixed_whimsy):
    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 1},
        {"name": "type", "value": "wine"},
        {"name": "subtype", "value": "Red"},
    ]))

    today = datetime.now().strftime("%Y-%m-%d")
    assert reply == f"Logged 1 Red wines for {today}. Cheers.\nYour YTD count is now 0"


# --- handle_stat_command ----------------------------------------------------

def test_handle_stat_command_totals_this_year(table):
    year = str(datetime.now().year)
    last_year = str(datetime.now().year - 1)
    table.query.return_value = {"Items": [
        {"SK": "USER#u1#METADATA", "nickname": "Sam"},
        {"SK": "USER#u2#METADATA"},
        {"SK": "USER#u1#T1", "amount": 2, "occurred_at": f"{year}-03-01"},
        {"SK": "USER#u1#T2", "amount": 1, "occurred_at": f"{year}-01-15"},
        {"SK": "USER#u1#T3", "amount": 9, "occurred_at": f"{last_year}-12-31"},
        {"SK": "USER#u2#T1", "amount": 5, "occurred_at": f"{year}-02-01"},
        {"SK": "USER#u3#T1", "amount": 1, "occurred_at": f"{year}-04-01"},
    ]}

    assert app.handle_stat_command({"guild_id": "g1"}) == "\n".join([
        "**2026 Drink Totals:**",
        f"Unknown: 5 (Last updated: {year}-02-01)",
        f"Sam: 3 (Last updated: {year}-03-01)",
        f"User u3: 1 (Last updated: {year}-04-01)",
    ])


def test_handle_stat_command_with_no_logs(table):
    assert app.handle_stat_command({"guild_id": "g1"}) == "**2026 Drink Totals:**"


# --- lambda_handler ---------------------------------------------------------

def test_lambda_handler_rejects_bad_signature(signed_event):
    event = signed_event(json.dumps({"type": 1}))
    event["body"] = json.dumps({"type": 2})  # tampered after signing
    assert app.lambda_handler(event, None) == {"statusCode": 401, "body": "invalid request signature"}


def test_lambda_handler_rejects_missing_signature():
    event = {"headers": {}, "body": json.dumps({"type": 1})}
    assert app.lambda_handler(event, None)["statusCode"] == 401


def test_lambda_handler_answers_ping(signed_event):
    assert app.lambda_handler(signed_event(json.dumps({"type": 1})), None) == {
        "statusCode": 200,
        "body": json.dumps({"type": 1}),
    }


def test_lambda_handler_routes_log(signed_event, monkeypatch):
    monkeypatch.setattr(app, "handle_log_command", lambda data: "logged")
    res = app.lambda_handler(signed_event(json.dumps({"type": 2, "data": {"name": "log"}})), None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"]) == {"type": 4, "data": {"content": "logged"}}


def test_lambda_handler_routes_stats(signed_event, monkeypatch):
    monkeypatch.setattr(app, "handle_stat_command", lambda data: "stats")
    res = app.lambda_handler(signed_event(json.dumps({"type": 2, "data": {"name": "stats"}})), None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"]) == {"type": 4, "data": {"content": "stats"}}


def test_lambda_handler_unknown_command(signed_event):
    res = app.lambda_handler(signed_event(json.dumps({"type": 2, "data": {"name": "nope"}})), None)
    assert res == {"statusCode": 400, "body": "unknown interaction"}


def test_lambda_handler_ignores_other_interaction_types(signed_event):
    assert app.lambda_handler(signed_event(json.dumps({"type": 3})), None) is None
