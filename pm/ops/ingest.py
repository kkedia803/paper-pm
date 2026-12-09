"""Ingest: validate and merge the PM agent's `claude/*` branches into main.

Guarantees enforced here (defence in depth on top of the CLI's own risk gate):
  1. Path allowlist — the agent may only touch the event log, journal/, research/ and
     reports/weekly/. Code, config and policy changes are refused (they need a human PR).
  2. Append-only — existing event lines may not be modified or removed.
  3. Event whitelist — the agent may only create order placement/modification/cancellation,
     pause and note events (never fills, deposits, corporate actions or resume).
  4. No back-dating — event timestamps must be recent, so no order can be "placed in the past"
     to exploit prices that are already known.
  5. Risk policy — every new BUY is re-checked against policy.yaml with the current state;
     violations are recorded as ORDER_REJECTED, invalid modifications/cancels are dropped and
     noted. Nothing the agent writes can bypass the policy.
"""
from __future__ import annotations

import fnmatch
import json
import logging
from datetime import datetime, timedelta

from ..clock import iso, now_ist, parse_ts
from ..config import Ctx
from ..data.universe import load_universe
from ..events import AGENT_EVENT_TYPES, EventStore, dumps, make_event, parse_lines
from ..notify import send_telegram
from ..portfolio import read_nav
from ..risk import check_order, validate_shape
from ..state import replay
from .gitsync import git

log = logging.getLogger(__name__)

ALLOWED_PATHS = ["state/events.jsonl", "journal/*", "research/*", "reports/weekly/*"]
EVENTS = "state/events.jsonl"
MAX_EVENT_AGE = timedelta(minutes=45)
MAX_EVENT_FUTURE = timedelta(minutes=5)


def path_allowed(p: str) -> bool:
    return any(fnmatch.fnmatch(p, pat) for pat in ALLOWED_PATHS)


def _show(ctx: Ctx, ref: str, path: str) -> list[str]:
    r = git(ctx, "show", f"{ref}:{path}", check=False)
    return r.stdout.splitlines() if r.returncode == 0 else []


def validate_new_events(base_lines: list[str], branch_lines: list[str], now: datetime) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    base = {l.strip() for l in base_lines if l.strip()}
    branch = [l.strip() for l in branch_lines if l.strip()]
    branch_set = set(branch)
    if base - branch_set:
        errors.append(f"{len(base - branch_set)} existing event line(s) were modified or removed (log is append-only)")
    new = []
    for line in branch:
        if line in base:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"unparseable event line: {line[:80]}")
            continue
        if ev.get("actor") not in ("pm", "user"):
            errors.append(f"{ev.get('id')}: actor '{ev.get('actor')}' not allowed from agent branch")
            continue
        if ev.get("type") not in AGENT_EVENT_TYPES:
            errors.append(f"{ev.get('id')}: event type {ev.get('type')} not allowed from agent branch")
            continue
        try:
            ts = parse_ts(ev["ts"])
        except Exception:
            errors.append(f"{ev.get('id')}: bad timestamp")
            continue
        if ts < now - MAX_EVENT_AGE or ts > now + MAX_EVENT_FUTURE:
            errors.append(f"{ev.get('id')}: timestamp {ev['ts']} outside allowed window (back-dating guard)")
            continue
        new.append(ev)
    return new, errors


def _vet_against_policy(ctx: Ctx, events_main: list[dict], new: list[dict], now: datetime) -> tuple[list[dict], list[str]]:
    """Apply new agent events one by one on top of main's state; return the events to write."""
    s = ctx.settings
    state = replay(events_main, ltcg_days=s["tax"]["ltcg_holding_days"])
    snap = json.loads(ctx.paths.snapshot.read_text()) if ctx.paths.snapshot.exists() else {}
    prices = {p["symbol"]: p["last"] for p in snap.get("positions", [])}
    universe = load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])
    nav_rows = read_nav(ctx.paths.nav)
    peak = max([r["nav"] for r in nav_rows] + ([state.deposits] if state.deposits else []), default=None)
    out, notes = [], []
    for ev in sorted(new, key=lambda e: (parse_ts(e["ts"]), e["id"])):
        d = ev["data"]
        if ev["type"] == "ORDER_PLACED":
            errs = validate_shape(d)
            if not errs and d["side"] == "BUY":
                price = d.get("ref_price") or prices.get(d["symbol"])
                res = check_order(state, d, price=price, prices={**prices, d["symbol"]: price} if price else prices,
                                  universe=universe, settings=s, policy=ctx.policy, now=parse_ts(ev["ts"]),
                                  peak_nav=peak, adv_cr=None)
                errs = res.errors
            if not errs and d["side"] == "SELL" and d["type"] != "TRAIL" and int(d["qty"]) > state.position_qty(d["symbol"]):
                errs = [f"sell {d['qty']} > held {state.position_qty(d['symbol'])}"]
            state.apply(ev)
            out.append(ev)
            if errs:
                # strictly after the placement so replay always orders it second
                rej = make_event("ORDER_REJECTED", "engine", {"order_id": d["order_id"],
                                 "reason": "rejected at ingest: " + "; ".join(errs)},
                                 ts=parse_ts(ev["ts"]) + timedelta(seconds=1))
                state.apply(rej)
                out.append(rej)
                notes.append(f"REJECTED {d.get('side')} {d.get('qty')} {d.get('symbol')}: {'; '.join(errs)}")
        elif ev["type"] == "ORDER_MODIFIED":
            o = state.orders.get(d.get("order_id"))
            ch = d.get("changes", {})
            bad = None
            if o is None or not o.is_open:
                bad = "order not open"
            elif (o.side == "SELL" and o.type in ("SLM", "SL", "TRAIL")
                  and not ctx.policy["risk"].get("allow_stop_widening", False)
                  and (("trigger" in ch and float(ch["trigger"]) < (o.trigger or 0))
                       or ("trail_pct" in ch and float(ch["trail_pct"]) > (o.trail_pct or 0)))):
                bad = "stop widening forbidden by policy"
            if bad:
                notes.append(f"DROPPED modification of {d.get('order_id')}: {bad}")
                out.append(make_event("NOTE", "system", {"text": f"ingest dropped {ev['id']}: {bad}"}, ts=now))
            elif state.apply(ev):
                out.append(ev)
        else:
            if state.apply(ev):
                out.append(ev)
            else:
                notes.append(f"DROPPED {ev['type']} {ev['id']}: invalid for current state")
    return out, notes


