import json
from datetime import datetime, timedelta

import pytest
from boto3.dynamodb.conditions import Key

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
def test_whimsical_response_matches_count(table, count, choices):
    # The table has no saved lines, so the built-in ones are used.
    assert app.get_whimsical_response(count, "Sam") in choices


@pytest.mark.parametrize("count, tier", [
    (1, "1"), (2, "2"), (4, "2"), (5, "5"), (12, "5"), (0, None), (-1, None),
])
def test_quip_tier(count, tier):
    assert app.quip_tier(count) == tier


def test_whimsical_response_uses_saved_lines(table):
    table.query.return_value = {"Items": [
        {"PK": "QUIPS", "SK": "TIER#2#00", "quip": "Easy there, {name}, the night is young"},
    ]}

    assert app.get_whimsical_response(3, "Sam") == "Easy there, Sam, the night is young"

    assert table.query.call_args.kwargs["KeyConditionExpression"] == (
        Key("PK").eq("QUIPS") & Key("SK").begins_with("TIER#2#")
    )


def test_whimsical_response_skips_unusable_saved_lines(table):
    table.query.return_value = {"Items": [
        {"quip": "   "}, {"quip": 7}, {}, {"quip": "Still standing"},
    ]}

    assert app.get_whimsical_response(5, "Sam") == "Still standing"


@pytest.mark.parametrize("saved", [{"Items": []}, {}])
def test_whimsical_response_falls_back_when_nothing_saved(table, saved):
    table.query.return_value = saved

    assert app.get_whimsical_response(1, "Sam") in app.fallback_responses("1", "Sam")


def test_whimsical_response_falls_back_when_the_read_fails(table):
    table.query.side_effect = RuntimeError("throttled")

    assert app.get_whimsical_response(3, "Sam") in app.fallback_responses("2", "Sam")


def test_whimsical_response_catch_all_skips_the_table(table):
    assert app.get_whimsical_response(0, "Sam") == "Logged it. Keep it classy, Sam"
    table.query.assert_not_called()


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
        "Logged 1 IPA for 2026-12-30. Cheers.\nYour YTD count is now 4"
    )


def test_craft_response_red_wine(fixed_whimsy):
    assert app.craft_response(2, "Red", "wine", "2026-12-30", "Sam", 7) == (
        "Logged 2 Red wines for 2026-12-30. Cheers.\nYour YTD count is now 7"
    )


def test_craft_response_blank_wine(fixed_whimsy):
    assert app.craft_response(1, "", "wine", "2026-12-30", "Sam", 1) == (
        "Logged 1 wine for 2026-12-30. Cheers.\nYour YTD count is now 1"
    )


@pytest.mark.parametrize("location", [None, "", "   "])
def test_craft_response_without_location_keeps_wording(fixed_whimsy, location):
    assert app.craft_response(2, None, "beer", "2026-12-30", "Sam", 10, location) == (
        "Logged 2 beers for 2026-12-30. Cheers.\nYour YTD count is now 10"
    )


def test_craft_response_with_location(fixed_whimsy):
    assert app.craft_response(1, "IPA", "beer", "2026-12-30", "Sam", 4, " bar ") == (
        "Logged 1 IPA for 2026-12-30 (location: bar). Cheers.\nYour YTD count is now 4"
    )


@pytest.mark.parametrize("drink_type", [None, "", "   ", "none", "None", "NULL"])
def test_normalize_type_blank(drink_type):
    assert app.normalize_type(drink_type) is None


def test_normalize_type_trims():
    assert app.normalize_type("  beer ") == "beer"


@pytest.mark.parametrize("drink_type", [None, "", "none"])
def test_craft_response_missing_type_says_drink(fixed_whimsy, drink_type):
    assert app.craft_response(2, None, drink_type, "2026-12-31", "Ty", 2) == (
        "Logged 2 drinks for 2026-12-31. Cheers.\nYour YTD count is now 2"
    )


def test_craft_response_missing_type_with_subtype(fixed_whimsy):
    assert app.craft_response(2, "IPA", None, "2026-12-31", "Ty", 2) == (
        "Logged 2 IPAs for 2026-12-31. Cheers.\nYour YTD count is now 2"
    )


