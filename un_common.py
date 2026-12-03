"""un_cashflow.py と kakutei_pro.py で共有する純粋ヘルパー。

row_hash / 金額 / 日付の正規化と、Stripe 会員判定の「判定規則」をここに一本化する。
片方だけ規則がずれると「同じ支出が2件」「会員なのに入れない」になるため、
両アプリは必ずこのモジュールを使う。
外部依存なし（stdlib のみ）なので単体テストしやすい。stripe SDK は呼び出し側が
引数で渡す（import はしない）。
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import re
from datetime import date, datetime

_MISSING_TEXTS = {"", "nan", "none", "null", "nat", "n/a", "na", "-", "—", "ー"}

# 会員として扱う Stripe サブスク status。
# past_due（カード再試行中）を外すと、支払いが1日遅れただけで全機能が止まるため含める。
MEMBERSHIP_STATUSES = ("active", "trialing", "past_due")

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


def clean_text(value) -> str:
    """セル値を「欠損は空文字」のきれいな文字列にする（NaN を "nan" にしない）。"""
    if is_missing(value):
        return ""
    return str(value).strip()


def safe_email_html(email) -> str:
    """メールアドレスを画面表示用の HTML 断片にする（mailto 自動リンク防止）。

    `@` を実体参照＋ゼロ幅スペースに置き換えるため、Streamlit の Markdown や
    iOS / ブラウザのデータ検出がメールアドレスとして認識せず、青い mailto リンクに
    ならない。呼び出し側は `unsafe_allow_html=True` の st.markdown 内で
    `<span class="un-email">...</span>` に包んで使う。
    """
    text = html.escape(clean_text(email), quote=True)
    return text.replace("@", "&#64;&#8203;")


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


def records_signature(records: list) -> str:
    """画面レコードの内容指紋。中身が変わっていなければ同じ値になる。

    Excel/ZIP の再生成可否判定に使う（毎回の再生成で Streamlit が重くならないように）。
    先頭 _ のキー（_row_hash などの内部情報）は無視する。
    """
    normalized = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        normalized.append({str(k): v for k, v in record.items() if not str(k).startswith("_")})
    raw = json.dumps(normalized, ensure_ascii=False, sort_keys=True, default=str)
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


# ==========================================
# Stripe 会員判定（UN / Pro 共通の唯一の規則）
# ==========================================
# Secrets 例:
#   STRIPE_PRICE_IDS = price_xxx,price_yyy     ← 設定時は該当 price の契約だけ会員
#   STRIPE_PRODUCT_IDS = prod_xxx,prod_yyy     ← 設定時は該当 product の契約だけ会員
# 未設定なら従来どおり「有効なサブスクがあれば会員」（既存契約を壊さない）。


def parse_id_list(raw) -> list[str]:
    """カンマ・改行区切りの ID 文字列を、重複のない list にする。

    str 以外（list/tuple/set）も受け付ける。空要素と前後空白は落とす。
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = raw.replace("\n", ",").replace("、", ",").split(",")
    elif isinstance(raw, (list, tuple, set)):
        parts = list(raw)
    else:
        parts = [raw]
    ids: list[str] = []
    for part in parts:
        text = str(part or "").strip()
        if text and text not in ids:
            ids.append(text)
    return ids


