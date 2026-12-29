"""Posts a countdown to the next Rust force wipe in Discord, and keeps that one message up to date.

Settings come from a file called .env next to this script (see .env.example).
Run it on a schedule, such as once an hour from cron. See README.md.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE / ".env"
STATE_FILE = HERE / "message.json"  # remembers which message to edit

UK = ZoneInfo("Europe/London")
WIPE_HOUR = 19  # always 19:00 UK time, in both GMT and BST
SEGMENTS = 10
TIMEOUT = 15  # seconds to wait for Discord
MAX_RATE_LIMIT_WAIT = 60

UNKNOWN_MESSAGE = 10008  # Discord's code for "that message does not exist"
WEBHOOK_RE = re.compile(
    r"(https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/(\d+)/[\w-]+)/?(?:\?thread_id=(\d+))?"
)


class BotError(Exception):
    """A problem to explain to whoever runs the bot. Must never contain the webhook URL."""


# -----------------------------
# WIPE DATES
# -----------------------------
def first_thursday(year, month):
    first = datetime(year, month, 1, WIPE_HOUR, tzinfo=UK)
    return first + timedelta(days=(3 - first.weekday()) % 7)  # Monday=0, Thursday=3


def wipes_around(now):
    """The last wipe and the next one. At the moment of a wipe, that wipe becomes the last one."""
    now = now.astimezone(UK)
    this_month = first_thursday(now.year, now.month)
    if now < this_month:
        year, month = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
        return first_thursday(year, month), this_month
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return this_month, first_thursday(year, month)


# -----------------------------
# THE MESSAGE
# -----------------------------
def urgency(seconds_left):
    """The embed colour and the matching square."""
    days_left = int(seconds_left // 86400)
    if days_left > 7:
        return 0x2ECC71, "🟩"
    if days_left >= 3:
        return 0xF1C40F, "🟨"
    return 0xE74C3C, "🟥"


def build_embed(now):
    last_wipe, next_wipe = wipes_around(now)
    # Timestamps count real seconds, so clock changes between wipes do not matter.
    start, end, current = last_wipe.timestamp(), next_wipe.timestamp(), now.timestamp()
    progress = (current - start) / (end - start)
    colour, square = urgency(end - current)
    filled = int(progress * SEGMENTS)
    bar = square * filled + "⬜" * (SEGMENTS - filled)
    unix = int(end)
    return {
        "title": "Next server wipe:",
        "description": f"<t:{unix}:F>\nRelative: <t:{unix}:R>\n\n{bar} {int(progress * 100)}%",
        "color": colour,
        "footer": {"text": "Last updated"},
        # Discord shows this after the footer, in each viewer's own time zone.
        "timestamp": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
    }


# -----------------------------
# SETTINGS AND SAVED MESSAGE ID
# -----------------------------
def read_env_file(path):
    values = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return values
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    return values


def load_settings():
    values = {**read_env_file(ENV_FILE), **os.environ}
    url = values.get("WEBHOOK_URL", "").strip()
    if not url:
        raise BotError("WEBHOOK_URL is not set. Copy .env.example to .env and paste your webhook URL into it.")
    match = WEBHOOK_RE.fullmatch(url)
    if not match:
        raise BotError("WEBHOOK_URL is not a Discord webhook URL. It should look like https://discord.com/api/webhooks/123/abc")
    message_id = values.get("MESSAGE_ID", "").strip()
    if message_id and not message_id.isdigit():
        raise BotError("MESSAGE_ID should be only the number at the end of the message link.")
    return {"url": match[1], "webhook_id": match[2], "thread_id": match[3], "message_id": message_id}


def load_message_id(settings):
    """The saved ID, unless the settings have changed since it was saved."""
    try:
        saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        saved = {}
    except (OSError, ValueError) as err:
        # Carrying on could post a new message every hour, so stop instead.
        raise BotError(f"{STATE_FILE.name} could not be read. Fix or delete it, then run this again.") from err
    if saved.get("settings") == settings_key(settings):
        return saved["message_id"]
    return settings["message_id"]


def settings_key(settings):
    return [settings["webhook_id"], settings["thread_id"], settings["message_id"]]


def save_message_id(settings, message_id):
    try:
        temp = STATE_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps({"message_id": message_id, "settings": settings_key(settings)}), encoding="utf-8")
        temp.replace(STATE_FILE)
    except OSError as err:
        raise BotError(f"Could not write {STATE_FILE}. Check that this user can write to the folder.") from err


# -----------------------------
# DISCORD
# -----------------------------
def call_discord(method, url, params, payload):
    for attempt in range(2):
        try:
            response = requests.request(method, url, params=params, json=payload, timeout=TIMEOUT)
        except requests.RequestException as err:
            # The library's own message contains the webhook URL, so only its type is shown.
            raise BotError(f"Could not reach Discord ({type(err).__name__}).") from None
        if response.status_code != 429 or attempt:
            break
        try:
            wait = float(response.json().get("retry_after", 5))
        except (ValueError, AttributeError, TypeError):
            wait = 5
        if wait > MAX_RATE_LIMIT_WAIT:
            break
        time.sleep(wait)
    try:
        body = response.json()
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}


def failure(status, body):
    hint = " Check that the webhook still exists." if status in (401, 403, 404) else ""
    return BotError(f"Discord refused the update (HTTP {status}: {body.get('message', 'no reason given')}).{hint}")


def update(now):
    settings = load_settings()
    payload = {"embeds": [build_embed(now)]}
    params = {"thread_id": settings["thread_id"]} if settings["thread_id"] else {}
    message_id = load_message_id(settings)

    if message_id:
        status, body = call_discord("PATCH", f"{settings['url']}/messages/{message_id}", params, payload)
        if status == 200:
            return f"Updated message {message_id}."
        if not (status == 404 and body.get("code") == UNKNOWN_MESSAGE):
            raise failure(status, body)

    # Make sure the ID can be saved before posting. Otherwise every run would post another message.
    save_message_id(settings, "")
    status, body = call_discord("POST", settings["url"], {**params, "wait": "true"}, payload)
    if status != 200 or not body.get("id"):
        raise failure(status, body)
    save_message_id(settings, body["id"])
    return f"Posted a new message ({body['id']})."


def main():
    try:
        print(update(datetime.now(timezone.utc)))
    except BotError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
