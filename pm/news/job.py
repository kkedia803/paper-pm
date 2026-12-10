"""The news job: fetch → parse → match → classify → dedupe → store → digest → alerts."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml

from ..alerts import Alert
from ..clock import iso, now_ist, parse_ts
from ..config import Ctx
from ..data.universe import load_universe
from ..events import EventStore, dumps
from ..notify import escalate, send_telegram
from ..state import replay
from ..watcher import _escalation_allowed, load_ws, save_ws
from .calendar import refresh_calendar, upcoming
from .classify import Classifier
from .digest import render_digest
from .entities import EntityIndex, display_name
from .sources import build_sources, fetch_all, make_fetcher, to_item
from .store import NewsStore

log = logging.getLogger(__name__)


def load_news_cfg(ctx: Ctx) -> dict:
    p = ctx.root / "config" / "news.yaml"
    if not p.exists():
        raise FileNotFoundError("config/news.yaml not found")
    return yaml.safe_load(p.read_text())


def read_watchlist(ctx: Ctx) -> set[str]:
    syms = {s.upper() for s in ctx.settings["data"].get("watchlist", [])}
    f = ctx.paths.research / "watchlist.txt"
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.split("#")[0].strip().upper()
            if line and line.replace("&", "").replace("-", "").isalnum():
                syms.add(line)
    return syms


def _alerts_for(new_items: list[dict], holdings: set[str], now: datetime, cfg: dict) -> list[tuple[Alert, dict]]:
    max_age = cfg["limits"].get("alert_max_age_hours", 36) * 3600
    out = []
    for it in new_items:
        mine = set(it["symbols"]) & holdings
        if not mine:
            continue
        when = parse_ts(it.get("published_at") or it["fetched_at"])
        if (now - when).total_seconds() > max_age:
            continue
        label = ",".join(sorted(mine))
        if it["severity"] >= 3:
            out.append((Alert(f"news:{it['id']}", "high",
                              f"NEWS RED FLAG {label}: {it['title']} [{','.join(it['categories'])}] ({it.get('publisher') or it['source']}, id {it['id']})",
                              escalate=True), it))
        elif it["kind"] == "filing" and it["severity"] >= 2:
            out.append((Alert(f"news:{it['id']}", "info",
                              f"FILING {label}: {it['summary'][:140] or it['title']} [{','.join(it['categories'])}] (id {it['id']})"), it))
    return out[: cfg["limits"].get("max_alerts_per_run", 5)]


def run_news(ctx: Ctx, now: datetime | None = None, provider=None, fetcher: Callable[[str], bytes] | None = None,
             notify: bool = True, commit: bool = False, dry_run: bool = False) -> dict:
    now = now or now_ist()
    cfg = load_news_cfg(ctx)
    result = {"new_items": 0, "alerts": [], "sources_ok": 0, "sources_total": 0, "error": None}
    if not cfg.get("enabled", True):
        result["error"] = "news layer disabled in config/news.yaml"
        return result
    lim = cfg["limits"]
    store = NewsStore(ctx.paths.state / "news")
    state = replay(EventStore(ctx.paths.events).load(), ltcg_days=ctx.settings["tax"]["ltcg_holding_days"])
    holdings, watch = set(state.positions()), read_watchlist(ctx)
    focus = holdings | watch

    universe = load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])
    index = EntityIndex(universe, cfg.get("aliases"))
    clf = Classifier(cfg)

    targets = [(s, display_name(universe[s].name)) for s in sorted(holdings) + sorted(watch - holdings)
               if s in universe and not universe[s].is_etf][: lim.get("google_queries_max", 12)]
    sources = build_sources(cfg, targets)
    fetcher = fetcher or make_fetcher(lim)
    fetched = fetch_all(sources, fetcher, lim)

    health = store.load_health()
    recent = store.load_recent(now, days=3)
    seen_ids = {i["id"] for i in recent}
    seen_story = {(i["story"], i["kind"]) for i in recent if i["kind"] != "filing"}
    new_items: list[dict] = []
    ok = 0
    for src, raws, err in fetched:
        h = health.setdefault(src.id, {"fails": 0, "ok_last": None, "err_last": None, "items": 0})
        if raws is None:
            h["fails"] += 1
            h["err_last"] = err
            continue
        ok += 1
        h.update(fails=0, ok_last=iso(now), items=len(raws))
        for raw in raws:
            it = to_item(src, raw, now, index, clf, focus, set(universe), lim, cfg.get("feed_overrides"))
            if it is None or it["id"] in seen_ids:
                continue
            if it["kind"] != "filing" and (it["story"], it["kind"]) in seen_story:
                continue
            seen_ids.add(it["id"])
            seen_story.add((it["story"], it["kind"]))
            new_items.append(it)
    result.update(sources_ok=ok, sources_total=len(sources), new_items=len(new_items))
    if ok == 0:
        result["error"] = "every source failed; previous digest kept"
        if not dry_run:
            store.save_health(health)
        return result

    cal_cfg = cfg["sources"].get("calendar", {})
    events = []
    if cal_cfg.get("enabled") and provider is not None:
        eq = sorted(s for s in focus if s in universe and not universe[s].is_etf)
        cal = refresh_calendar(provider, eq, store, now, cal_cfg.get("refresh_hours", 20))
        events = upcoming(cal, focus, now.date(), cal_cfg.get("soon_days", 7))

    all_items = recent + new_items
    digest = render_digest(all_items, holdings, watch, events, health, now, cfg, ok, len(sources))
    alerts = _alerts_for(new_items, holdings, now, cfg)

    if not dry_run:
        store.append(new_items, now)
        store.prune(now, lim.get("retention_days", 30))
        store.save_health(health)
        (store.dir / "digest.md").write_text(digest)

    ws = load_ws(ctx)
    fresh = [(a, it) for a, it in alerts if a.key not in ws["alert_keys"]]
    if notify and fresh and ctx.settings["alerts"].get("telegram", True):
        send_telegram(f"[paper-pm news {now:%d %b %H:%M}]\n" + "\n".join(("🔴 " if a.severity == "high" else "• ") + a.text for a, _ in fresh))
    to_escalate = [(a, it) for a, it in fresh if a.escalate]
    cfg_esc = ctx.settings["escalation"]
    if notify and to_escalate and cfg_esc.get("enabled") and _escalation_allowed(ws, now, cfg_esc):
        payload = {"reason": "news red flag on a holding", "as_of": iso(now),
                   "items": [{"id": it["id"], "symbols": it["symbols"], "title": it["title"], "categories": it["categories"],
                              "source": it.get("publisher") or it["source"], "link": it["link"]} for _, it in to_escalate],
                   "holdings": sorted(holdings), "digest": "state/news/digest.md"}
        if escalate(json.dumps(payload), cfg_esc["beta_header"]) is not None:
            ws.setdefault("escalations", []).append(iso(now))

    # A broad source outage is reported once a day.
    failing = [k for k, v in health.items() if v.get("fails", 0) >= 3]
    if notify and health and len(failing) / len(health) > 0.5 and ws.get("news_health_alert") != now.date().isoformat():
        send_telegram(f"[paper-pm news] {len(failing)}/{len(health)} sources failing for 3+ runs; digest may be stale.")
        ws["news_health_alert"] = now.date().isoformat()
    if not dry_run:
        for a, _ in fresh:
            ws["alert_keys"][a.key] = now.date().isoformat()
        save_ws(ctx, ws)
        if commit:
            from ..ops.gitsync import commit_state
            commit_state(ctx, f"news {now:%Y-%m-%d %H:%M} IST: {len(new_items)} new, {len(fresh)} alerts, {ok}/{len(sources)} sources")
    result["alerts"] = [a.text for a, _ in fresh]
    result["digest_chars"] = len(digest)
    return result
