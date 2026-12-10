"""Market clock: IST time handling and NSE session boundaries."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OPEN = time(9, 15)
CLOSE = time(15, 30)


def now_ist() -> datetime:
    return datetime.now(IST)


def to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def parse_ts(s: str | datetime) -> datetime:
    if isinstance(s, datetime):
        return to_ist(s)
    return to_ist(datetime.fromisoformat(s.replace("Z", "+00:00")))


def iso(dt: datetime) -> str:
    return to_ist(dt).isoformat(timespec="seconds")


def session_open(d: date) -> datetime:
    return datetime.combine(d, OPEN, tzinfo=IST)


def session_close(d: date) -> datetime:
    return datetime.combine(d, CLOSE, tzinfo=IST)


def is_weekday(d: date) -> bool:
    return d.weekday() < 5


def is_trading_day(d: date, holidays: list[str] | None = None) -> bool:
    return is_weekday(d) and d.isoformat() not in set(holidays or [])


def next_trading_day(d: date, holidays: list[str] | None = None) -> date:
    d = d + timedelta(days=1)
    while not is_trading_day(d, holidays):
        d += timedelta(days=1)
    return d


def prev_trading_day(d: date, holidays: list[str] | None = None) -> date:
    d = d - timedelta(days=1)
    while not is_trading_day(d, holidays):
        d -= timedelta(days=1)
    return d


def last_completed_session(now: datetime, holidays: list[str] | None = None) -> date:
    """The most recent session whose close has passed (EOD jobs may run late, even next morning)."""
    now = to_ist(now)
    today = now.date()
    if is_trading_day(today, holidays) and now >= session_close(today):
        return today
    return prev_trading_day(today, holidays)


def market_phase(now: datetime, holidays: list[str] | None = None) -> str:
    """'pre' | 'open' | 'post' | 'closed' (non-trading day)."""
    now = to_ist(now)
    if not is_trading_day(now.date(), holidays):
        return "closed"
    if now < session_open(now.date()):
        return "pre"
    if now < session_close(now.date()):
        return "open"
    return "post"


def order_session_date(placed_at: datetime, holidays: list[str] | None = None) -> date:
    """The session a DAY order is valid for (orders placed after close/before open roll forward,
    like an after-market order)."""
    placed_at = to_ist(placed_at)
    d = placed_at.date()
    if is_trading_day(d, holidays) and placed_at < session_close(d):
        return d
    return next_trading_day(d, holidays)
