# LinkedIn Job Bot → Telegram (nightly digest)

Fork of [martinstajnko/Linkedin_Job_Bot_With_Telegram](https://github.com/martinstajnko/Linkedin_Job_Bot_With_Telegram),
patched for a **nightly Telegram digest** of senior software / VoIP / SIP roles in Europe.

- Uses a **saved LinkedIn browser session** created by a one-time manual login.
  No LinkedIn password is stored.
- Searches 4 profiles sequentially, scrapes only jobs not seen before, filters
  titles, and sends **one Telegram digest** (split at 4,096 chars).
- Jobs are marked seen **only after Telegram accepts the digest**, so a failed
  send is retried the next night.
- If the LinkedIn session expires, it sends a Telegram alert instead of failing
  silently.
- Runs headless via cron at **23:30 Europe/Lisbon**.

## Layout

```
linkedin-job-bot/
├── run.sh                     run one pass headless (used by cron)
├── nightly.sh                 DST-safe guard: only runs during 23:xx Lisbon
└── linkedin_jobs_notification/
    ├── config.yaml            searches + title filters (safe to commit)
    ├── .env                   TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (gitignored)
    ├── linkedin_session.json  cookies from manual login (gitignored, chmod 600)
    ├── main.py                entry point (--dry-run, --limit, --profile)
    ├── notifier.py            digest formatting + Telegram sending
    ├── get_chat_id.py         prints your Telegram chat ID
    ├── test_telegram.py       sends a test message
    └── get_chat_id.py
```

## 1. Telegram

1. In Telegram, message **@BotFather** → `/newbot` → copy the token.
2. Send any message to your new bot.
3. In `linkedin_jobs_notification/.env`:

   ```ini
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=put-it-here
   ```

4. Find the chat ID (needs the token only):

   ```bash
   cd linkedin_jobs_notification
   uv run python get_chat_id.py
   ```

5. Put the printed ID in `.env`, then verify:

   ```bash
   uv run python test_telegram.py
   ```

## 2. LinkedIn session (once, on a computer with a browser)

The first login must happen in a visible browser. You can do it on a laptop and
copy the resulting file here.

On the laptop:

```bash
git clone https://github.com/fecmartins/Linkedin_Job_Bot_With_Telegram
cd Linkedin_Job_Bot_With_Telegram/linkedin_jobs_notification
# install uv: https://docs.astral.sh/uv/
uv sync --extra dev
uv run playwright install chromium
uv run python ../linkedin_scraper/samples/create_session.py
```

Log in manually (password + 2FA stay in the browser), wait for "Success", then
copy the file to this machine:

```bash
scp linkedin_session.json <user>@<this-machine>:/home/fm/linkedin-job-bot/linkedin_jobs_notification/
```

Back on this machine:

```bash
cd /home/fm/linkedin-job-bot/linkedin_jobs_notification
chmod 600 linkedin_session.json
```

The session file contains cookies equivalent to being logged in. Never commit
it or share it. Revoke it from LinkedIn → *Sign out of all sessions* if it leaks.

## 3. Test the bot

```bash
cd /home/fm/linkedin-job-bot

# Scrape + print the digest without sending or marking anything seen
./run.sh --dry-run --limit 3 --profile voip

# Real but small run (sends one Telegram digest and marks those jobs seen)
./run.sh --limit 3 --profile voip

# Full nightly run
./run.sh
```

`run.sh` sets `PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu24.04-x64` because
Playwright 1.58 doesn't recognise Ubuntu 26.04 yet; the 24.04 Chromium build
works here.

## 4. Schedule at 23:30 Lisbon

Cron can't follow DST for Europe/Lisbon on this Debian cron, so install **both**
entries and let `nightly.sh` run only when it is 23:xx in Lisbon:

```cron
30 22 * * * /home/fm/linkedin-job-bot/nightly.sh >> /home/fm/linkedin-job-bot/linkedin_jobs_notification/logs/cron.log 2>&1
30 23 * * * /home/fm/linkedin-job-bot/nightly.sh >> /home/fm/linkedin-job-bot/linkedin_jobs_notification/logs/cron.log 2>&1
```

Winter (WET): the 23:30 UTC entry runs. Summer (WEST): the 22:30 UTC entry runs.
The other one is a no-op. A lockfile prevents overlapping runs.

## Searches (edit `linkedin_jobs_notification/config.yaml`)

| Profile | Keywords | Location | Remote | Last | Limit |
|---|---|---|---|---|---|
| Senior Software Engineer | Senior Software Engineer | Europe | yes | 7 days | 15 |
| Senior Backend Engineer | Senior Backend Engineer | Europe | yes | 7 days | 10 |
| VoIP Engineer | VoIP Engineer | Europe | yes | 7 days | 15 |
| SIP Engineer | SIP Engineer | Europe | yes | 7 days | 10 |

Title filters drop Sales/Support/QA/Frontend/Junior/Manager/Technician roles
that keyword search lets through. Add or remove profiles freely.

## Session expiry

Sessions last weeks to months, or less after a security check. When LinkedIn
stops accepting the cookie, the bot sends:

> Jobwatch: LinkedIn session expired. Run create_session.py on a computer with
> a visible browser, then copy linkedin_session.json here.

Repeat step 2. Until then, cron exits with code 2 and logs the same message.

## Notes / risks

- Logged-in automation violates LinkedIn's User Agreement. This bot is
  read-only and low-volume (4 searches, one run per night, randomised pauses,
  no auto-apply, no messages). A checkpoint or temporary restriction is still
  possible.
- LinkedIn changes its DOM; the scraper in `linkedin_scraper/` may need patches.
- Don't run it concurrently with another jobwatch run (lockfile covers cron).

## License

`linkedin_jobs_notification/` — MIT (original by Martin Stajnko, modified here).
`linkedin_scraper/` — GPL-3.0 (derived from joeyism/linkedin_scraper).
