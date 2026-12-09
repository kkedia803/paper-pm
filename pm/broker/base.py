"""Broker interface. The PM (CLI / agent) only ever talks to a Broker, so switching from paper to a
live broker is a configuration change plus an adapter — no change to strategy or risk code."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from ..risk import RiskResult


class Broker(ABC):
    @abstractmethod
    def place(self, req: dict, *, actor: str = "pm", dry_run: bool = False) -> tuple[str | None, RiskResult]:
        """Risk-check and submit an order. Returns (order_id or None if blocked, risk result)."""

    @abstractmethod
    def modify(self, order_id: str, changes: dict, reason: str, *, actor: str = "pm") -> RiskResult: ...

    @abstractmethod
    def cancel(self, order_id: str, reason: str, *, actor: str = "pm") -> RiskResult: ...

    @abstractmethod
    def sync(self, now: datetime) -> list[dict]:
        """Bring order/fill state up to date (paper: run the matching engine; live: pull broker fills)."""
