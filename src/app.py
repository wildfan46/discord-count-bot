import json

import boto3

import random

from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.exceptions import InvalidSignature

import dateparser

from datetime import datetime

from config import get_config

from boto3.dynamodb.conditions import Key, Attr

PUBLIC_KEY_HEX = get_config()['DISCORD_KEY']

# Initialize the DynamoDB client
dynamodb = boto3.resource('dynamodb')
table = dynamodb.Table('discord-counts')  # This name must match template.yaml


# Witty lines written each day by the quip refresher (quip_refresher/refresh.py)
# live in the same table under one partition, one slot per line:
#   PK "QUIPS", SK "TIER#<tier>#<nn>", attribute "quip".
# A line may hold a {name} placeholder for the person's name.
QUIPS_PK = "QUIPS"
QUIP_ATTR = "quip"
NAME_PLACEHOLDER = "{name}"


def quip_tier(count):
    """The tier a drink count falls in, or None for the catch-all reply.

    Tiers are named by their lowest count: "1" is one drink, "2" is two to
    four, "5" is five or more. The refresher writes lines for these three.
    """
    if count == 1:
        return "1"
    elif 2 <= count <= 4:
        return "2"
    elif count >= 5:
        return "5"
    return None


def fallback_responses(tier, user_name):
    """The built-in lines, used when the table has none for this tier."""
    if tier == "1":
        return [
            f"A fine start {user_name}, but those are rookie numbers.",
            f"The journey of a thousand drinks begins with one, {user_name}.",
            "Hydration is important. Wait, this isn't water.",
            "At least it isn't water I guess"
        ]
    elif tier == "2":
        return [
            "Moving into the 'social butterfly' territory.",
            "I'm not saying you're a pro, but I'm impressed.",
            "Your liver has entered the chat."
        ]
    elif tier == "5":
        return [
            "Here is the link for the nearest AA meeting: [Google Maps](https://www.google.com/maps/search/aa+meetings+near+me)",
            "Do you want me to call a cab, or should I just call your mom?",
            "At this point, the DynamoDB table is just concerned for you.",
            "Please remember what a 'vegetable' looks like tomorrow."
        ]
    return [f"Logged it. Keep it classy, {user_name}"]


def stored_responses(tier, user_name):
    """Lines the refresher saved for this tier, with {name} filled in.

    One small Query. Any error, or no usable lines, gives an empty list so
    the caller falls back to the built-in lines and /log still answers.
    """
    try:
        response = table.query(
            KeyConditionExpression=(
                Key('PK').eq(QUIPS_PK) & Key('SK').begins_with(f"TIER#{tier}#")
            )
        )
        items = response.get('Items', [])
        lines = [item.get(QUIP_ATTR) for item in items]
    except Exception as error:  # never let a bad read break /log
        print(f"Quip lookup failed, using built-in lines: {error!r}")
        return []
    return [
        line.replace(NAME_PLACEHOLDER, str(user_name))
        for line in lines
        if isinstance(line, str) and line.strip()
    ]


def get_whimsical_response(count, user_name):
    # Responses based on the number of drinks logged
    tier = quip_tier(count)
    responses = stored_responses(tier, user_name) if tier else []
    if not responses:
        responses = fallback_responses(tier, user_name)
    return random.choice(responses)


def parse_user_date(user_input):
    settings = {
        'RELATIVE_BASE': datetime.now(),
        'TO_TIMEZONE': 'America/Chicago',
        'PREFER_DATES_FROM': 'past'
    }

    parsed = dateparser.parse(
        user_input,
        languages=['en'],
        settings=settings
    )

    if parsed:
        return parsed.strftime('%Y-%m-%d')
    return datetime.now().strftime('%Y-%m-%d')


BLANK_SUBTYPES = {"", "none", "null", "standard"}


def normalize_subtype(drink_subtype):
    """Treat a missing, blank or placeholder subtype as 'Standard'."""
    if drink_subtype is None:
        return 'Standard'
    cleaned = str(drink_subtype).strip()
    if cleaned.lower() in BLANK_SUBTYPES:
        return 'Standard'
    return cleaned


