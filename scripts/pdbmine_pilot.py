#!/usr/bin/env python3
"""PDBMine v2 pilot.

Three small calls, to find out before building the real downloader:

  1. /search   How many matches does each window actually have?
  2. /density  What does one residue's Ramachandran grid look like?
  3. /export   How big is a full export for one protein?

Edit the CONFIG block, then:   python3 pdbmine_pilot.py
Needs:  pip install requests        (optional: pandas pyarrow, to peek
                                     inside the exported parquet file)
"""

import json
import random
import statistics
import time
from pathlib import Path

import requests
import pandas as pd

# ----------------------------------------------------------------- CONFIG

BASE = "https://ifestos.cse.sc.edu/PDBMine/v2/api"

# Ubiquitin (PDB 1UBQ), 76 residues.
NAME = "ubiquitin"
SEQUENCE = (
    "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYN"
    "IQKESTLHLVLRLRGG"
)

WINDOWS = [3, 5, 7]        # window sizes to compare
DENSITY_RESIDUE = 9        # which residue to pull a grid for, counted from 0
DENSITY_BINS = 36          # 36 bins per axis = 10 degrees per bin
EXPORT_WINDOW = 7          # which window size to export

# Leakage control.
BEFORE = None              # e.g. "2024-05-01"; None = no date cutoff
DATE_FIELD = "release"     # "release" or "deposition"
USE_TARGETS = True         # ask /targets to exclude chains similar to SEQUENCE
TARGETS_IDENTITY = 30      # % identity that counts as similar
TARGETS_COVERAGE = 0.5     # share of the sequence that must align

# Deliberately NOT set: filters["nonredundant"]. Keeping one chain per
# cluster collapses the database and starves the 7-mers of matches.
# exclude_targets removes only what would actually leak.

OUT_DIR = Path("outputs/pdbmine_pilot_out")
MAX_TRIES = 5

# ------------------------------------------------------------- HTTP layer


def _backoff(attempt, response=None):
    """Seconds to wait. Honours Retry-After when the server sends one."""
    if response is not None:
        header = response.headers.get("Retry-After")
        if header:
            try:
                return float(header)
            except ValueError:
                pass
    return min(60.0, 2 ** attempt + random.random())


def post(path, payload, stream=False):
    """POST with backoff on 429 (rate limited) and 503 (server busy)."""
    url = f"{BASE}/{path}"
    for attempt in range(MAX_TRIES):
        try:
            response = requests.post(url, json=payload, timeout=300,
                                     stream=stream)
        except requests.RequestException as exc:
            if attempt == MAX_TRIES - 1:
                raise
            wait = _backoff(attempt)
            print(f"   ! {exc.__class__.__name__}, retrying in {wait:.1f}s")
            time.sleep(wait)
            continue

        if response.status_code in (429, 503):
            if attempt == MAX_TRIES - 1:
                raise SystemExit(f"/{path} still {response.status_code} "
                                 f"after {MAX_TRIES} tries")
            wait = _backoff(attempt, response)
            print(f"   ! HTTP {response.status_code}, retrying in {wait:.1f}s")
            time.sleep(wait)
            continue

        if response.status_code >= 400:
            try:
                message = response.json().get("error", response.text[:500])
            except ValueError:
                message = response.text[:500]
            raise SystemExit(f"HTTP {response.status_code} from /{path}: "
                             f"{message}")

        return response

    raise SystemExit(f"/{path} failed after {MAX_TRIES} tries")


# ------------------------------------------------------------- the filters

_targets_id = None


def targets_id():
    """One /targets call gives an id that excludes similar chains.

    The id is good for a week, so the real downloader asks once per batch
    (up to 200 sequences) and reuses it on every request.
    """
    global _targets_id
    if _targets_id is not None:
        return _targets_id

    print("\n● Asking /targets for chains similar to the query sequence")
    body = post("targets", {
        "fasta": f">{NAME}\n{SEQUENCE}",
        "identity": TARGETS_IDENTITY,
        "coverage": TARGETS_COVERAGE,
    }).json()    
    print("\n   🞅 raw answer:", json.dumps(body)[:400])
    
    output_path = OUT_DIR / "target" / f"{NAME}_target_response.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w', encoding="utf-8") as fp:
        json.dump(body, fp=fp, indent=4, ensure_ascii=False)

    if isinstance(body.get("id"), str):
        _targets_id = body["id"]
        print(f"\n   🞅 exclude_targets = {_targets_id}")
        return _targets_id

def build_filters():
    filters = {}
    if BEFORE:
        filters["before"] = BEFORE
        filters["date_field"] = DATE_FIELD
    if USE_TARGETS:
        filters["exclude_targets"] = targets_id()
    return filters


# ----------------------------------------------------------------- step 1


