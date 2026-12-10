"""Official NSE end-of-day data (bhavcopy) and index constituent lists."""
from __future__ import annotations

import csv
import io
import logging
import zipfile
from datetime import date
from pathlib import Path

import requests

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (paper-pm research bot)"}
BHAV_URL = "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d}_F_0000.csv.zip"
INDEX_URLS = {
    "nifty50": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
    "nifty500": "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv",
}


def bhavcopy_rows(d: date, timeout: int = 15) -> list[dict]:
    url = BHAV_URL.format(d=d.strftime("%Y%m%d"))
    for attempt in range(2):
        try:
            r = requests.get(url, headers=UA, timeout=timeout)
            if r.status_code != 200:
                log.info("bhavcopy %s: HTTP %s", d, r.status_code)
                return []          # not published yet: no point retrying
            z = zipfile.ZipFile(io.BytesIO(r.content))
            text = z.read(z.namelist()[0]).decode()
            return list(csv.DictReader(io.StringIO(text)))
        except Exception as exc:
            log.warning("bhavcopy %s attempt %d failed: %s", d, attempt + 1, exc)
    return []


def bhavcopy_closes(d: date) -> dict[str, float]:
    out = {}
    for row in bhavcopy_rows(d):
        if row.get("SctySrs") in ("EQ", "BE", "BZ") or row.get("FinInstrmTp") == "STK":
            try:
                out[row["TckrSymb"]] = float(row["ClsPric"])
            except (KeyError, ValueError):
                pass
    return out


def refresh_index_file(name: str, dest_dir: Path) -> Path:
    url = INDEX_URLS[name]
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    if not r.text.startswith("Company Name"):
        raise RuntimeError(f"unexpected content from {url}")
    path = dest_dir / f"{name}.csv"
    path.write_text(r.text)
    return path
