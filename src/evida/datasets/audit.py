"""Dataset Hygiene / Audit engine: duplicates, label conflicts, Unicode/poisoning, and drift."""

from __future__ import annotations

import hashlib
import re
import statistics
import unicodedata
from collections import Counter, defaultdict
from typing import Any

from .common import HIST_BINS, MAX_SCAN_ROWS
from .tables import TableSource

_BIDI_CHARS = frozenset({
    "\u200e", "\u200f", "\u061c",
    "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2066", "\u2067", "\u2068", "\u2069",
})
_SPECIAL_TOKEN_RE = re.compile(
    r"<\|(?:endoftext|im_start|im_end|eot_id|begin_of_text|end_of_text|start_header_id|end_header_id|pad|sep|cls)\|>"
    r"|<<SYS>>|<</SYS>>|\[INST\]|\[/INST\]|<bos>|<eos>|<s>|</s>"
)
_TEXT_COL_NAMES = ("text", "prompt", "content", "input", "sentence", "body", "message", "query", "response", "document")
_LABEL_COL_NAMES = ("label", "target", "class", "y", "model", "category", "is_fraud", "author", "source")


def _escape_visible(s: str, limit: int = 160) -> str:
    out = []
    for ch in s[:limit]:
        cat = unicodedata.category(ch)
        if ch in _BIDI_CHARS or ch == "\ufffd" or (cat in ("Cf", "Cc") and ch not in ("\t", "\n", "\r")):
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    res = "".join(out)
    return res + ("…" if len(s) > limit else "")


def _row_hash(row: list[Any]) -> bytes:
    h = hashlib.blake2b(digest_size=16)
    for v in row:
        h.update(repr(v).encode("utf-8", errors="replace"))
        h.update(b"\x00")
    return h.digest()


def _detect_columns(cols: list[str], col_vals: list[list[Any]]) -> tuple[str | None, str | None]:
    low = {c.lower(): c for c in cols}
    text_col = next((low[k] for k in _TEXT_COL_NAMES if k in low), None)
    if text_col is None:
        # Pick the string column with the longest average length (> 12 chars).
        best_len, best_c = 12.0, None
        for c, vals in zip(cols, col_vals):
            strs = [v for v in vals[:2000] if isinstance(v, str)]
            if len(strs) >= 0.5 * max(1, len(vals[:2000])):
                avg = sum(len(s) for s in strs) / max(1, len(strs))
                if avg > best_len:
                    best_len, best_c = avg, c
        text_col = best_c

    label_col = next((low[k] for k in _LABEL_COL_NAMES if k in low and low[k] != text_col), None)
    if label_col is None:
        # Fallback: first low-cardinality column (2..50 distinct values) != text_col.
        for c, vals in zip(cols, col_vals):
            if c == text_col:
                continue
            uniq = {v for v in vals[:5000] if v is not None}
            if 2 <= len(uniq) <= 50:
                label_col = c
                break
    return text_col, label_col


def _scan_table(src: TableSource, max_rows: int = MAX_SCAN_ROWS) -> tuple[list[str], list[list[Any]], int, bool]:
    cols = src.columns
    col_vals: list[list[Any]] = [[] for _ in cols]
    n = 0
    truncated = False
    try:
        for row in src.rows:
            if n >= max_rows:
                truncated = True
                break
            for i in range(len(cols)):
                col_vals[i].append(row[i] if i < len(row) else None)
            n += 1
    finally:
        src.close()
    return cols, col_vals, n, truncated


def _tvd_numeric(a: list[float], b: list[float]) -> dict[str, Any]:
    lo = min(min(a), min(b))
    hi = max(max(a), max(b))
    width = (hi - lo) / HIST_BINS if hi > lo else 1.0
    ca, cb = [0] * HIST_BINS, [0] * HIST_BINS
    for v in a:
        ca[min(int((v - lo) / width), HIST_BINS - 1) if hi > lo else 0] += 1
    for v in b:
        cb[min(int((v - lo) / width), HIST_BINS - 1) if hi > lo else 0] += 1
    na, nb = len(a), len(b)
    tvd = 0.5 * sum(abs(ca[i] / na - cb[i] / nb) for i in range(HIST_BINS))
    a_lo, a_hi = min(a), max(a)
    oor = sum(1 for v in b if v < a_lo or v > a_hi) / nb
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    sa = statistics.pstdev(a) if na > 1 else 0.0
    sb = statistics.pstdev(b) if nb > 1 else 0.0
    return {
        "kind": "numeric",
        "mean_a": round(ma, 4), "mean_b": round(mb, 4), "mean_diff": round(mb - ma, 4),
        "std_a": round(sa, 4), "std_b": round(sb, 4),
        "tvd": round(tvd, 4), "out_of_range_pct": round(100.0 * oor, 2),
    }


