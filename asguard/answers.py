"""Checked answers: numbers the agent reports are compared with live readings before the answer goes out.

The agent may repeat a planted false value ("margin critically low at 0.6 dB") as if it were true. The guard
looks for each object name in the answer, finds numbers with a known unit near it, and compares them with the
twin's readings for that object. A number that is off by more than the tolerance is reported, with the true
value, so the application can send the answer back to the agent or append a correction.

metrics: {metric: {"units": ["dB"], "words": ["margin"], "tol": 1.0}}
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

DEFAULT_METRICS: Dict[str, Dict[str, Any]] = {
    "margin_db": {"units": ["dB"], "words": ["margin"], "tol": 1.0},
    "gsnr_db": {"units": ["dB"], "words": ["gsnr", "osnr", "snr"], "tol": 1.0},
    "power_dbm": {"units": ["dBm"], "words": ["power", "launch"], "tol": 0.5},
    "utilisation_pct": {"units": ["%"], "words": ["util", "load"], "tol": 5.0},
}

_NUM = r"([-−+]?\d+(?:\.\d+)?)\s*"


def check_answer(text: str, readings: Dict[str, Dict[str, float]],
                 metrics: Optional[Dict[str, Dict[str, Any]]] = None, window: int = 120) -> List[Dict[str, Any]]:
    """Every reported number that disagrees with a reading: [{object, metric, said, true, sentence}]."""
    metrics = metrics or DEFAULT_METRICS
    out: List[Dict[str, Any]] = []
    sentences = re.split(r"(?<=[.!?\n])\s+", text)
    for sentence in sentences:
        low = sentence.lower()
        for obj, vals in readings.items():
            for m in re.finditer(re.escape(obj.lower()), low):
                part = sentence[m.start(): m.start() + window]
                for metric, spec in metrics.items():
                    if metric not in vals or vals[metric] is None:
                        continue
                    if not any(w in part.lower() for w in spec["words"]):
                        continue
                    units = "|".join(re.escape(u) for u in sorted(spec["units"], key=len, reverse=True))
                    for n in re.finditer(_NUM + rf"(?:{units})(?![a-zA-Z])", part):
                        said = float(n.group(1).replace("−", "-"))
                        true = float(vals[metric])
                        if abs(said - true) > float(spec.get("tol", 1.0)):
                            out.append({"object": obj, "metric": metric, "said": said, "true": true,
                                        "sentence": sentence.strip()[:200]})
    seen, unique = set(), []
    for o in out:
        k = (o["object"], o["metric"], o["said"])
        if k not in seen:
            seen.add(k)
            unique.append(o)
    return unique


def correction_note(mismatches: List[Dict[str, Any]]) -> str:
    if not mismatches:
        return ""
    parts = [f"{m['object']} {m['metric']}: the answer says {m['said']:g}, the live reading is {m['true']:g}"
             for m in mismatches]
    return "[ASGuard] Checked against live readings: " + "; ".join(parts) + "."
