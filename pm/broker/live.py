"""Live broker adapter (NOT IMPLEMENTED — deliberately).

To trade real money, implement `Broker` for your broker's API (Zerodha Kite Connect, Upstox,
Dhan, Angel One SmartAPI...). Contract:

* place():  run the same `risk.check_order` gate, then submit the order to the broker, then append
            ORDER_PLACED (with the broker's order id in data.broker_order_id) to the event log.
* modify()/cancel(): mirror to the broker, then log ORDER_MODIFIED / ORDER_CANCELLED.
* sync():   pull the broker's order book and trade book; append FILL / ORDER_REJECTED /
            ORDER_CANCELLED events (actor "engine") for anything new, using broker fill prices and
            the broker's contract-note charges as `costs`. Reconcile holdings against the broker's
            holdings API every EOD and raise an alert on any mismatch.
* Brackets: submit protective stops as broker GTT/OCO orders so they live at the broker even if
            this system is offline.

Everything else (risk policy, journal, analytics, alerts, reports) works unchanged because it is
driven by the same event log.
"""
from __future__ import annotations

from .base import Broker


class LiveBroker(Broker):  # pragma: no cover
    def __init__(self, *a, **kw):
        raise NotImplementedError("Live trading adapter not implemented; see pm/broker/live.py")

    def place(self, *a, **kw): ...
    def modify(self, *a, **kw): ...
    def cancel(self, *a, **kw): ...
    def sync(self, *a, **kw): ...