def step_search(filters):
    """How many matches does each frame have? The number everything rests on."""
    print("\n=== 1. /search: matches per window ===")

    for window in WINDOWS:
        body = post("search", {
            "sequence": SEQUENCE,
            "window": window,
            "filters": filters,
        }).json()
        
        # Store response in file
        output_path = OUT_DIR / "search" / f"{NAME}_w{window}_search_response.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(body, indent=4))

        frames = body.get("frames") or []
        if not frames:
            print(f"\nwindow {window}: no frames came back. Raw answer:")
            print(" ", json.dumps(body)[:400])
            continue

        if window == WINDOWS[0]:
            print("   one frame, raw:", json.dumps(frames[0])[:300])

        counts = [int(f.get("matches") or 0) for f in frames]
        empty = sum(1 for c in counts if c == 0)
        thin = sum(1 for c in counts if c < 10)

        print(f"\nwindow {window}: {len(frames)} frames")
        print(f"   matches   min {min(counts):,}   "
              f"median {int(statistics.median(counts)):,}   "
              f"max {max(counts):,}")
        print(f"   {empty} frames with 0 matches, "
              f"{thin} with fewer than 10 "
              f"({100 * thin / len(frames):.0f}% of the chain)")

        if window == max(WINDOWS):
            worst = sorted(frames, key=lambda f: int(f.get("matches") or 0))[:5]
            print("   thinnest frames:")
            for frame in worst:
                print(f"      {frame.get('sequence', '?')}  "
                      f"{int(frame.get('matches') or 0):,} matches")


# ----------------------------------------------------------------- step 2


def step_density(filters):
    """One residue's 2D grid: the actual model input."""
    print(f"\n=== 2. /density: residue {DENSITY_RESIDUE}, "
          f"{DENSITY_BINS} bins ({360 // DENSITY_BINS} degrees) ===")

    OUT_DIR.mkdir(exist_ok=True)

    for window in WINDOWS:
        body = post("density", {
            "sequence": SEQUENCE,
            "window": window,
            "residue": DENSITY_RESIDUE,
            "bins": DENSITY_BINS,
            "filters": filters,
        }).json()
        
        # Store response in file
        output_path = OUT_DIR / "density" / f"{NAME}_w{window}_res{DENSITY_RESIDUE}_{DENSITY_BINS}bins_density.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(body, indent=4, ensure_ascii=True))

        rows = body.get("counts") or []
        if not rows:
            print(f"\nwindow {window}: no counts. Raw answer:")
            print(" ", json.dumps(body)[:400])
            continue

        cells = len(rows) * len(rows[0])
        filled = sum(1 for row in rows for value in row if value)
        total = sum(sum(row) for row in rows)

        print(f"\nwindow {window}: {body.get('matches'):,} matches, "
              f"{body.get('clusters_90')} distinct proteins at 90% identity")
        print(f"   grid {len(rows)} x {len(rows[0])}, "
              f"{filled:,} of {cells:,} cells filled "
              f"({100 * filled / cells:.1f}%), {total:,} counts")
        if body.get("ss"):
            top = sorted(body["ss"].items(), key=lambda kv: -kv[1])[:4]
            print("   secondary structure:",
                  ", ".join(f"{code}={n:,}" for code, n in top))

# ----------------------------------------------------------------- step 3


def step_export(filters):
    """A whole protein's matches in one call: the bulk download route."""
    print(f"\n=== 3. /export: window {EXPORT_WINDOW}, parquet, all frames ===")

    started = time.time()

    response = post("export", {
        "sequence": SEQUENCE,
        "window": EXPORT_WINDOW,
        "format": "parquet",
        "filters": filters,
    }, stream=True)

    response.raise_for_status()
    if "json" in response.headers.get("content-type", ""):
        raise SystemExit("export returned JSON, not a file: "
                         + response.text[:400])

    path = OUT_DIR / "export" / f"{NAME}_w{EXPORT_WINDOW}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    
    written = 0
    with open(path, "wb") as handle:
        for chunk in response.iter_content(chunk_size=1 << 20):
            handle.write(chunk)
            written += len(chunk)

    elapsed = time.time() - started
    print(f"   wrote {path}: {written / 1e6:.1f} MB in {elapsed:.1f}s")
    print(f"   at this size, 20,000 proteins would be "
          f"about {written * 20000 / 1e9:.0f} GB per window size")

    frame = pd.read_parquet(path)
    print(f"   {len(frame):,} rows, {len(frame.columns)} columns")
    print("   columns:", list(frame.columns))
    print(frame.head(3).to_string(max_colwidth=18))


# ---------------------------------------------------------------- the run


def main():
    info = requests.get(f"{BASE}/info", timeout=60).json()
    print(f"● PDBMine release {info.get('release')}: "
          f"{info.get('entries'):,} entries, "
          f"{info.get('residues'):,} residues")
    print(f"\n● Query: {NAME}, {len(SEQUENCE)} residues")

    filters = build_filters()
    print("\n● filters:", json.dumps(filters) if filters else "(none)")

    step_search(filters)
    step_density(filters)
    step_export(filters)

    print("\n● Done. Output in", OUT_DIR.resolve())


if __name__ == "__main__":
    main()