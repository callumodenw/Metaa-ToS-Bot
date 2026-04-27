"""
Meta/Instagram ToS Monitor Bot
------------------------------
- Checks 4 Meta/Instagram legal pages daily
- Sends instant Telegram alerts on changes (simple notice + diff + AI summary)
- Sends a weekly digest every Monday at 09:00
- Designed to run on Railway / Replit free tier (24/7 with web keep-alive)
"""

import os
import json
import hashlib
import difflib
import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from telegram import Bot
from telegram.constants import ParseMode
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from flask import Flask
from threading import Thread

# ---------- CONFIG ----------
# These are read from environment variables (set in Railway / Replit "Secrets")
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")  # Optional — for AI summaries

# Pages we monitor
PAGES = {
    "Instagram Terms of Use":
        "https://help.instagram.com/581066165581870",
    "Instagram Community Guidelines":
        "https://help.instagram.com/477434105621119",
    "Meta Terms of Service":
        "https://www.facebook.com/legal/terms",
    "Meta Privacy Policy":
        "https://www.facebook.com/privacy/policy",
}

# Where we store previous snapshots and the weekly change log
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
SNAPSHOT_FILE = DATA_DIR / "snapshots.json"
WEEKLY_LOG_FILE = DATA_DIR / "weekly_log.json"

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("tos-bot")


# ---------- SCRAPING ----------
def fetch_page_text(url: str) -> str:
    """Fetch a URL and return visible text only (no HTML, scripts, or styles)."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0 Safari/537.36"
        )
    }
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Strip non-content tags
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)
    # Remove empty lines and collapse whitespace
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------- SNAPSHOT STORAGE ----------
def load_snapshots() -> dict:
    if SNAPSHOT_FILE.exists():
        return json.loads(SNAPSHOT_FILE.read_text())
    return {}


def save_snapshots(snapshots: dict) -> None:
    SNAPSHOT_FILE.write_text(json.dumps(snapshots, indent=2))


def load_weekly_log() -> list:
    if WEEKLY_LOG_FILE.exists():
        return json.loads(WEEKLY_LOG_FILE.read_text())
    return []


def save_weekly_log(entries: list) -> None:
    WEEKLY_LOG_FILE.write_text(json.dumps(entries, indent=2))


# ---------- DIFF + AI SUMMARY ----------
def make_diff(old: str, new: str, max_lines: int = 40) -> str:
    """Return a unified-diff snippet, truncated to max_lines."""
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            lineterm="",
            n=1,
        )
    )
    # Drop header lines like --- +++ and keep meaningful +/- lines
    meaningful = [ln for ln in diff if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))]
    if not meaningful:
        return "(no textual diff — likely minor layout change)"
    truncated = meaningful[:max_lines]
    suffix = f"\n... (+{len(meaningful) - max_lines} more lines)" if len(meaningful) > max_lines else ""
    return "\n".join(truncated) + suffix


def ai_summary(page_name: str, diff_text: str) -> str:
    """Use Claude API to produce a plain-English summary of the change."""
    if not ANTHROPIC_API_KEY:
        return "_(AI summary disabled — no ANTHROPIC_API_KEY set)_"

    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-haiku-4-5-20251001",
                "max_tokens": 400,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            f"Below is a diff of changes to '{page_name}'. "
                            f"In 3–5 short bullet points, explain in plain English "
                            f"what meaningfully changed. Ignore cosmetic/layout noise. "
                            f"If nothing substantive changed, say so.\n\n"
                            f"DIFF:\n{diff_text[:6000]}"
                        ),
                    }
                ],
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["content"][0]["text"].strip()
    except Exception as e:
        log.warning(f"AI summary failed: {e}")
        return "_(AI summary unavailable)_"


# ---------- TELEGRAM ----------
async def send_telegram(bot: Bot, text: str) -> None:
    """Send a message, splitting if over Telegram's 4096-char limit."""
    MAX = 4000
    for i in range(0, len(text), MAX):
        await bot.send_message(
            chat_id=TELEGRAM_CHAT_ID,
            text=text[i : i + MAX],
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
        )


