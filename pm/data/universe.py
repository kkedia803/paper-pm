"""Tradable universe: union of the CSVs listed in policy.instruments.universe_files."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Instrument:
    symbol: str
    name: str
    sector: str
    is_etf: bool
    source: str


def load_universe(universe_dir: Path, files: list[str]) -> dict[str, Instrument]:
    out: dict[str, Instrument] = {}
    for fname in files:
        path = universe_dir / fname
        if not path.exists():
            continue
        with path.open() as fh:
            for row in csv.DictReader(fh):
                sym = (row.get("Symbol") or "").strip().upper()
                if not sym:
                    continue
                industry = (row.get("Industry") or "").strip()
                is_etf = industry.startswith("ETF") or fname.startswith("etf")
                out.setdefault(sym, Instrument(sym, (row.get("Company Name") or "").strip(),
                                               industry or "Unknown", is_etf, fname))
    return out
