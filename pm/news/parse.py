"""Safe feed parsing: bounded XML, tolerant dates, aggressive text sanitization.

Everything in a feed is written by a third party. Nothing from it is ever treated as an
instruction: text is stripped of markup, control characters and angle brackets, and length-capped.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

from ..clock import IST

ATOM = "{http://www.w3.org/2005/Atom}"
_TAG = re.compile(r"<[^>]*>")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩﻿]")
_WS = re.compile(r"\s+")

DATE_FORMATS = [
    "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S",
    "%d %b, %Y %z", "%d %b %Y %H:%M:%S",
]


class FeedError(ValueError):
    pass


def sanitize(text: str | None, max_len: int = 300) -> str:
    if not text:
        return ""
    t = html.unescape(str(text))
    t = _TAG.sub(" ", t)
    t = t.replace("<", " ").replace(">", " ")
    t = _CTRL.sub(" ", t)
    t = _WS.sub(" ", t).strip()
    return t if len(t) <= max_len else t[: max_len - 1].rstrip() + "…"


def safe_xml(content: bytes, max_bytes: int = 3_000_000) -> ET.Element:
    if len(content) > max_bytes:
        raise FeedError(f"response too large ({len(content)} bytes)")
    head = content[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in content.upper():
        raise FeedError("DOCTYPE/ENTITY declarations are not accepted")
    try:
        return ET.fromstring(content)
    except ET.ParseError as exc:
        raise FeedError(f"not valid XML: {exc}") from exc


def _text(el: ET.Element, *names: str) -> str:
    for n in names:
        c = el.find(n)
        if c is not None and (c.text or "").strip():
            return c.text.strip()
    return ""


def parse_feed(content: bytes, max_items: int = 200, max_bytes: int = 3_000_000) -> list[dict]:
    """RSS 2.0 or Atom → list of raw dicts {title, link, summary, published, guid}."""
    root = safe_xml(content, max_bytes)
    out = []
    items = root.findall(".//item") or root.findall(f".//{ATOM}entry")
    for it in items[:max_items]:
        link = _text(it, "link")
        if not link:
            a = it.find(f"{ATOM}link")
            link = (a.get("href") if a is not None else "") or ""
        out.append({
            "title": _text(it, "title", f"{ATOM}title"),
            "link": link,
            "summary": _text(it, "description", f"{ATOM}summary", f"{ATOM}content"),
            "published": _text(it, "pubDate", f"{ATOM}updated", f"{ATOM}published"),
            "guid": _text(it, "guid", f"{ATOM}id"),
        })
    return out


def parse_date(s: str | None) -> datetime | None:
    """Parse the many date styles in Indian feeds. Naive values are taken as IST."""
    if not s or not s.strip():
        return None
    s = s.strip()
    dt = None
    try:
        dt = parsedate_to_datetime(s)          # RFC 822 (Google, ET, RBI, BSE)
    except (TypeError, ValueError):
        pass
    if dt is None:
        for fmt in DATE_FORMATS:
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                continue
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