def ingest_branch(ctx: Ctx, ref: str, now: datetime, dry_run: bool = False) -> dict:
    base = git(ctx, "merge-base", "HEAD", ref).stdout.strip()
    changed = [p for p in git(ctx, "diff", "--name-only", base, ref).stdout.split() if p]
    result = {"ref": ref, "changed": changed, "merged": False, "notes": []}
    if not changed:
        result["notes"].append("nothing new")
        return result
    bad_paths = [p for p in changed if not path_allowed(p)]
    if bad_paths:
        result["notes"].append(f"refused: paths outside allowlist {bad_paths} — needs a human-reviewed PR")
        return result
    new, errors = [], []
    if EVENTS in changed:
        new, errors = validate_new_events(_show(ctx, base, EVENTS), _show(ctx, ref, EVENTS), now)
    if errors:
        result["notes"].extend(errors)
        return result
    if dry_run:
        result["notes"].append(f"would merge {len(changed)} file(s), {len(new)} event(s)")
        return result
    r = git(ctx, "merge", "--no-ff", "--no-commit", ref, check=False)
    if r.returncode != 0:
        git(ctx, "merge", "--abort", check=False)
        result["notes"].append(f"merge conflict: {r.stdout.strip()[-300:]}")
        return result
    if EVENTS in changed:
        main_lines = _show(ctx, "HEAD", EVENTS)
        events_main = parse_lines(main_lines)
        vetted, notes = _vet_against_policy(ctx, events_main, new, now)
        result["notes"].extend(notes)
        path = ctx.root / EVENTS
        path.write_text("".join(l + "\n" for l in main_lines if l.strip()) + "".join(dumps(e) + "\n" for e in vetted))
        git(ctx, "add", EVENTS)
    git(ctx, "commit", "-m", f"ingest {ref.split('/', 2)[-1]}: {len(new)} agent event(s)"
                             + (f"; {len(result['notes'])} note(s)" if result["notes"] else ""), check=False)
    result["merged"] = True
    return result


def ingest_all(ctx: Ctx, dry_run: bool = False, push: bool = True, notify: bool = True) -> list[dict]:
    now = now_ist()
    git(ctx, "fetch", "origin", "+refs/heads/claude/*:refs/remotes/origin/claude/*", "--prune", check=False)
    refs = [r for r in git(ctx, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/claude").stdout.split() if r]
    results = []
    for ref in sorted(refs):
        res = ingest_branch(ctx, ref, now, dry_run=dry_run)
        results.append(res)
        log.info("ingest %s: %s", ref, res)
    merged = [r for r in results if r["merged"]]
    if dry_run or not push:
        return results
    if merged:
        r = git(ctx, "push", "origin", "HEAD:main", check=False)
        if r.returncode != 0:
            raise RuntimeError(f"push after ingest failed: {r.stderr}")
    for res in results:
        name = res["ref"].split("/", 1)[1]           # origin/claude/x -> claude/x
        if res["merged"] or res["notes"] == ["nothing new"]:
            git(ctx, "push", "origin", "--delete", name, check=False)
        else:
            # Park refused work for human review (and so it isn't re-alerted every run).
            sha = git(ctx, "rev-parse", res["ref"]).stdout.strip()
            git(ctx, "push", "origin", f"{sha}:refs/heads/refused/{name}", check=False)
            git(ctx, "push", "origin", "--delete", name, check=False)
    msgs = [f"{'merged' if r['merged'] else 'REFUSED'} {r['ref']}: " + "; ".join(r["notes"])
            for r in results if r["notes"] and r["notes"] != ["nothing new"]]
    if notify and msgs:
        send_telegram("[paper-pm ingest]\n" + "\n".join(msgs))
    return results
