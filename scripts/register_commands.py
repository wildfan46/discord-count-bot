"""Add the optional "location" option to the bot's existing /log command.

Discord only shows a new slash-command option after the command is updated
through its API. This script reads the /log command that is already
registered, adds the location option if it is missing, and saves it back.
The other /log options (amount, type, subtype, date) are kept exactly as
Discord has them, so nothing else about the command changes.

Credentials come from environment variables and are never stored in the repo:

    DISCORD_APP_ID     the application id (Developer Portal > General Information)
    DISCORD_BOT_TOKEN  the bot token (Developer Portal > Bot)
    DISCORD_GUILD_ID   optional: set it only if /log is registered to one server
                       rather than globally

Usage:

    python scripts/register_commands.py --dry-run   # show the change, send nothing
    python scripts/register_commands.py             # apply it

It uses only the Python standard library, so no install is needed.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API_BASE = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/wildfan46/discord-count-bot, 1.0)"

LOCATION_OPTION = {
    "type": 3,  # STRING
    "name": "location",
    "description": "Where you had it, like home, bar, friends, beach or airport",
    "required": False,
    "autocomplete": True,
    "max_length": 100,
}


def commands_url(app_id, guild_id=None):
    if guild_id:
        return f"{API_BASE}/applications/{app_id}/guilds/{guild_id}/commands"
    return f"{API_BASE}/applications/{app_id}/commands"


def with_location_option(command):
    """Return the PATCH body for /log, or None if location is already there."""
    options = list(command.get("options") or [])
    if any(opt.get("name") == LOCATION_OPTION["name"] for opt in options):
        return None
    return {"options": options + [LOCATION_OPTION]}


def call(method, url, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    })
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read().decode())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="print the change without sending it")
    args = parser.parse_args(argv)

    app_id = os.environ.get("DISCORD_APP_ID")
    token = os.environ.get("DISCORD_BOT_TOKEN")
    guild_id = os.environ.get("DISCORD_GUILD_ID")
    if not app_id or not token:
        print("Set DISCORD_APP_ID and DISCORD_BOT_TOKEN first.", file=sys.stderr)
        return 2

    base = commands_url(app_id, guild_id)
    where = f"server {guild_id}" if guild_id else "global commands"

    try:
        commands = call("GET", base, token)
        log_command = next((c for c in commands if c.get("name") == "log"), None)
        if log_command is None:
            print(f"No /log command found in {where}. "
                  "If /log is registered to one server, set DISCORD_GUILD_ID.",
                  file=sys.stderr)
            return 1

        body = with_location_option(log_command)
        if body is None:
            print(f"/log in {where} already has the location option. Nothing to do.")
            return 0

        if args.dry_run:
            print(f"Would update /log in {where} with these options:")
            print(json.dumps(body["options"], indent=2))
            return 0

        call("PATCH", f"{base}/{log_command['id']}", token, body)
    except urllib.error.HTTPError as err:
        print(f"Discord returned {err.code}: {err.read().decode()}", file=sys.stderr)
        return 1

    print(f"Added the location option to /log in {where}. "
          "Discord may take a minute to show it; restart the Discord app if it doesn't.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