# ---------- CORE CHECK LOOP ----------
async def check_all_pages(bot: Bot) -> None:
    log.info("Starting daily check…")
    snapshots = load_snapshots()
    weekly_log = load_weekly_log()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for name, url in PAGES.items():
        try:
            new_text = fetch_page_text(url)
        except Exception as e:
            log.warning(f"Failed to fetch {name}: {e}")
            continue

        new_hash = content_hash(new_text)
        prev = snapshots.get(name, {})
        prev_hash = prev.get("hash")
        prev_text = prev.get("text", "")

        # First time seeing this page — just record, no alert
        if prev_hash is None:
            snapshots[name] = {"hash": new_hash, "text": new_text, "last_checked": today}
            log.info(f"[{name}] initial snapshot stored.")
            continue

        # No change
        if new_hash == prev_hash:
            snapshots[name]["last_checked"] = today
            log.info(f"[{name}] no change.")
            continue

        # Change detected!
        log.info(f"[{name}] CHANGE DETECTED.")
        diff_text = make_diff(prev_text, new_text)
        summary = ai_summary(name, diff_text)

        message = (
            f"🚨 *ToS Update Detected*\n\n"
            f"📄 *Page:* {name}\n"
            f"📅 *Date:* {today}\n"
            f"🔗 [View page]({url})\n\n"
            f"*What changed (AI summary):*\n{summary}\n\n"
            f"*Diff preview:*\n```\n{diff_text[:1500]}\n```"
        )
        await send_telegram(bot, message)

        # Update snapshot + weekly log
        snapshots[name] = {"hash": new_hash, "text": new_text, "last_checked": today}
        weekly_log.append(
            {"date": today, "page": name, "url": url, "summary": summary}
        )

    save_snapshots(snapshots)
    save_weekly_log(weekly_log)
    log.info("Daily check complete.")


# ---------- MONDAY DIGEST ----------
async def send_weekly_digest(bot: Bot) -> None:
    log.info("Sending Monday digest…")
    weekly_log = load_weekly_log()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if not weekly_log:
        msg = (
            f"📬 *Weekly ToS Digest — {today}*\n\n"
            f"✅ No changes detected across any monitored pages this week.\n\n"
            f"Monitored:\n" + "\n".join(f"• {n}" for n in PAGES.keys())
        )
        await send_telegram(bot, msg)
        return

    # Group by page
    grouped = {}
    for entry in weekly_log:
        grouped.setdefault(entry["page"], []).append(entry)

    lines = [f"📬 *Weekly ToS Digest — {today}*\n"]
    lines.append(f"*{len(weekly_log)} change(s) across {len(grouped)} page(s) this week.*\n")

    for page, entries in grouped.items():
        lines.append(f"\n📄 *{page}* ({len(entries)} change(s))")
        for e in entries:
            lines.append(f"  • {e['date']} — {e['summary'][:200]}")
            lines.append(f"    🔗 {e['url']}")

    await send_telegram(bot, "\n".join(lines))

    # Reset log after sending
    save_weekly_log([])
    log.info("Weekly digest sent and log reset.")


# ---------- KEEP-ALIVE WEB SERVER (for free-tier hosts) ----------
app = Flask(__name__)


@app.route("/")
def home():
    return "Meta ToS Monitor Bot is running ✅"


def run_web():
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))


# ---------- MAIN ----------
async def main():
    bot = Bot(token=TELEGRAM_BOT_TOKEN)

    # Send a startup message so you know it's alive
    await send_telegram(
        bot,
        f"🤖 *Meta ToS Monitor Bot started*\n"
        f"Monitoring: {len(PAGES)} pages\n"
        f"Daily check: 08:00 UTC\n"
        f"Weekly digest: Mondays 09:00 UTC",
    )

    # Run one check immediately so first-time snapshots get stored
    await check_all_pages(bot)

    scheduler = AsyncIOScheduler(timezone="UTC")
    # Daily check at 08:00 UTC
    scheduler.add_job(check_all_pages, CronTrigger(hour=8, minute=0), args=[bot])
    # Monday digest at 09:00 UTC
    scheduler.add_job(
        send_weekly_digest,
        CronTrigger(day_of_week="mon", hour=9, minute=0),
        args=[bot],
    )
    scheduler.start()

    log.info("Scheduler started. Bot is live.")
    # Keep the event loop alive forever
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    # Start web keep-alive in a thread (for Replit/Railway pings)
    Thread(target=run_web, daemon=True).start()
    asyncio.run(main())
