# Rust Wipe Countdown Discord Webhook <a href='https://ko-fi.com/christianjameswatkins' target='_blank'><img height='35' align='right' style='border:0px;height:46px;' src='https://storage.ko-fi.com/cdn/kofi1.png?v1' border='0' alt='Buy Me a Coffee at ko-fi.com' /></a>

A small Python script that posts a Discord message counting down to the **next Rust monthly force wipe**, and keeps that one message up to date.

- The wipe date and time, shown in each viewer's own time zone
- A relative countdown (`in 3 weeks`, `in 2 days`)
- A colour that changes as the wipe gets closer
- A 10-segment progress bar
- When it was last updated

```
Next server wipe:
Thursday, 7 January 2027 19:00
Relative: in 9 days

🟩🟩🟩🟩🟩🟩🟩⬜⬜⬜ 73%
Last updated • Today at 12:00
```

## Setup

You need Python 3.9 or newer.

**1. Get the files** and open a terminal in their folder.

**2. Install the one dependency:**

```
pip install -r requirements.txt
```

On a Raspberry Pi or Debian, if `pip` says the environment is externally managed, use `sudo apt install python3-requests` instead.

**3. Create a webhook** in Discord: Channel settings → Integrations → Webhooks → New Webhook → Copy Webhook URL.

**4. Copy `.env.example` to `.env`** and paste the URL in:

```
WEBHOOK_URL=https://discord.com/api/webhooks/XXXX/XXXX
```

> **Keep the webhook URL private.** Anyone who has it can post in your channel. Git ignores `.env`, but uploading files through the GitHub website does not, so never upload it there. If the URL ever gets out, delete the webhook in Discord and make a new one.

**5. Run it:**

```
python3 updater.py
```

The first run posts the message and saves its ID in `message.json`. Every run after that edits the same message. If the message is deleted, the next run posts a new one.

**6. Run it every hour.** Open `crontab -e` and add this line, with your own path:

```
0 * * * * /usr/bin/python3 /home/pi/discord-bot/updater.py >> /home/pi/discord-bot/updater.log 2>&1
```

## Upgrading from the older version

1. Note the `WEBHOOK_URL` and `MESSAGE_ID` from your old `updater.py`.
2. Replace the files, then put both values in `.env`. With `MESSAGE_ID` set, the bot carries on with your existing message.
3. `MODE` is no longer needed.

## Settings

| Setting | Needed | Purpose |
|---|---|---|
| `WEBHOOK_URL` | Yes | Your Discord webhook. To post in a thread, add `?thread_id=` and the thread's ID to the end. |
| `MESSAGE_ID` | No | A message this webhook has already posted, to keep using it. It is the number at the end of the message link. |

They can also be set as environment variables, which take priority over `.env`.

## How it works

**The date.** Rust force wipes on the first Thursday of every month at 19:00 UK time. The bot shows this month's wipe until it happens, then moves on to next month's. It follows the change between GMT and BST.

**The colour** depends on the whole days left:

| Days left | Colour |
|---|---|
| More than 7 | Green |
| 3 to 7 | Yellow |
| Fewer than 3 | Red |

**The progress bar** fills up from the last wipe to the next one.

## If something goes wrong

Errors are printed (and go to `updater.log` with the cron line above), and the script ends with exit code 1. The webhook URL is never printed.

| Message | What to do |
|---|---|
| `WEBHOOK_URL is not set` | Check that `.env` is in the same folder as `updater.py`. |
| `Could not reach Discord` | Usually temporary. The next run tries again. |
| `Discord refused the update (HTTP 404 …)` | The webhook has probably been deleted. Make a new one. |
| `Could not write …` | The user running the script needs to be able to write to its folder. |

To start again with a new message, delete `message.json` and clear `MESSAGE_ID`.

## Tests

```
python3 -m unittest discover tests
```

Nothing is sent to Discord.
