"""Configuration and filesystem layout.

Everything is resolved relative to the repository root (or $PM_HOME, which tests use
to run against a temporary copy).
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def _merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": "paper",
    "account": {"name": "paper-pm", "currency": "INR", "starting_capital": 10000},
    "trading": {"paused": False},
    "market": {"timezone": "Asia/Kolkata", "open": "09:15", "close": "15:30", "holidays": []},
    "data": {
        "provider": "yahoo",
        "bar_minutes": 5,
        "eod_source": "nse_bhavcopy",
        "benchmark": "^NSEI",
        "benchmark_broad": "^CRSLDX",
        "volatility_index": "^INDIAVIX",
        "watchlist": [],
    },
    "execution": {
        "slippage_bps": 5,
        "participation_rate": 0.10,
        "limit_requires_trade_through": True,
        "tick_size": 0.05,
        "gtc_days": 365,
    },
    "costs": {
        "brokerage": {"pct": 0.0, "flat": 0.0, "cap": 20.0},
        "stt_pct": 0.1,
        "exchange_txn_pct": 0.00297,
        "sebi_fee_per_crore": 10,
        "stamp_duty_buy_pct": 0.015,
        "gst_pct": 18,
        "dp_charge_per_scrip_day": 15.34,
    },
    "tax": {"stcg_pct": 20, "ltcg_pct": 12.5, "ltcg_exemption": 125000, "ltcg_holding_days": 365},
    "alerts": {
        "telegram": True,
        "holding_move_pct": 5,
        "escalate_move_pct": 7,
        "portfolio_drop_pct": 3,
        "index_drop_pct": 2.5,
        "near_stop_pct": 2,
        "stale_data_minutes": 40,
    },
    "escalation": {
        "enabled": True,
        "max_per_day": 4,
        "min_gap_minutes": 60,
        "beta_header": "experimental-cc-routine-2026-04-01",
    },
    "dashboard": {"google_sheet_id": ""},
    "git": {"session_author_name": "Claude", "session_author_email": ""},
}

DEFAULT_POLICY: dict[str, Any] = {
    "profile": {},
    "instruments": {
        "stocks": True,
        "etfs": True,
        "derivatives": False,
        "short_selling": False,
        "leverage": False,
        "universe_files": ["nifty500.csv", "etfs.csv"],
        "blacklist": [],
        "min_price": 20,
        "min_avg_traded_value_cr": 5,
    },
    "allocation": {
        "core_etf_target_pct": 40,
        "satellite_target_pct": 55,
        "cash_target_pct": 5,
        "rebalance_band_pct": 10,
    },
    "risk": {
        "max_position_pct": 25,
        "max_etf_position_pct": 50,
        "max_sector_pct": 40,
        "min_cash_pct": 2,
        "max_order_value_pct": 30,
        "require_stop_loss": True,
        "allow_stop_widening": False,
        "stop_required_for_etfs": False,
        "max_risk_per_trade_pct": 2.0,
        "max_orders_per_day": 8,
        "max_buys_per_week": 6,
        "cooldown_days_after_stopout": 10,
        "drawdown_brake_pct": 15,
        "max_positions": 10,
    },
}


@dataclass
class Paths:
    root: Path

    @property
    def config(self) -> Path: return self.root / "config"
    @property
    def universe(self) -> Path: return self.config / "universe"
    @property
    def state(self) -> Path: return self.root / "state"
    @property
    def events(self) -> Path: return self.state / "events.jsonl"
    @property
    def alerts_log(self) -> Path: return self.state / "alerts.jsonl"
    @property
    def nav(self) -> Path: return self.state / "nav.csv"
    @property
    def snapshot(self) -> Path: return self.state / "snapshot.json"
    @property
    def watcher_state(self) -> Path: return self.state / "watcher_state.json"
    @property
    def status_md(self) -> Path: return self.root / "STATUS.md"
    @property
    def reports(self) -> Path: return self.root / "reports"
    @property
    def journal(self) -> Path: return self.root / "journal"
    @property
    def research(self) -> Path: return self.root / "research"
    @property
    def exports(self) -> Path: return self.root / "exports"
    @property
    def cache(self) -> Path: return self.root / ".cache"


@dataclass
class Ctx:
    root: Path
    settings: dict
    policy: dict

    @property
    def paths(self) -> Paths:
        return Paths(self.root)


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def get_ctx(root: str | Path | None = None) -> Ctx:
    root = Path(root or os.environ.get("PM_HOME") or DEFAULT_ROOT).resolve()
    settings = _merge(DEFAULT_SETTINGS, _load_yaml(root / "config" / "settings.yaml"))
    policy = _merge(DEFAULT_POLICY, _load_yaml(root / "config" / "policy.yaml"))
    return Ctx(root=root, settings=settings, policy=policy)