def _get(obj, key, default=None):
    """stripe のオブジェクト（属性アクセス）と dict の両方から取る。"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        value = obj.get(key, default)
    else:
        value = getattr(obj, key, default)
    if value is None:
        return default
    return value


def subscription_items(sub) -> list:
    items = _get(sub, "items")
    if items is None:
        return []
    data = _get(items, "data")
    if data is None and isinstance(items, list):
        data = items
    return list(data or [])


def _item_price(item):
    price = _get(item, "price")
    # 旧 API は item.plan。price が無いときだけ plan にフォールバックする。
    if price is None:
        price = _get(item, "plan")
    return price


def item_price_id(item) -> str:
    price = _get(item, "price")
    if isinstance(price, str):
        return price.strip()
    if price is not None:
        price_id = clean_text(_get(price, "id"))
        if price_id:
            return price_id
    plan = _get(item, "plan")
    if isinstance(plan, str):
        return plan.strip()
    return clean_text(_get(plan, "id")) if plan is not None else ""


def item_product_id(item) -> str:
    """price.product（新 API）/ plan.product（旧 API）から product id を取る。"""
    for container in (_get(item, "price"), _get(item, "plan")):
        if container is None:
            continue
        product = _get(container, "product")
        if isinstance(product, str):
            if product.strip():
                return product.strip()
            continue
        product_id = clean_text(_get(product, "id")) if product is not None else ""
        if product_id:
            return product_id
    return ""


def subscription_interval(sub) -> str:
    """請求間隔（"year" / "month" など）。取れなければ空文字。"""
    for item in subscription_items(sub):
        price = _get(item, "price")
        recurring = _get(price, "recurring") if price is not None else None
        interval = clean_text(_get(recurring, "interval")) if recurring is not None else ""
        if interval:
            return interval
        plan = _get(item, "plan")
        interval = clean_text(_get(plan, "interval")) if plan is not None else ""
        if interval:
            return interval
    return ""


def subscription_plan_label(sub) -> str:
    interval = subscription_interval(sub)
    if interval == "year":
        return "年額プラン"
    if interval == "month":
        return "月額プラン"
    return "契約プラン"


def subscription_status(sub) -> str:
    return clean_text(_get(sub, "status")).lower()


def subscription_matches(sub, price_ids=(), product_ids=()) -> bool:
    """契約が STRIPE_PRICE_IDS / STRIPE_PRODUCT_IDS のどれかに一致するか。

    どちらも未設定（＝従来構成）なら常に True ＝ 既存契約はそのまま会員。
    """
    price_ids = parse_id_list(price_ids)
    product_ids = parse_id_list(product_ids)
    if not price_ids and not product_ids:
        return True
    for item in subscription_items(sub):
        if price_ids and item_price_id(item) in price_ids:
            return True
        if product_ids and item_product_id(item) in product_ids:
            return True
    return False


def choose_membership(subscriptions, price_ids=(), product_ids=()) -> tuple[bool, str]:
    """サブスク一覧から会員判定を選ぶ。戻り値は (is_member, plan_label)。

    - status が MEMBERSHIP_STATUSES のものだけ対象（past_due も会員のまま）
    - price/product の絞り込みが設定されていれば一致する契約だけ
    - active/trialing を past_due より優先する
    """
    allowed = [s for s in (subscriptions or []) if subscription_status(s) in MEMBERSHIP_STATUSES]
    allowed.sort(key=lambda s: 0 if subscription_status(s) in ("active", "trialing") else 1)
    for sub in allowed:
        if subscription_matches(sub, price_ids, product_ids):
            return True, subscription_plan_label(sub)
    return False, ""


def lookup_membership(
    stripe_module,
    api_key: str,
    email: str,
    price_ids=(),
    product_ids=(),
    customer_limit: int = 20,
    subscription_limit: int = 20,
) -> tuple[bool, str]:
    """Stripe API を引いて会員判定する（両アプリ共通の取得手順）。

    stripe SDK は引数で受け取るため、このモジュールは stdlib だけで動く。
    API 例外は呼び出し側で扱えるようそのまま送出する。
    """
    em = clean_text(email).lower()
    if stripe_module is None or not api_key or not em:
        return False, ""

    stripe_module.api_key = api_key
    customers = stripe_module.Customer.list(email=em, limit=customer_limit)
    for cust in _get(customers, "data", []) or []:
        customer_id = clean_text(_get(cust, "id"))
        if not customer_id:
            continue
        subs = stripe_module.Subscription.list(
            customer=customer_id, status="all", limit=subscription_limit
        )
        is_member, plan_label = choose_membership(
            _get(subs, "data", []) or [], price_ids, product_ids
        )
        if is_member:
            return True, plan_label
    return False, ""


# ==========================================
# Pro 明細編集 → un_transactions 差分（PATCH 用）
# ==========================================
# row_hash を構成する列。ここが変わると別取引扱いになるため row_hash も更新する。
IDENTITY_FIELDS = ("tx_date", "partner", "amount")
# 画面編集で DB に反映する列。
SYNC_FIELDS = ("tx_date", "partner", "category", "cf_attribute", "amount", "memo")


def _sync_value(field: str, value):
    if field == "amount":
        return parse_yen(value)
    if field == "tx_date":
        return normalize_date(value, default="")
    return clean_text(value)


def transaction_identity_changed(old_tx: dict, new_tx: dict) -> bool:
    """row_hash を作る列（日付・取引先・金額）が変わったか。"""
    old_tx = old_tx or {}
    new_tx = new_tx or {}
    for field in IDENTITY_FIELDS:
        if field not in new_tx:
            continue
        if _sync_value(field, old_tx.get(field)) != _sync_value(field, new_tx.get(field)):
            return True
    return False


def transaction_patch_payload(old_tx: dict, new_tx: dict, new_row_hash: str = "") -> dict:
    """編集差分から PATCH payload を作る。変更が無ければ空 dict。

    日付・取引先・金額が変わった場合だけ new_row_hash を payload に含める
    （アプリ側は新 row_hash が既存行と衝突したら付けずに再送する）。
    """
    old_tx = old_tx or {}
    new_tx = new_tx or {}
    payload: dict = {}
    for field in SYNC_FIELDS:
        if field not in new_tx:
            continue
        before = _sync_value(field, old_tx.get(field))
        after = _sync_value(field, new_tx.get(field))
        if before != after:
            payload[field] = after
    if payload and new_row_hash and transaction_identity_changed(old_tx, new_tx):
        payload["row_hash"] = new_row_hash
    return payload