def _tvd_categorical(a: list[Any], b: list[Any]) -> dict[str, Any]:
    ca = Counter(str(v) for v in a)
    cb = Counter(str(v) for v in b)
    na, nb = sum(ca.values()), sum(cb.values())
    keys = set(ca) | set(cb)
    tvd = 0.5 * sum(abs(ca[k] / na - cb[k] / nb) for k in keys) if na and nb else 0.0
    unseen = [k for k in cb if k not in ca]
    return {
        "kind": "categorical",
        "unique_a": len(ca), "unique_b": len(cb),
        "tvd": round(tvd, 4),
        "unseen_in_a": len(unseen),
        "unseen_samples": sorted(unseen, key=lambda k: -cb[k])[:10],
    }


def audit_table(
    src: TableSource,
    text_col: str | None = None,
    label_col: str | None = None,
    compare_src: TableSource | None = None,
) -> dict[str, Any]:
    """Run Dataset Hygiene checks: duplicates, label conflicts, Unicode/poisoning, and optional table diff."""
    cols, col_vals, n, truncated = _scan_table(src)
    auto_text, auto_label = _detect_columns(cols, col_vals)
    tcol = text_col if text_col in cols else auto_text
    lcol = label_col if label_col in cols else auto_label

    # 1. Exact row duplicates.
    seen_rows: set[bytes] = set()
    dup_rows = 0
    for r_idx in range(n):
        h = _row_hash([col_vals[c][r_idx] for c in range(len(cols))])
        if h in seen_rows:
            dup_rows += 1
        else:
            seen_rows.add(h)

    # 2. Text duplicates & label conflicts.
    text_dup_rows = 0
    text_unique = 0
    conflicts: list[dict[str, Any]] = []
    text_set: set[str] = set()
    if tcol is not None:
        ti = cols.index(tcol)
        li = cols.index(lcol) if lcol is not None else None
        text_counts: Counter[str] = Counter()
        text_labels: dict[str, Counter[str]] = defaultdict(Counter)
        for r_idx in range(n):
            tv = col_vals[ti][r_idx]
            if tv is None:
                continue
            ts = str(tv)
            text_counts[ts] += 1
            if li is not None:
                lv = col_vals[li][r_idx]
                text_labels[ts]["<null>" if lv is None else str(lv)] += 1
        text_set = set(text_counts)
        text_unique = len(text_set)
        text_dup_rows = sum(c - 1 for c in text_counts.values() if c > 1)
        if li is not None:
            for ts, lcnt in text_labels.items():
                if len(lcnt) > 1:
                    conflicts.append({
                        "text": _escape_visible(ts, 140),
                        "labels": dict(lcnt.most_common(10)),
                        "count": sum(lcnt.values()),
                    })
            conflicts.sort(key=lambda x: -x["count"])

    # 3. Unicode / poisoning / special token scan across all string cells.
    poison_totals = {"bidi": 0, "invisible": 0, "replacement": 0, "special_tokens": 0, "whitespace": 0}
    poison_by_col: dict[str, dict[str, int]] = {}
    poison_samples: list[dict[str, Any]] = []
    for ci, c in enumerate(cols):
        counts = {"bidi": 0, "invisible": 0, "replacement": 0, "special_tokens": 0, "whitespace": 0}
        for r_idx, v in enumerate(col_vals[ci]):
            if not isinstance(v, str) or not v:
                continue
            found: list[str] = []
            has_bidi = False
            has_inv = False
            has_repl = False
            for ch in v:
                if ch in _BIDI_CHARS:
                    has_bidi = True
                elif ch == "\ufffd":
                    has_repl = True
                elif ch not in ("\t", "\n", "\r") and unicodedata.category(ch) in ("Cf", "Cc"):
                    has_inv = True
            if has_bidi:
                counts["bidi"] += 1
                found.append("bidi")
            if has_inv:
                counts["invisible"] += 1
                found.append("invisible")
            if has_repl:
                counts["replacement"] += 1
                found.append("replacement")
            if _SPECIAL_TOKEN_RE.search(v):
                counts["special_tokens"] += 1
                found.append("special_tokens")
            if v != v.strip() or (v and not v.strip()):
                counts["whitespace"] += 1
                if not found:
                    found.append("whitespace")
            if found and len(poison_samples) < 25 and any(f != "whitespace" for f in found):
                poison_samples.append({
                    "row": r_idx,
                    "column": c,
                    "flags": found,
                    "snippet": _escape_visible(v, 140),
                })
        if any(counts.values()):
            poison_by_col[c] = counts
            for k, cnt in counts.items():
                poison_totals[k] += cnt

    alerts: list[dict[str, str]] = []
    if conflicts:
        alerts.append({"level": "critical", "msg": f"{len(conflicts)} texts have conflicting labels in '{lcol}'"})
    if poison_totals["bidi"]:
        alerts.append({"level": "critical", "msg": f"{poison_totals['bidi']} cells contain Unicode bidi override chars"})
    if poison_totals["special_tokens"]:
        alerts.append({"level": "warn", "msg": f"{poison_totals['special_tokens']} cells contain LLM special tokens"})
    if poison_totals["invisible"] or poison_totals["replacement"]:
        alerts.append({"level": "warn", "msg": f"{poison_totals['invisible']} invisible/control, {poison_totals['replacement']} replacement (U+FFFD) cells"})
    if dup_rows:
        alerts.append({"level": "warn", "msg": f"{dup_rows} exact duplicate rows ({100.0 * dup_rows / max(1, n):.1f}%)"})

    result: dict[str, Any] = {
        "rows_scanned": n,
        "truncated": truncated,
        "columns": cols,
        "text_col": tcol,
        "label_col": lcol,
        "duplicates": {
            "exact_rows": dup_rows,
            "exact_pct": round(100.0 * dup_rows / max(1, n), 2),
            "text_duplicates": text_dup_rows,
            "text_unique": text_unique,
            "label_conflicts": len(conflicts),
            "conflict_samples": conflicts[:20],
        },
        "hygiene": {
            "totals": poison_totals,
            "by_column": poison_by_col,
            "samples": poison_samples,
        },
        "alerts": alerts,
    }

    # 4. Optional distribution & leakage comparison against a second table.
    if compare_src is not None:
        b_cols, b_vals, nb, b_trunc = _scan_table(compare_src)
        shared = [c for c in cols if c in b_cols]
        b_seen = {_row_hash([b_vals[c][r] for c in range(len(b_cols))]) for r in range(nb)}
        row_overlap = len(seen_rows & b_seen) if cols == b_cols else None

        text_overlap = None
        overlap_samples: list[str] = []
        if tcol and tcol in b_cols:
            bi = b_cols.index(tcol)
            b_texts = {str(v) for v in b_vals[bi] if v is not None}
            inter = text_set & b_texts
            text_overlap = {
                "count": len(inter),
                "pct_of_b": round(100.0 * len(inter) / max(1, len(b_texts)), 2),
                "samples": [_escape_visible(s, 120) for s in sorted(inter)[:10]],
            }
            if inter:
                alerts.append({"level": "critical", "msg": f"Data leakage: {len(inter)} '{tcol}' values overlap with comparison table"})

        col_shift: dict[str, dict[str, Any]] = {}
        for c in shared:
            va = [v for v in col_vals[cols.index(c)] if v is not None]
            vb = [v for v in b_vals[b_cols.index(c)] if v is not None]
            na_miss = round(100.0 * (n - len(va)) / max(1, n), 2)
            nb_miss = round(100.0 * (nb - len(vb)) / max(1, nb), 2)
            nums_a = [v for v in va if isinstance(v, (int, float)) and not isinstance(v, bool)]
            nums_b = [v for v in vb if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if nums_a and nums_b and len(nums_a) >= 0.95 * len(va) and len(nums_b) >= 0.95 * len(vb):
                info = _tvd_numeric(nums_a, nums_b)
            else:
                info = _tvd_categorical(va, vb)
            info["missing_pct_a"] = na_miss
            info["missing_pct_b"] = nb_miss
            col_shift[c] = info
            if info.get("tvd", 0) >= 0.25:
                alerts.append({"level": "warn", "msg": f"Distribution shift in '{c}': TVD={info['tvd']:.2f}"})

        result["compare"] = {
            "rows_b": nb,
            "truncated_b": b_trunc,
            "only_a": [c for c in cols if c not in b_cols],
            "only_b": [c for c in b_cols if c not in cols],
            "shared": shared,
            "exact_row_overlap": row_overlap,
            "text_overlap": text_overlap,
            "columns": col_shift,
        }

    return result