@pytest.mark.parametrize("quip, expected", [
    ("The journey of a thousand drinks begins with one, Ty.",
     "The journey of a thousand drinks begins with one, Ty."),
    ("At least it isn't water I guess", "At least it isn't water I guess."),
    ("Your liver has entered the chat.  ", "Your liver has entered the chat."),
    ("Another one?", "Another one?"),
    ("Cheers!", "Cheers!"),
    ("Well\u2026", "Well\u2026"),
    ("[Google Maps](https://example.com)", "[Google Maps](https://example.com)."),
])
def test_end_sentence(quip, expected):
    assert app.end_sentence(quip) == expected


def test_craft_response_no_double_period(monkeypatch):
    monkeypatch.setattr(
        app, "get_whimsical_response",
        lambda count, name: f"The journey of a thousand drinks begins with one, {name}.",
    )
    assert app.craft_response(1, None, "beer", "2026-12-31", "Ty", 1) == (
        "Logged 1 beer for 2026-12-31. The journey of a thousand drinks begins with one, Ty."
        "\nYour YTD count is now 1"
    )


# --- location ---------------------------------------------------------------

@pytest.mark.parametrize("location, expected", [
    (None, None),
    ("", None),
    ("   ", None),
    ("  beach ", "beach"),
    ("Joe's place", "Joe's place"),
])
def test_normalize_location(location, expected):
    assert app.normalize_location(location) == expected


def names(choices):
    return [c["name"] for c in choices]


@pytest.mark.parametrize("typed", [None, "", "  "])
def test_location_choices_with_nothing_typed_lists_suggestions(typed):
    choices = app.location_choices(typed)
    assert names(choices) == app.LOCATION_SUGGESTIONS
    assert all(c["name"] == c["value"] for c in choices)


def test_location_choices_put_prefix_matches_before_contains():
    # "bar" starts with "b"; "beach", "brewery", "boat" too; "cabin" and
    # "golf course" only contain a "b" or not at all.
    assert names(app.location_choices("b")) == [
        "b", "bar", "beach", "brewery", "boat", "cabin",
    ]


def test_location_choices_exact_suggestion_is_not_repeated():
    assert names(app.location_choices("Bar")) == ["bar"]


def test_location_choices_free_text_comes_first():
    assert names(app.location_choices("Joe's lake house")) == ["Joe's lake house"]


def test_location_choices_respect_discord_limits(monkeypatch):
    monkeypatch.setattr(app, "LOCATION_SUGGESTIONS", [f"spot {i}" for i in range(40)])
    assert len(app.location_choices("spot")) == 25
    assert names(app.location_choices("x" * 150)) == ["x" * 100]


def autocomplete_interaction(command, options):
    return {"type": 4, "data": {"name": command, "options": options}}


def test_handle_autocomplete_location():
    data = autocomplete_interaction("log", [
        {"name": "amount", "value": 2},
        {"name": "location", "value": "air", "focused": True},
    ])
    assert app.handle_autocomplete(data) == {
        "type": 8,
        "data": {"choices": [
            {"name": "air", "value": "air"},
            {"name": "airport", "value": "airport"},
        ]},
    }


@pytest.mark.parametrize("data", [
    autocomplete_interaction("log", [{"name": "subtype", "value": "I", "focused": True}]),
    autocomplete_interaction("log", [{"name": "location", "value": "bar"}]),
    {"type": 4, "data": {"name": "log"}},
    autocomplete_interaction("stats", [{"name": "location", "value": "bar", "focused": True}]),
])
def test_handle_autocomplete_other_options_get_no_choices(data):
    assert app.handle_autocomplete(data) == {"type": 8, "data": {"choices": []}}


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
    assert "location" not in drink


def test_handle_log_command_stores_location(table, fixed_whimsy):
    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 2},
        {"name": "type", "value": "beer"},
        {"name": "date", "value": "2026-12-30"},
        {"name": "location", "value": "  airport "},
    ]))

    assert reply == "Logged 2 beers for 2026-12-30 (location: airport). Cheers.\nYour YTD count is now 0"
    drink = table.put_item.call_args_list[1].kwargs["Item"]
    assert drink["location"] == "airport"


