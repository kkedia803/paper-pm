"""Source registry, bounded fetching, and conversion of raw feed entries into stored items."""
from __future__ import annotations

import hashlib
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

import requests

from ..clock import iso
from .classify import Classifier
from .entities import EntityIndex, display_name, norm_name
from .parse import parse_date, parse_feed, sanitize

UA = {"User-Agent": "paper-pm-news/1.0 (personal paper-trading research)"}
_PUBLISHER = re.compile(r"^(?P<title>.*\S)\s+-\s+(?P<pub>[^-]{2,45})$")


@dataclass
class Source:
    id: str
    name: str
    kind: str                 # filing | news | regulator | google
    url: str
    symbol_hint: str | None = None


def build_sources(cfg: dict, google_targets: list[tuple[str, str]]) -> list[Source]:
    s = cfg["sources"]
    out: list[Source] = []
    base = s["nse"]["base"]
    for f in s["nse"]["feeds"]:
        out.append(Source(f"nse:{f}", f"NSE {f.replace('_', ' ')}", "filing", f"{base}{f}.xml"))
    for i, m in enumerate(s.get("market_news", [])):
        out.append(Source(f"news:{i}:{m['name']}", m["name"], "news", m["url"]))
    for i, m in enumerate(s.get("regulators", [])):
        out.append(Source(f"reg:{i}:{m['name']}", m["name"], "regulator", m["url"]))
    g = s.get("google_news", {})
    if g.get("enabled"):
        for sym, name in google_targets:
            term = f'"{name} Ltd" OR "{name} Limited"' if len(name) <= 4 else f'"{name}"'
            q = urllib.parse.quote(f'{term} when:{g.get("window", "3d")}')
            url = f"https://news.google.com/rss/search?q={q}&hl={g.get('lang', 'en-IN')}&gl={g.get('region', 'IN')}&ceid={g.get('region', 'IN')}:en"
            out.append(Source(f"google:{sym}", f"Google News ({sym})", "google", url, symbol_hint=sym))
    return out


def make_fetcher(limits: dict) -> Callable[[str], bytes]:
    timeout, cap = limits.get("timeout_s", 15), limits.get("max_bytes", 3_000_000)

    def fetch(url: str) -> bytes:
        with requests.get(url, headers=UA, timeout=timeout, stream=True) as r:
            r.raise_for_status()
            data = bytearray()
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > cap:
                    raise ValueError(f"response exceeds {cap} bytes")
            return bytes(data)
    return fetch


def fetch_all(sources: list[Source], fetcher: Callable[[str], bytes], limits: dict) -> list[tuple[Source, list[dict] | None, str | None]]:
    """Fetch every source independently. A failure never aborts the run."""
    def one(src: Source):
        try:
            raws = parse_feed(fetcher(src.url), limits.get("max_items_per_feed", 200), limits.get("max_bytes", 3_000_000))
            return src, raws, None
        except Exception as exc:                                  # noqa: BLE001 (isolate any source failure)
            return src, None, sanitize(f"{type(exc).__name__}: {exc}", 160)
    with ThreadPoolExecutor(max_workers=limits.get("workers", 6)) as ex:
        return list(ex.map(one, sources))


def story_key(text: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return hashlib.sha1(re.sub(r"\s+", " ", t).strip().encode()).hexdigest()[:12]


def to_item(src: Source, raw: dict, now: datetime, index: EntityIndex, clf: Classifier, focus: set[str],
            universe_syms: set[str], limits: dict, overrides: dict | None = None) -> dict | None:
    title = sanitize(raw.get("title"), 220)
    summary = sanitize(raw.get("summary"), 320)
    if not title:
        return None
    pub = parse_date(raw.get("published"))
    max_age = timedelta(hours=limits.get("item_max_age_hours", 72))
    if pub and now - pub > max_age:
        return None
    publisher, headline = "", title
    if src.kind in ("news", "google"):
        m = _PUBLISHER.match(title)
        if m:
            headline, publisher = m.group("title"), m.group("pub").strip()
    text = f"{headline}. {summary}" if summary and src.kind != "google" else headline

    symbols: set[str] = set()
    detail: dict[str, bool] = {}
    if src.kind == "filing":
        sym = index.exact(title)
        if sym:
            symbols.add(sym)
        elif not index.mentions(text, focus):
            return None                     # company outside our universe
        symbols |= index.mentions(text, focus) if not symbols else set()
    elif src.kind == "google":
        detail = index.mentions_detail(text, {src.symbol_hint}) if src.symbol_hint else {}
        if not detail:
            return None                     # the query returned something that doesn't name the company
        symbols.add(src.symbol_hint)
    else:
        detail = index.mentions_detail(text, focus)
        symbols = set(detail)

    cats, sev = clf.classify(text, "filing" if src.kind == "filing" else src.kind)
    if src.kind in ("news", "google") and sev >= 3 and symbols and not any(detail.get(x, True) for x in symbols):
        sev = 2                                    # named only as a counterparty (lender, customer): not a red flag for them
        cats.append("counterparty_mention")
    themes = clf.themes_of(text) if src.kind != "filing" else []
    ov = (overrides or {}).get(src.id.split(":", 1)[-1], {}) if src.kind == "filing" else {}
    if ov:
        if ov.get("add_category") and ov["add_category"] not in cats:
            cats.append(ov["add_category"])
        sev = max(sev, ov.get("min_severity", 0))
        sev = min(sev, ov.get("max_severity", 3))
    if src.kind == "regulator" and not (symbols or themes):
        return None                         # an order against an individual, a circular on something unrelated
    if src.kind == "news" and not (symbols or themes):
        return None
    if src.kind == "filing" and not (symbols & focus) and sev < 2:
        return None                         # routine filing of a non-focus company
    if sev == 0:
        return None

    basis = raw.get("guid") or raw.get("link") or f"{title}|{raw.get('published')}"
    item_id = hashlib.sha1(f"{src.id}|{basis}|{summary[:60] if src.kind == 'filing' else ''}".encode()).hexdigest()[:14]
    return {
        "id": item_id,
        "feed": src.id,
        "source": src.name,
        "kind": "filing" if src.kind == "filing" else ("regulator" if src.kind == "regulator" else "news"),
        "publisher": publisher,
        "title": headline if src.kind != "filing" else title,
        "summary": summary if src.kind == "filing" else "",
        # Google News links are long JavaScript redirects the PM cannot open: store none, verify by search.
        "link": (raw.get("link") or "")[:300] if src.kind != "google" and (raw.get("link") or "").startswith("http") else "",
        "published_at": iso(pub) if pub else None,
        "fetched_at": iso(now),
        "symbols": sorted(symbols),
        "categories": sorted(set(cats)),
        "severity": sev,
        "polarity": clf.polarity(text),
        "themes": themes,
        "story": story_key(norm_name(headline) if src.kind != "filing" else f"{title} {summary[:120]}"),
    }