# Suggestions shown while typing the optional /log "location" option.
# The option is free text, so anything else typed is accepted too.
LOCATION_SUGGESTIONS = [
    "home",
    "bar",
    "friends",
    "beach",
    "airport",
    "restaurant",
    "brewery",
    "party",
    "concert",
    "sporting event",
    "wedding",
    "cabin",
    "boat",
    "golf course",
    "work event",
]

# Discord limits: at most 25 autocomplete choices, each 1-100 characters.
MAX_AUTOCOMPLETE_CHOICES = 25
MAX_CHOICE_LENGTH = 100


def normalize_location(location):
    """Return the trimmed location, or None when it is missing or blank."""
    if location is None:
        return None
    cleaned = str(location).strip()
    return cleaned or None


def location_choices(typed):
    """Autocomplete choices for the location option.

    What the user has typed comes first so free text is one tap away,
    followed by the suggestions that start with it, then the ones that
    only contain it.
    """
    typed = (normalize_location(typed) or "")[:MAX_CHOICE_LENGTH]
    needle = typed.lower()

    starts = [s for s in LOCATION_SUGGESTIONS if s.startswith(needle)]
    contains = [s for s in LOCATION_SUGGESTIONS if needle in s and s not in starts]
    values = starts + contains
    if typed and needle not in values:
        values.insert(0, typed)

    return [{"name": v, "value": v} for v in values[:MAX_AUTOCOMPLETE_CHOICES]]


def handle_autocomplete(data):
    """Answer an autocomplete interaction (type 4) for /log."""
    focused = next(
        (opt for opt in data['data'].get('options', []) if opt.get('focused')),
        None,
    )
    if data['data']['name'] == 'log' and focused and focused['name'] == 'location':
        choices = location_choices(focused.get('value'))
    else:
        choices = []
    return {"type": 8, "data": {"choices": choices}}


BLANK_TYPES = {"", "none", "null"}


def normalize_type(drink_type):
    """Return the trimmed drink type, or None when it is missing or a placeholder."""
    if drink_type is None:
        return None
    cleaned = str(drink_type).strip()
    if cleaned.lower() in BLANK_TYPES:
        return None
    return cleaned


def pluralize(word, amount):
    """Add an "s" unless exactly one was logged."""
    return word if amount == 1 else f"{word}s"


# A reply line that already ends with one of these gets no extra period.
SENTENCE_ENDINGS = (".", "!", "?", "\u2026")


def end_sentence(text):
    """Return text ending in exactly one sentence mark."""
    text = str(text).rstrip()
    if text.endswith(SENTENCE_ENDINGS):
        return text
    return f"{text}."


def craft_response(amount, drink_subtype, drink_type, occurred_at, username, ytd_total, location=None):
    drink_subtype = normalize_subtype(drink_subtype)
    drink_type = normalize_type(drink_type)
    if drink_subtype == 'Standard':
        what = pluralize(drink_type or "drink", amount)
    elif drink_type == "wine":
        what = f"{drink_subtype} {pluralize(drink_type, amount)}"
    else:
        what = pluralize(drink_subtype, amount)
    inner = f"Logged {amount} {what} for {occurred_at}"
    location = normalize_location(location)
    if location:
        inner = f"{inner} (location: {location})"
    quip = end_sentence(get_whimsical_response(amount, username))
    return f"{inner}. {quip}\nYour YTD count is now {ytd_total}"


