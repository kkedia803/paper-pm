"""Transparent keyword triage (rules live in config/news.yaml). Not a model, not a signal."""
from __future__ import annotations

import re


class Classifier:
    def __init__(self, cfg: dict):
        self.rules = [(r["category"], int(r["severity"]), re.compile(r["pattern"], re.I)) for r in cfg.get("rules", [])]
        pol = cfg.get("polarity", {})
        self.neg = [w.lower() for w in pol.get("negative", [])]
        self.pos = [w.lower() for w in pol.get("positive", [])]
        self.themes = {k: re.compile(v, re.I) for k, v in cfg.get("themes", {}).items()}

    def classify(self, text: str, kind: str = "news") -> tuple[list[str], int]:
        cats, sev = [], 1
        for cat, s, rx in self.rules:
            if rx.search(text):
                cats.append(cat)
                if cat == "listicle_noise":
                    return [cat], 0
                sev = max(sev, s)
        # Official filings that declare results or an outcome are at least "material".
        if kind == "filing" and sev < 2 and re.search(r"\b(result|outcome|dividend|buy-?back)\b", text, re.I):
            sev = 2
        return cats, sev

    def polarity(self, text: str) -> str:
        t = " " + re.sub(r"[^a-z0-9 ]+", " ", text.lower()) + " "
        n = sum(1 for w in self.neg if f" {w} " in t)
        p = sum(1 for w in self.pos if f" {w} " in t)
        return "neg" if n > p else "pos" if p > n else "neu"

    def themes_of(self, text: str) -> list[str]:
        return [k for k, rx in self.themes.items() if rx.search(text)]
