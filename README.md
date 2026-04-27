# Meta ToS Monitor — Telegram Bot

A Telegram bot that watches Meta/Instagram legal pages and alerts you when they change.

## What it monitors

- Instagram Terms of Use
- Instagram Community Guidelines
- Meta Terms of Service
- Meta Privacy Policy

## What it does

- **Daily check at 08:00 UTC** — if anything changed, you get an instant Telegram alert with a simple notice, a diff preview, and a plain-English AI summary.
- **Monday 09:00 UTC** — weekly digest of everything that changed in the past 7 days (or a "nothing changed" all-clear).

## Quick start

1. Create a Telegram bot with `@BotFather` → copy the token.
2. Get your chat ID from `@userinfobot` on Telegram.
3. (Optional) Get an Anthropic API key from console.anthropic.com for AI summaries.
4. Deploy to Railway or Replit (see the full SOP for step-by-step).
5. Paste the three values into environment variables / secrets.
6. Run `python bot.py`.

See `SOP.docx` for the complete beginner walkthrough.

## Files

- `bot.py` — the bot
- `requirements.txt` — Python dependencies
- `.env.example` — template for local testing
- `Procfile` — Railway deployment config
- `.replit` — Replit deployment config
