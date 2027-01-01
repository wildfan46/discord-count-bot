"""Daily refresher for the bot's witty /log replies.

Once a day (see the schedule in template.yaml) this function asks Google
Gemini for a fresh set of lines and saves them to the bot's DynamoDB table,
where src/app.py reads them. Each line has a fixed slot:

    PK "QUIPS", SK "TIER#<tier>#<nn>", attribute "quip"

so a refresh overwrites slots in place and the pool is never half empty.
A line that fails the checks below is skipped and its slot keeps
yesterday's line. If the table has no lines yet, the bot uses its built-in
ones, so nothing breaks before the first run.

Settings (environment variables):

    TABLE_NAME        the bot's DynamoDB table
    GEMINI_KEY_PARAM  Parameter Store name of the Gemini API key (SecureString)
    GEMINI_MODEL      Gemini model id, for example gemini-3.8-flash
    GEMINI_THINKING_LEVEL  minimal, low (default), medium or high; empty
                      leaves the model's own default
    QUIPS_PER_TIER    lines to keep per tier (default 10)

It uses boto3 (already in the Lambda runtime) and the standard library only.
"""
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone

import boto3

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_PER_TIER = 10
# Short, light thinking is plenty for one-liners and keeps the call fast.
# Set GEMINI_THINKING_LEVEL to an empty string to use the model's default.
DEFAULT_THINKING_LEVEL = "low"
# A scheduled run has no one waiting on it, so give Gemini time to answer.
HTTP_TIMEOUT_SECONDS = 240

# Must match src/app.py.
QUIPS_PK = "QUIPS"
QUIP_ATTR = "quip"
NAME_PLACEHOLDER = "{name}"

MAX_QUIP_LENGTH = 150

# Tiers are named by their lowest drink count, as in src/app.py.
TIERS = {
    "1": "a single drink (not necessarily their first; people often log "
    "drinks one at a time as they go)",
    "2": "two to four drinks at once",
    "5": "five or more drinks at once",
}

# A few of the original lines, so Gemini keeps the same voice.
EXAMPLES = {
    "1": [
        "A fine start {name}, but those are rookie numbers",
        "At least it isn't water I guess",
    ],
    "2": [
        "Moving into the 'social butterfly' territory",
        "Your liver has entered the chat",
    ],
    "5": [
        "Do you want me to call a cab, or should I just call your mom?",
        "At this point, the DynamoDB table is just concerned for you",
    ],
}

# Anything in braces other than {name} would show up raw in Discord.
BRACES = re.compile(r"[{}]")
# Pings and links stay out: no @everyone, no mentions, no URLs.
FORBIDDEN = ("@", "http", "://", "www.", "```")


def build_prompt(per_tier):
    lines = [
        "You write short, witty one-line replies for a Discord bot that a "
        "group of friends uses to log drinks. The bot posts one line right "
        "after someone logs drinks, picked by how many they logged in that "
        "one entry.",
        "",
        "The audience is a tight group of friends around 30 who drink "
        "responsibly and love giving each other a hard time. They want the "
        "bot to be edgy and funny, not a wellness app: roast the person, hype "
        "them up, egg them on toward the next round, and joke about "
        "hangovers, questionable decisions and tomorrow's regrets.",
        "",
        "Tiers:",
    ]
    for tier, meaning in TIERS.items():
        lines.append(f'- "{tier}": {meaning}')
    lines += [
        "",
        "Examples of the voice, per tier (match the voice, then push it a "
        "bit further):",
    ]
    for tier, examples in EXAMPLES.items():
        for example in examples:
            lines.append(f'- "{tier}": {example}')
    lines += [
        "",
        f"Write {per_tier} new lines for each tier. Rules:",
        f"- One sentence or two, under {MAX_QUIP_LENGTH} characters.",
        "- Be bold. Skip the lectures, the health advice and the reminders to "
        "drink water. The higher the tier, the bigger the roast or the hype.",
        "- Keep it ribbing between friends: no slurs, nothing about race, "
        "religion, gender, sexuality, body or looks, and no insults meant to "
        "really hurt.",
        "- Never joke about or encourage driving after drinking.",
        f"- You may use {NAME_PLACEHOLDER} once for the person's name. Use no "
        "other braces or placeholders.",
        "- No links, no @ mentions, no hashtags, no line breaks.",
        "- Don't end with a period; the bot adds one.",
        "- Don't repeat the examples or each other.",
    ]
    return "\n".join(lines)


