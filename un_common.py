"""un_cashflow.py と kakutei_pro.py で共有する純粋ヘルパー。

row_hash / 金額 / 日付の正規化をここに一本化する。
片方だけ規則がずれると「同じ支出が2件」になるため、両アプリは必ずこのモジュールを使う。
外部依存なし（stdlib のみ）なので単体テストしやすい。
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import date, datetime

_MISSING_TEXTS = {"", "nan", "none", "null", "nat", "n/a", "na", "-", "—", "ー"}

_DATE_RE = re.compile(r"(\d{4})\D{0,3}(\d{1,2})\D{0,3}(\d{1,2})")


def is_missing(value) -> bool:
    """None / NaN / NaT / 空文字 を「欠損」とみなす。"""
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, str):
        return value.strip().lower() in _MISSING_TEXTS
    try:  # numpy.nan / pandas.NA
        result = value != value
        if isinstance(result, bool) and result:
            return True
    except Exception:
        pass
    if type(value).__name__ in ("NaTType", "NAType"):
        return True
    return False


def parse_yen(value) -> int:
    """金額セルを安全に int（円）へ変換する。

    NaN・空セル・"1,200"・"¥1,200"・"1200円"・"−500" を扱う。
    変換できない値は 0（例外は投げない）。
    """
    if is_missing(value):
        return 0
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return int(round(value))
    text = str(value).strip()
    for token in (",", "，", "\u3000", " ", "¥", "￥", "円", "JPY", "jpy"):
        text = text.replace(token, "")
    text = text.replace("−", "-").replace("ー", "").replace("―", "")
    try:
        return int(round(float(text)))
    except (TypeError, ValueError):
        pass
    digits = "".join(ch for ch in text if ch.isdigit() or ch in "+-.")
    if digits in ("", "+", "-", ".", "-.", "+."):
        return 0
    try:
        return int(round(float(digits)))
    except ValueError:
        return 0


def normalize_date(value, default=None) -> str:
    """日付を YYYY-MM-DD に正規化する。

    datetime / pandas.Timestamp / "2026-12-01" / "2026/12/1" / "2026.12.01" /
    "2026年12月1日" / "20261201" / ISO 文字列を扱う。
    欠損・解釈不能なら default（省略時は今日）。default="" を渡すと空文字を返す。
    """
    fallback = default if default is not None else datetime.now().strftime("%Y-%m-%d")
    if is_missing(value):
        return fallback
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    converter = getattr(value, "to_pydatetime", None)
    if callable(converter):
        try:
            return converter().strftime("%Y-%m-%d")
        except Exception:
            pass
    text = str(value).strip()
    if not text:
        return fallback
    text = text.split("T")[0].split(" ")[0]
    compact = (
        text.replace("年", "-")
        .replace("月", "-")
        .replace("日", "")
        .replace("/", "-")
        .replace(".", "-")
    )
    compact = "-".join(part for part in compact.split("-") if part != "")
    for candidate in (compact, text):
        for fmt in ("%Y-%m-%d", "%Y%m%d", "%y-%m-%d"):
            try:
                return datetime.strptime(candidate, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
    match = _DATE_RE.search(text)
    if match:
        year, month, day = (int(group) for group in match.groups())
        try:
            return date(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return fallback
    return fallback


def make_row_hash(date_str: str, flow_type: str, store, amount, seq: int = 0) -> str:
    """重複判定キー。

    既存 DB と互換のため seq=0 は従来と同じ式
    （date|flow|store.strip().lower()|amount）で作る。
    同一日・同一取引先・同一金額が同じバッチ内に複数ある場合だけ、
    2 件目以降に seq（1,2,...）を付けて別キーにする。
    """
    raw = (
        f"{str(date_str).strip()}|{str(flow_type).strip()}|"
        f"{str(store or '').strip().lower()}|{parse_yen(amount)}"
    )
    if seq:
        raw = f"{raw}|#{int(seq)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def dedupe_row_hashes(rows: list[dict]) -> list[dict]:
    """1バッチ内の重複行に別々の row_hash を振る（row を直接書き換える）。

    1件目は従来ハッシュのまま（再取込しても既存行と一致＝冪等）、
    2件目以降だけ seq を付ける。同じファイルを再取込しても並び順が同じなら
    同じ seq になるので、二重登録にはならない。
    """
    seen: dict[tuple, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = (
            str(row.get("tx_date", "")).strip(),
            str(row.get("flow_type", "")).strip(),
            str(row.get("partner") or "").strip().lower(),
            parse_yen(row.get("amount")),
        )
        count = seen.get(key, 0)
        seen[key] = count + 1
        if count:
            row["row_hash"] = make_row_hash(key[0], key[1], key[2], key[3], seq=count)
    return rows