def test_handle_log_command_ignores_blank_location(table, fixed_whimsy):
    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 1},
        {"name": "type", "value": "beer"},
        {"name": "date", "value": "2026-12-30"},
        {"name": "location", "value": "   "},
    ]))

    assert reply == "Logged 1 beer for 2026-12-30. Cheers.\nYour YTD count is now 0"
    assert "location" not in table.put_item.call_args_list[1].kwargs["Item"]


def test_handle_log_command_defaults_date_to_today(table, fixed_whimsy):
    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 1},
        {"name": "type", "value": "wine"},
        {"name": "subtype", "value": "Red"},
    ]))

    today = datetime.now().strftime("%Y-%m-%d")
    assert reply == f"Logged 1 Red wine for {today}. Cheers.\nYour YTD count is now 0"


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
        f"**{year} Drink Totals:**",
        f"Unknown: 5 (Last updated: {year}-02-01)",
        f"Sam: 3 (Last updated: {year}-03-01)",
        f"User u3: 1 (Last updated: {year}-04-01)",
    ])


def test_handle_stat_command_with_no_logs(table):
    year = datetime.now().year
    assert app.handle_stat_command({"guild_id": "g1"}) == f"**{year} Drink Totals:**"


def test_handle_stat_command_header_follows_the_year(table, monkeypatch):
    class NewYear(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 1, 0, 5)

    monkeypatch.setattr(app, "datetime", NewYear)
    table.query.return_value = {"Items": [
        {"SK": "USER#u1#METADATA", "nickname": "Sam"},
        {"SK": "USER#u1#T1", "amount": 4, "occurred_at": "2026-12-31"},
        {"SK": "USER#u1#T2", "amount": 1, "occurred_at": "2027-01-01"},
    ]}

    assert app.handle_stat_command({"guild_id": "g1"}) == "\n".join([
        "**2027 Drink Totals:**",
        "Sam: 1 (Last updated: 2027-01-01)",
    ])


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


def test_lambda_handler_answers_autocomplete(signed_event):
    body = json.dumps({"type": 4, "data": {"name": "log", "options": [
        {"name": "location", "value": "home", "focused": True},
    ]}})
    res = app.lambda_handler(signed_event(body), None)
    assert res["statusCode"] == 200
    assert json.loads(res["body"]) == {
        "type": 8,
        "data": {"choices": [{"name": "home", "value": "home"}]},
    }


def test_lambda_handler_ignores_other_interaction_types(signed_event):
    assert app.lambda_handler(signed_event(json.dumps({"type": 3})), None) is None


@pytest.mark.parametrize("type_option", [[], [{"name": "type", "value": "none"}]])
def test_handle_log_command_without_type(table, fixed_whimsy, type_option):
    reply = app.handle_log_command(log_interaction([
        {"name": "amount", "value": 2},
        *type_option,
        {"name": "date", "value": "2026-12-31"},
    ]))

    assert reply == "Logged 2 drinks for 2026-12-31. Cheers.\nYour YTD count is now 0"
    assert "drink_type" not in table.put_item.call_args_list[1].kwargs["Item"]


def test_handle_log_command_stores_trimmed_type(table, fixed_whimsy):
    app.handle_log_command(log_interaction([
        {"name": "amount", "value": 2},
        {"name": "type", "value": " beer "},
        {"name": "date", "value": "2026-12-31"},
    ]))

    assert table.put_item.call_args_list[1].kwargs["Item"]["drink_type"] == "beer"


@pytest.mark.parametrize("amount, subtype, drink_type, what", [
    (1, None, None, "1 drink"),
    (3, None, None, "3 drinks"),
    (1, None, "beer", "1 beer"),
    (1, "IPA", "beer", "1 IPA"),
    (1, "Red", "wine", "1 Red wine"),
    (2, "Red", "wine", "2 Red wines"),
])
def test_craft_response_singular_for_one(fixed_whimsy, amount, subtype, drink_type, what):
    assert app.craft_response(amount, subtype, drink_type, "2026-12-31", "Ty", 1) == (
        f"Logged {what} for 2026-12-31. Cheers.\nYour YTD count is now 1"
    )
