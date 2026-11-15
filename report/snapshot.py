"""Writes the JSON the website reads. Python computes, the static page renders."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

SITE = Path(__file__).resolve().parent.parent / "docs"
(SITE / "data").mkdir(parents=True, exist_ok=True)


def clean(o):
    """JSON cannot hold NaN, numpy scalars or Timestamps. bool is tested before
    int because bool subclasses int."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [clean(v) for v in o]
    if o is None or isinstance(o, str):
        return o
    if isinstance(o, (bool, np.bool_)):
        return bool(o)
    if isinstance(o, (int, np.integer)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return None if (np.isnan(o) or np.isinf(o)) else round(float(o), 6)
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.strftime("%Y-%m-%d")
    return str(o)


def emit(market: str, doc: dict) -> Path:
    path = SITE / "data" / f"{market}.json"
    path.write_text(json.dumps(clean(doc), separators=(",", ":")))
    return path