def response_schema(per_tier):
    tier_list = {
        "type": "array",
        "items": {"type": "string"},
        "minItems": per_tier,
        "maxItems": per_tier,
    }
    return {
        "type": "object",
        "properties": {tier: tier_list for tier in TIERS},
        "required": list(TIERS),
    }


def ask_gemini(api_key, model, per_tier, thinking_level=DEFAULT_THINKING_LEVEL):
    """Call Gemini's generateContent and return the parsed JSON object."""
    generation_config = {
        "responseMimeType": "application/json",
        "responseJsonSchema": response_schema(per_tier),
    }
    if thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": thinking_level}
    body = {
        "contents": [{"role": "user", "parts": [{"text": build_prompt(per_tier)}]}],
        "generationConfig": generation_config,
    }
    request = urllib.request.Request(
        GEMINI_URL.format(model=model),
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:500]
        raise RuntimeError(f"Gemini returned HTTP {error.code}: {detail}") from error

    try:
        parts = payload["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Gemini sent no text: {json.dumps(payload)[:500]}") from error
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return json.loads(strip_code_fence(text))


def strip_code_fence(text):
    """Remove a ```json fence if the model wrapped its answer in one."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text


def clean_quip(line):
    """Return the line ready to store, or None if it fails a check."""
    if not isinstance(line, str):
        return None
    line = line.strip().rstrip(".").strip()
    if not line or len(line) > MAX_QUIP_LENGTH:
        return None
    if "\n" in line or "\r" in line:
        return None
    lowered = line.lower()
    if any(bad in lowered for bad in FORBIDDEN):
        return None
    if BRACES.search(line.replace(NAME_PLACEHOLDER, "")):
        return None
    return line


def slot_key(tier, index):
    return f"TIER#{tier}#{index:02d}"


def plan_writes(quips, per_tier):
    """Map each valid line to its slot.

    Slot n gets line n from Gemini. A missing, invalid or repeated line
    leaves its slot alone, so the line already there stays.
    Returns (items to write, number of slots skipped).
    """
    now = datetime.now(timezone.utc).isoformat()
    items = []
    skipped = 0
    if not isinstance(quips, dict):
        quips = {}
    for tier in TIERS:
        lines = quips.get(tier)
        if not isinstance(lines, list):
            lines = []
        seen = set()
        for index in range(per_tier):
            line = clean_quip(lines[index]) if index < len(lines) else None
            if line is None or line.lower() in seen:
                skipped += 1
                continue
            seen.add(line.lower())
            items.append({
                "PK": QUIPS_PK,
                "SK": slot_key(tier, index),
                QUIP_ATTR: line,
                "tier": tier,
                "updated_at": now,
            })
    return items, skipped


def get_api_key(name):
    ssm = boto3.client("ssm")
    return ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]


def lambda_handler(event, context):
    table_name = os.environ["TABLE_NAME"]
    model = os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
    per_tier = int(os.environ.get("QUIPS_PER_TIER") or DEFAULT_PER_TIER)
    thinking_level = os.environ.get("GEMINI_THINKING_LEVEL", DEFAULT_THINKING_LEVEL)

    api_key = get_api_key(os.environ["GEMINI_KEY_PARAM"])
    quips = ask_gemini(api_key, model, per_tier, thinking_level)
    items, skipped = plan_writes(quips, per_tier)

    if not items:
        # Fail loudly so the run shows as an error; the old lines stay.
        raise RuntimeError("Gemini gave no usable lines; kept the existing ones")

    table = boto3.resource("dynamodb").Table(table_name)
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)

    summary = {"model": model, "written": len(items), "skipped": skipped}
    print(json.dumps(summary))
    return summary