def handle_log_command(data):
    options = {opt['name']: opt['value'] for opt in data['data'].get('options', [])}

    # Extract data
    guild_id = data['guild_id']
    user_id = data['member']['user']['id']
    username = data['member']['nick']

    amount = options.get('amount')
    drink_type = normalize_type(options.get('type'))
    drink_subtype = normalize_subtype(options.get('subtype'))
    print("Before parsing date")
    occurred_at = parse_user_date(options.get('date', "today"))
    location = normalize_location(options.get('location'))

    # Generate a unique Sort Key (SK) using timestamp and a UUID to prevent collisions
    current_time = datetime.now()
    log_timestamp = current_time.isoformat()

    print("Before Dynamo writes")
    # Put user metadata into DynamoDB
    table.put_item(
        Item={
            'PK': f"SERVER#{guild_id}",
            'SK': f"USER#{user_id}#METADATA",
            'nickname': username,
        }
    )
    # Put drink log into DynamoDB
    drink_log = {
        'PK': f"SERVER#{guild_id}",
        'SK': f"USER#{user_id}#T{log_timestamp}",
        'user': user_id,
        'amount': amount,
        'drink_subtype': drink_subtype,
        'occurred_at': occurred_at,
        'logged_at': log_timestamp
    }
    if drink_type:
        drink_log['drink_type'] = drink_type
    if location:
        drink_log['location'] = location
    table.put_item(Item=drink_log)
    print("After Dynamo Writes")

    response = table.query(
        KeyConditionExpression=(
                Key('PK').eq(f"SERVER#{guild_id}") &
                Key('SK').begins_with(f"USER#{user_id}")
        ),
        FilterExpression=Attr('occurred_at').contains(str(current_time.year))
    )
    print("After Dynamo Query")

    items = response.get('Items', [])
    total_amount = sum(item.get('amount', 0) for item in items)

    response = craft_response(amount, drink_subtype, drink_type, occurred_at, username, total_amount, location)

    return response


def handle_stat_command(data):
    guild_id = data['guild_id']
    current_year = str(datetime.now().year)

    print("Before Dynamo Query")

    # Query EVERYTHING for this server
    response = table.query(
        KeyConditionExpression=Key('PK').eq(f"SERVER#{guild_id}")
    )
    items = response.get('Items', [])

    print("After Dynamo Query")

    names_cache = {}
    user_data = {}

    for item in items:
        sk = item['SK']
        user_id = sk.split('#')[1]

        # It's a Metadata record
        if sk.endswith('#METADATA'):
            names_cache[user_id] = item.get('nickname', 'Unknown')

        # It's a Drink Log
        else:
            occurred = item.get('occurred_at', '')
            if current_year in occurred:
                if user_id not in user_data:
                    user_data[user_id] = {'total': 0, 'last_drink': ''}

                user_data[user_id]['total'] += item.get('amount', 0)

                # Keep the most recent consumption date
                if occurred > user_data[user_id]['last_drink']:
                    user_data[user_id]['last_drink'] = occurred

    print("After Drink totalling")

    message_lines = [f"**{current_year} Drink Totals:**"]

    sorted_stats = sorted(user_data.items(), key=lambda x: x[1]['total'], reverse=True)

    for uid, data in sorted_stats:
        name = names_cache.get(uid, f"User {uid}")
        message_lines.append(f"{name}: {data['total']} (Last updated: {data['last_drink']})")
    print("After appending message lines")

    return "\n".join(message_lines)


def lambda_handler(event, context):
    print("Request Received")
    signature = event['headers'].get('x-signature-ed25519')
    timestamp = event['headers'].get('x-signature-timestamp')
    body = event['body']

    try:
        public_key = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(PUBLIC_KEY_HEX))
        public_key.verify(bytes.fromhex(signature), f"{timestamp}{body}".encode())
    except (InvalidSignature, ValueError, TypeError):
        return {"statusCode": 401, "body": "invalid request signature"}
    print("Verified Signature")

    data = json.loads(body)

    if data['type'] == 1:
        print("Handling Ping")
        return {"statusCode": 200, "body": json.dumps({"type": 1})}

    if data['type'] == 2:
        print(f"Handling Slash Command")
        command_name = data['data']['name']
        if command_name == 'log':
            return {
                "statusCode": 200,
                "body": json.dumps({
                    "type": 4,
                    "data": {"content": handle_log_command(data)}
                })
            }
        elif command_name == 'stats':
            return {
                "statusCode": 200,
                "body": json.dumps({
                    "type": 4,
                    "data": {"content": handle_stat_command(data)}
                })
            }
        else:
            return {"statusCode": 400, "body": "unknown interaction"}

    if data['type'] == 4:
        print("Handling Autocomplete")
        return {"statusCode": 200, "body": json.dumps(handle_autocomplete(data))}
