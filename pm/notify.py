"""Outbound notifications: Telegram (to the human) and escalation (wakes the Claude PM via a
Claude Code scheduled task's API trigger). Both are no-ops when their secrets are absent."""
from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger(__name__)


def telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def send_telegram(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        log.info("[telegram disabled] %s", text)
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True},
                          timeout=20)
        if r.status_code != 200:
            log.warning("telegram HTTP %s: %s", r.status_code, r.text[:200])
        return r.status_code == 200
    except Exception as exc:
        log.warning("telegram failed: %s", exc)
        return False


def escalation_configured() -> bool:
    return bool(os.environ.get("CLAUDE_ROUTINE_FIRE_URL") and os.environ.get("CLAUDE_ROUTINE_TOKEN"))


def escalate(text: str, beta_header: str) -> dict | None:
    """POST to the Claude Code scheduled task's /fire endpoint; `text` reaches the PM session as an
    untrusted payload block, which its prompt tells it how to handle."""
    url, token = os.environ.get("CLAUDE_ROUTINE_FIRE_URL"), os.environ.get("CLAUDE_ROUTINE_TOKEN")
    if not (url and token):
        log.info("[escalation disabled] %s", text)
        return None
    try:
        r = requests.post(url, json={"text": text[:8000]}, timeout=30, headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": beta_header,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        })
        if r.status_code >= 300:
            log.warning("escalation HTTP %s: %s", r.status_code, r.text[:300])
            return None
        return r.json()
    except Exception as exc:
        log.warning("escalation failed: %s", exc)
        return None
