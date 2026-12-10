"""Company-name matching: map feed text to NSE symbols without guessing wildly.

Two modes:
  exact(name)       official NSE feeds put the company name in the title → exact normalized match
                    against the whole universe.
  mentions(text)    headlines → matched only against the FOCUS set (holdings, watchlist), by
                    full normalized name, a first word that is unique in the universe, or an alias.
"""
from __future__ import annotations

import re
from collections import Counter

from ..data.universe import Instrument

_SUFFIX = re.compile(r"\b(limited|ltd|pvt|private|inc|corporation|corp)\b")
_PUNCT = re.compile(r"[^a-z0-9 ]+")
_WS = re.compile(r"\s+")


def norm_name(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = _SUFFIX.sub(" ", s)
    s = _PUNCT.sub(" ", s)
    return _WS.sub(" ", s).strip()


def norm_text(s: str) -> str:
    """Lowercase alphanumeric words, legal suffixes kept (aliases like 'ITC Ltd' need them)."""
    s = (s or "").lower().replace("&", " and ")
    return _WS.sub(" ", _PUNCT.sub(" ", s)).strip()


# A very short name ('ITC', 'TCS') is also a common abbreviation (Input Tax Credit, Tax Collected at
# Source), so it only counts when it is followed by a word that makes it a company mention.
CONTEXT = r"(?:s\s+)?(?:ltd|limited|share|shares|stock|stocks|price|results?|q[1-4]|dividend|board|ceo|chairman|md|net|profit|revenue|earnings|agri|cigarettes?|target|rally|falls?|gains?|slumps?|surges?)"


# A company named right after one of these words is usually the counterparty (lender, customer,
# acquirer), not the subject of the headline: "promoter pledges 33% equity to HDFC Bank".
COUNTERPARTY_PREPS = {"to", "from", "with", "for", "by", "via", "lender", "lenders", "loan", "loans"}


def _is_subject(prefix: str) -> bool:
    toks = prefix.split()
    if toks and toks[-1] == "the":
        toks = toks[:-1]
    return not (toks and toks[-1] in COUNTERPARTY_PREPS)


def display_name(name: str) -> str:
    """Name for search queries: legal suffixes removed, original capitalization kept."""
    n = re.sub(r"\b(Limited|Ltd\.?|Pvt\.?|Private)\b", "", name or "", flags=re.I)
    return _WS.sub(" ", n.replace(" .", "")).strip(" .,")


class EntityIndex:
    def __init__(self, universe: dict[str, Instrument], aliases: dict[str, list[str]] | None = None):
        self.universe = universe
        self.by_name: dict[str, str] = {}
        for sym, inst in universe.items():
            self.by_name.setdefault(norm_name(inst.name), sym)
        first = Counter(n.split(" ")[0] for n in self.by_name if n)
        self.first_word: dict[str, str] = {}
        for n, sym in self.by_name.items():
            w = n.split(" ")[0] if n else ""
            if len(w) >= 5 and first[w] == 1 and not universe[sym].is_etf:
                self.first_word[w] = sym
        self.aliases: dict[str, str] = {}
        for sym, names in (aliases or {}).items():
            for a in names:
                self.aliases[norm_text(a)] = sym
        self._patterns: dict[str, re.Pattern] = {}

    def exact(self, name: str) -> str | None:
        return self.by_name.get(norm_name(name))

    def _phrase(self, phrase: str) -> re.Pattern:
        if phrase not in self._patterns:
            self._patterns[phrase] = re.compile(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])")
        return self._patterns[phrase]

    def terms_for(self, symbol: str) -> list[tuple[str, str]]:
        """[(mode, term)]: 'name' = against suffix-stripped text, 'raw' = against raw text, 'strict' = needs context."""
        terms: list[tuple[str, str]] = []
        inst = self.universe.get(symbol)
        if inst:
            n = norm_name(inst.name)
            if len(n.split()) == 1 and len(n) <= 4:
                terms.append(("strict", n))
            elif len(n.split()) >= 2 or len(n) >= 7:
                terms.append(("name", n))
        for a, sym in self.aliases.items():
            if sym != symbol:
                continue
            if len(a.split()) == 1 and len(a) <= 4:
                terms.append(("strict", a))
            else:
                terms.append(("raw", a))
        terms += [("name", w) for w, s in self.first_word.items() if s == symbol]
        return terms

    def mentions_detail(self, text: str, focus: set[str]) -> dict[str, bool]:
        """{symbol: True if mentioned as the subject, False if only as a counterparty}."""
        stripped = " " + norm_name(text) + " "
        raw = " " + norm_text(text) + " "
        found: dict[str, bool] = {}
        for sym in focus:
            for mode, term in self.terms_for(sym):
                if not term:
                    continue
                if mode == "name":
                    hit, hay = self._phrase(term).search(stripped), stripped
                elif mode == "raw":
                    hit, hay = self._phrase(term).search(raw), raw
                else:
                    hit = re.search(r"(?<![a-z0-9])" + re.escape(term) + r"\s+" + CONTEXT + r"(?![a-z0-9])", raw)
                    hay = raw
                if hit:
                    found[sym] = found.get(sym, False) or _is_subject(hay[: hit.start()])
                    break
        return found

    def mentions(self, text: str, focus: set[str]) -> set[str]:
        return set(self.mentions_detail(text, focus))
