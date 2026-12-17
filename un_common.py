"""un_cashflow.py と kakutei_pro.py で共有する純粋ヘルパー。

row_hash / 金額 / 日付の正規化と、Stripe 会員判定の「判定規則」をここに一本化する。
片方だけ規則がずれると「同じ支出が2件」「会員なのに入れない」になるため、
両アプリは必ずこのモジュールを使う。
外部依存なし（stdlib のみ）なので単体テストしやすい。stripe SDK は呼び出し側が
引数で渡す（import はしない）。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json
import math
import re
from datetime import date, datetime, timedelta, timezone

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


JST = timezone(timedelta(hours=9))


def format_jst_datetime(value) -> str:
    """DB の created_at（UTC の ISO 文字列）を日本時間の "YYYY-MM-DD HH:MM" で返す。

    Supabase の timestamptz は UTC で返るため、そのまま切り出すと 06:07 のように
    9 時間ずれた時刻が画面に出る（C5 の不具合）。表示は必ずここを通す。
    解釈できない値は、落とさずに元の文字列の先頭 16 文字を返す。
    """
    if is_missing(value):
        return ""
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip()
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text[:16].replace("T", " ")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(JST).strftime("%Y-%m-%d %H:%M")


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


def assign_edited_record_hashes(previous: list, current: list) -> list:
    """編集後の行へ、元の行の _row_hash/_created_at を内容で対応付ける。

    以前は行番号で対応付けていたため、途中の行を削除すると後ろの行が
    削除した行のハッシュを引き継ぎ、クラウドでは別の行が消えて
    削除したはずの行が残った（2026-12-14 再検収）。まず内容が完全に
    一致する行同士を対応付け（削除・並び替えに強い）、残りは編集された
    行として順番に対応付ける。対応が付かなかった元の行が削除対象になる。
    """
    def _key(rec):
        return (
            str(rec.get("日付") or ""),
            clean_text(rec.get("取引先・店名")).lower(),
            parse_yen(rec.get("税込金額")),
            clean_text(rec.get("勘定科目")),
            clean_text(rec.get("摘要・品目")),
        )

    pool = [r for r in (previous or []) if isinstance(r, dict)]
    unmatched_current = []
    for rec in current or []:
        if not isinstance(rec, dict):
            continue
        match = next((r for r in pool if _key(r) == _key(rec)), None)
        if match is None:
            unmatched_current.append(rec)
            continue
        pool.remove(match)
        if match.get("_row_hash"):
            rec["_row_hash"] = match["_row_hash"]
        if match.get("_created_at"):
            rec["_created_at"] = match["_created_at"]
        if not rec.get("画像ファイル名") and match.get("画像ファイル名"):
            rec["画像ファイル名"] = match["画像ファイル名"]
    # 内容が変わった行は、残った元の行と順番に対応付ける（編集として PATCH）。
    for rec, match in zip(unmatched_current, pool):
        if match.get("_row_hash"):
            rec["_row_hash"] = match["_row_hash"]
        if match.get("_created_at"):
            rec["_created_at"] = match["_created_at"]
        if not rec.get("画像ファイル名") and match.get("画像ファイル名"):
            rec["画像ファイル名"] = match["画像ファイル名"]
    return current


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


def find_similar_transactions(rows, date_str: str, flow_type: str, amount, partner=None) -> list:
    """「同じ日付・区分・金額だが取引先が違う」既存行を探す（C6 のニア重複検出）。

    row_hash は取引先を含むため、取引先の表記が少しでも違うと完全重複チェックを
    すり抜けて二重登録される（例: 同じ −170 円が科目・メモ違いで 2 行）。
    手入力の保存前にこれで警告し、登録するかはユーザーに選ばせる。
    取引先まで一致する行は row_hash 側で自動スキップされるので、ここでは除外する。
    rows は DB 形（tx_date / flow_type / partner / amount）の dict の列。
    """
    target_amount = parse_yen(amount)
    target_partner = str(partner or "").strip().lower()
    target_date = str(date_str or "").strip()
    target_flow = str(flow_type or "").strip()
    matches = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("tx_date", "")).strip() != target_date:
            continue
        if str(row.get("flow_type", "")).strip() != target_flow:
            continue
        if parse_yen(row.get("amount")) != target_amount:
            continue
        if str(row.get("partner") or "").strip().lower() == target_partner:
            continue
        matches.append(row)
    return matches


# ==========================================
# 区分・勘定科目・CF属性（Pro と UN で同じ定義を共有する）
# ==========================================
FLOW_INCOME = "入金"
FLOW_EXPENSE = "出金"

ACCOUNT_CATEGORIES = [
    "消耗品費", "旅費交通費", "接待交際費", "会議費", "通信費",
    "水道光熱費", "地代家賃", "新聞図書費", "広告宣伝費", "車両費",
    "支払手数料", "外注工賃", "修繕費", "租税公課", "雑費",
]

# 支出の質（UN スコア）の分類。片方のアプリだけ規則がずれないようここへ集約する。
INVEST_CATEGORIES = {"広告宣伝費", "外注工賃", "新聞図書費"}
WATCH_CATEGORIES = {"接待交際費", "会議費", "雑費"}

# UN（個人向け）の生活分類。DB の勘定科目はレシー撮ると共有するため変えず、
# UN の画面表示だけ生活の言葉に置き換える。
PERSONAL_CATEGORY_LABELS = {
    "会議費": "食費・交際",
    "接待交際費": "食費・交際",
    "消耗品費": "日用品",
    "旅費交通費": "交通費",
    "通信費": "通信費",
    "水道光熱費": "光熱費",
    "地代家賃": "住まい",
    "新聞図書費": "学び",
    "広告宣伝費": "仕事",
    "外注工賃": "仕事",
    "車両費": "車",
    "支払手数料": "手数料",
    "修繕費": "住まい",
    "租税公課": "税金",
    "雑費": "その他",
    "売上・入金": "収入",
    "事業売上": "収入",
    "配当・資産収入": "収入",
    "その他入金": "収入",
}


def personal_category_label(category) -> str:
    """勘定科目を UN 向けの生活分類ラベルにする（未知はそのまま）。"""
    cat = clean_text(category)
    return PERSONAL_CATEGORY_LABELS.get(cat, cat or "その他")


def normalize_flow_type(value) -> str:
    """「入金」「出金」以外（空・収入・経費など）を安全に寄せる。"""
    text = clean_text(value)
    if text in (FLOW_INCOME, "収入", "入金・売上"):
        return FLOW_INCOME
    return FLOW_EXPENSE


def classify_cf_attribute(category, flow_type=FLOW_EXPENSE) -> str:
    """UN の CF属性を返す（入金・売上 / 未来への投資 / 見直し余地 / 日々のベース）。"""
    if normalize_flow_type(flow_type) == FLOW_INCOME:
        return "入金・売上"
    cat = clean_text(category)
    if cat in INVEST_CATEGORIES:
        return "未来への投資"
    if cat in WATCH_CATEGORIES:
        return "見直し余地"
    return "日々のベース"


# ==========================================
# 毎月の固定収支（手取りの固定収入 / 固定支出）
# ==========================================
# un_users.fixed_items は次の形の jsonb 配列。
#   [{"id": "fx_ab12cd34", "flow_type": "入金" | "出金", "name": "給与", "amount": 250000}, ...]
# 旧スキーマ（monthly_fixed_income だけ）のユーザーは、読み込み時に
# 「固定収入（手取り）」1 件として救済する（DB 側の移行を待たせない）。
FIXED_FLOW_INCOME = "入金"
FIXED_FLOW_EXPENSE = "出金"
LEGACY_FIXED_INCOME_ID = "legacy_income"
LEGACY_FIXED_INCOME_NAME = "固定収入（手取り）"


def _fixed_item_id(flow_type: str, name: str, amount: int, seq: int = 0) -> str:
    """短い安定 id。同じ内容・同じ seq なら同じ id になる。"""
    raw = f"{flow_type}|{name}|{amount}|{int(seq)}"
    return "fx_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def _load_fixed_items_json(raw_items):
    """jsonb を文字列のまま受け取った場合も list にする。"""
    if isinstance(raw_items, str):
        text = raw_items.strip()
        if not text:
            return []
        try:
            return json.loads(text)
        except ValueError:
            return []
    return raw_items


def normalize_fixed_items(raw_items, legacy_fixed_income=0) -> list[dict]:
    """fixed_items を安全な list[dict] に正規化する。

    - 文字列（jsonb）・list・None のどれでも受け付ける
    - flow_type は「入金」「出金」だけ。それ以外は「入金」に寄せる
    - 金額は parse_yen。0 以下は捨てる
    - id が無い・重複する場合は短い id を振り直す
    - 後方互換: 配列が空で legacy_fixed_income > 0 のときだけ、
      {"id": "legacy_income", "flow_type": "入金", "name": "固定収入（手取り）", "amount": legacy}
      を 1 件返す（旧 monthly_fixed_income 列だけのユーザーを消さないため）
    """
    raw_list = _load_fixed_items_json(raw_items)
    if not isinstance(raw_list, (list, tuple)):
        raw_list = []

    items: list[dict] = []
    seen_ids: set[str] = set()
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        flow_type = clean_text(raw.get("flow_type"))
        if flow_type not in (FIXED_FLOW_INCOME, FIXED_FLOW_EXPENSE):
            flow_type = FIXED_FLOW_INCOME
        amount = max(0, parse_yen(raw.get("amount")))
        if amount <= 0:
            continue
        name = clean_text(raw.get("name"))
        if not name:
            name = "固定収入" if flow_type == FIXED_FLOW_INCOME else "固定支出"
        item_id = clean_text(raw.get("id"))[:40]
        if not item_id or item_id in seen_ids:
            seq = 0
            item_id = _fixed_item_id(flow_type, name, amount, seq)
            while item_id in seen_ids:
                seq += 1
                item_id = _fixed_item_id(flow_type, name, amount, seq)
        seen_ids.add(item_id)
        items.append(
            {"id": item_id, "flow_type": flow_type, "name": name, "amount": amount}
        )

    legacy = max(0, parse_yen(legacy_fixed_income))
    if not items and legacy > 0:
        items.append(
            {
                "id": LEGACY_FIXED_INCOME_ID,
                "flow_type": FIXED_FLOW_INCOME,
                "name": LEGACY_FIXED_INCOME_NAME,
                "amount": legacy,
            }
        )
    return items


def summarize_fixed_items(items) -> tuple[int, int]:
    """固定収支の合計 (固定収入合計, 固定支出合計) を返す（円）。"""
    raw_list = _load_fixed_items_json(items)
    if not isinstance(raw_list, (list, tuple)):
        raw_list = []
    income_total = 0
    expense_total = 0
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        amount = max(0, parse_yen(item.get("amount")))
        if clean_text(item.get("flow_type")) == FIXED_FLOW_EXPENSE:
            expense_total += amount
        else:
            income_total += amount
    return income_total, expense_total


# ==========================================
# 毎月必ず発生する生活費（変動必須費）
# ==========================================
# 家賃のように金額が決まっている「固定費」とは別に、電気・ガス・水道・通信・食費の
# ように、金額は毎月変われど必ず出ていくお金。un_users.essential_items は次の形。
#   [{"id": "es_ab12cd34", "name": "電気", "amount": 8000}, ...]
# amount は「月あたりの目安」。実際の請求額を記録する必要はなく、
# 今月使っていいお金 / UN スコア / 2 つの Runway の毎月支出にこの合計を足す。
ESSENTIAL_ITEM_PREFIX = "es_"


def _essential_item_id(name: str, amount: int, seq: int = 0) -> str:
    raw = f"{name}|{amount}|{int(seq)}"
    return ESSENTIAL_ITEM_PREFIX + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]


def normalize_essential_items(raw_items) -> list[dict]:
    """essential_items を安全な list[dict] に正規化する。

    - 文字列（jsonb）・list・None のどれでも受け付ける
    - 金額は parse_yen。0 以下は捨てる
    - 名前が空なら「生活費」、id が無い・重複するなら短い id を振り直す
    """
    raw_list = _load_fixed_items_json(raw_items)
    if not isinstance(raw_list, (list, tuple)):
        return []

    items: list[dict] = []
    seen_ids: set[str] = set()
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        amount = max(0, parse_yen(raw.get("amount")))
        if amount <= 0:
            continue
        name = clean_text(raw.get("name")) or "生活費"
        item_id = clean_text(raw.get("id"))[:40]
        if not item_id or item_id in seen_ids:
            seq = 0
            item_id = _essential_item_id(name, amount, seq)
            while item_id in seen_ids:
                seq += 1
                item_id = _essential_item_id(name, amount, seq)
        seen_ids.add(item_id)
        items.append({"id": item_id, "name": name, "amount": amount})
    return items


def summarize_essential_items(items) -> int:
    """変動必須費の月あたり合計（円）。"""
    return sum(int(item.get("amount", 0)) for item in normalize_essential_items(items))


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
# 会員の種類（Stripe 顧客 / モニター特別枠 / 無料）
# ==========================================
# モニター（MONITOR_EMAILS）は Stripe 決済なしで会員機能を使う特別枠。
# 「会員かどうか」だけでなく「Stripe の契約者かどうか」を分けて持たないと、
# 決済していないモニターにまで請求管理（Customer Portal）のリンクを出してしまう。
MEMBERSHIP_STRIPE = "stripe"      # 実際に Stripe で契約している顧客
MEMBERSHIP_MONITOR = "monitor"    # モニター特別枠（Stripe 契約なし）
MEMBERSHIP_PASSCODE = "passcode"  # パスコードで解放した枠（Stripe 契約なし）
MEMBERSHIP_TRIAL = "trial"        # 友達紹介の特典期間（trial_ends_at が未来）
MEMBERSHIP_FREE = "free"          # 無料プレビュー

MONITOR_PORTAL_NOTE = (
    "モニター特別枠としてご利用中です（Stripe決済不要）。"
    "特別枠に期限は設定されておらず、終了後に自動で有料プランへ移行したり、"
    "料金が課金されたりすることはありません。"
    "枠が終了する場合は、事前にご案内したうえで無料プランへ戻ります。"
    "有料プランをご希望の場合は、改めてお申し込み手続きが必要です。"
)
PASSCODE_PORTAL_NOTE = (
    "パスコード枠としてご利用中です（Stripe決済不要）。"
    "この枠の終了後に自動で有料プランへ移行したり、料金が課金されたりすることはありません。"
)
TRIAL_PORTAL_NOTE = "友達紹介の特典期間中です（お支払いの手続きは不要です）"


def classify_membership(
    email, monitor_emails=(), stripe_member: bool = False, trial_active: bool = False
) -> str:
    """会員の種類を返す（stripe / monitor / trial / free）。

    Stripe で有効な契約が確認できた人を最優先で MEMBERSHIP_STRIPE とする。
    モニター枠の人でも実際に Stripe で契約していれば、解約やカード変更の
    導線を消さないよう Stripe 顧客として扱う。
    友達紹介の無料体験中（trial_active）の人は、Stripe 契約がなくても
    MEMBERSHIP_TRIAL として会員と同じ機能を使える。
    """
    if stripe_member:
        return MEMBERSHIP_STRIPE
    em = clean_text(email).lower()
    if em and em in {clean_text(m).lower() for m in (monitor_emails or ())}:
        return MEMBERSHIP_MONITOR
    if trial_active:
        return MEMBERSHIP_TRIAL
    return MEMBERSHIP_FREE


def should_show_stripe_portal(kind: str) -> bool:
    """Stripe のご契約管理ページを出してよいか（実際の Stripe 顧客だけ True）。"""
    return clean_text(kind).lower() == MEMBERSHIP_STRIPE


def membership_portal_note(kind: str) -> str:
    """Stripe 顧客以外に出す、静かな案内文。"""
    normalized = clean_text(kind).lower()
    if normalized == MEMBERSHIP_MONITOR:
        return MONITOR_PORTAL_NOTE
    if normalized == MEMBERSHIP_PASSCODE:
        return PASSCODE_PORTAL_NOTE
    if normalized == MEMBERSHIP_TRIAL:
        return TRIAL_PORTAL_NOTE
    return ""


# ==========================================
# UN Score（支出効率と資産ステージ）
# ==========================================
# 「いくら稼いだか」ではなく「収入に対してどれだけ残せているか（黒字率）」と
# 「支出の質（未来への投資 / 見直し余地）」で 0–100 にまとめる。
# 数字を責めるためではなく、次に1つだけ整える場所を示すためのスコア。
WEALTH_STAGES = (
    (75, "Stage 4：資産が働く"),
    (50, "Stage 3：循環（好機待機）"),
    (25, "Stage 2：流れの安定"),
    (0, "Stage 1：整頓のはじまり"),
)


def _ratio(value: float, full: float) -> float:
    """value/full を 0.0–1.0 に丸める（full<=0 なら 0）。"""
    if full <= 0:
        return 0.0
    return max(0.0, min(1.0, float(value) / float(full)))


def calculate_un_score(
    income=0,
    expense=0,
    invest=0,
    watch=0,
    fixed_monthly_expense=0,
    essential_monthly_expense=0,
) -> dict:
    """支出効率と支出の質から UN Score（0–100）と資産ステージを出す。

    income / expense / invest / watch は同じ期間の合計（円）。
    expense は変動支出（記録した出金）の合計で、fixed_monthly_expense（毎月の固定費）と
    essential_monthly_expense（毎月必ず発生する生活費＝変動必須費）はそこに足して評価する。
    - 黒字率（(income - expense) / income）で最大 60 点
    - 未来への投資の比率で最大 25 点
    - 見直し余地の比率で最大 25 点を減点
    収入・支出のどちらかが 0 のときは判断材料が足りないので 0 点にする。
    """
    income = max(0, parse_yen(income))
    fixed_expense = max(0, parse_yen(fixed_monthly_expense))
    essential_expense = max(0, parse_yen(essential_monthly_expense))
    expense = max(0, parse_yen(expense)) + fixed_expense + essential_expense
    invest = max(0, parse_yen(invest))
    watch = max(0, parse_yen(watch))

    surplus = income - expense
    surplus_rate = (surplus / income * 100.0) if income > 0 else 0.0
    invest_ratio = (invest / expense * 100.0) if expense > 0 else 0.0
    watch_ratio = (watch / expense * 100.0) if expense > 0 else 0.0

    if income <= 0 or expense <= 0:
        score = 0
        if income <= 0 and expense <= 0:
            feedback = "入出金の記録がまだありません。まずは1ヶ月分を見える化するところから。"
        elif income <= 0:
            feedback = "毎月の固定収入を設定すると、支出効率を測れるようになります。"
        else:
            feedback = "支出の記録がまだありません。1ヶ月分そろうとスコアが出ます。"
    else:
        surplus_points = 60.0 * _ratio(surplus_rate, 30.0)
        invest_points = 25.0 * _ratio(invest_ratio, 15.0)
        watch_penalty = 25.0 * _ratio(watch_ratio, 20.0)
        score = int(round(max(0.0, min(100.0, surplus_points + invest_points - watch_penalty))))

        if watch_ratio >= 20:
            feedback = (
                f"見直し余地の支出が {watch_ratio:.0f}%。ここを1つ整えるだけでスコアが上がります。"
            )
        elif surplus_rate < 0:
            feedback = (
                f"支出が収入を {abs(surplus_rate):.0f}% 上回っています。固定費を1つ見直すと流れが軽くなります。"
            )
        elif invest_ratio < 5:
            feedback = "未来への投資がまだ少なめ。小さな学びや仕組みへの投資が次の循環をつくります。"
        elif surplus_rate >= 30:
            feedback = (
                f"黒字率 {surplus_rate:.0f}%・見直し支出 {watch_ratio:.0f}%。余白がしっかり育っています。"
            )
        else:
            feedback = (
                f"黒字率 {surplus_rate:.0f}%。固定収入と支出のバランスは落ち着いています。"
            )

    stage = next(name for threshold, name in WEALTH_STAGES if score >= threshold)
    return {
        "score": score,
        "stage": stage,
        "feedback": feedback,
        "surplus": surplus,
        "surplus_rate": round(surplus_rate, 1),
        "invest_ratio": round(invest_ratio, 1),
        "watch_ratio": round(watch_ratio, 1),
        "fixed_monthly_expense": fixed_expense,
        "essential_monthly_expense": essential_expense,
    }


# ==========================================
# 2つの Runway（今のまま / 会社を辞めたら）
# ==========================================

def _runway_months(net_cash: int, monthly_burn: float) -> float | None:
    """余白が何ヶ月もつか。burn<=0 なら None（尽きない）。"""
    if monthly_burn <= 0:
        return None
    return max(0.0, float(net_cash) / float(monthly_burn))


RUNWAY_DISPLAY_CAP_MONTHS = 24.0


def runway_months_label(months, prefix: str = "") -> str:
    """余白の月数表示。24ヶ月を超える推計は「24ヶ月以上」に丸める。"""
    if months is None:
        return "—"
    value = float(months)
    if value >= RUNWAY_DISPLAY_CAP_MONTHS:
        return f"{prefix}24ヶ月以上"
    return f"{prefix}{value:.1f} ヶ月"


def runway_data_sufficient(months_count=0, fixed_monthly_expense=0) -> bool:
    """安心の余白を出してよい材料があるか。

    記録が1ヶ月分だけ（例：レシート2枚）で固定費も未入力だと、月支出が
    極端に小さく見えて「219ヶ月」式の非現実的な数字になる。固定費が
    入っているか、記録が2ヶ月以上にまたがるときだけ表示する。
    """
    return parse_yen(fixed_monthly_expense) > 0 or int(months_count or 0) >= 2


def calculate_dual_runway(
    current_cash=0,
    tax_reserve=0,
    avg_monthly_out=0,
    monthly_fixed_income=0,
    avg_variable_income=0,
    fixed_monthly_expense=0,
    essential_monthly_expense=0,
) -> dict:
    """「今のまま」と「会社を辞めたら」の2つの余白を同じ土台で計算する。

    - 毎月の支出 = 変動支出の平均（avg_monthly_out）
                 ＋ 固定費（fixed_monthly_expense）
                 ＋ 変動必須費（essential_monthly_expense）
    - 今のまま: 固定収入＋平均の変動収入 と 毎月の支出 の差。黒字なら月次の余りを返す。
    - 会社を辞めたら: 固定収入ゼロ。納税リザーブを除いた手元資金 ÷ 毎月の支出。
    金額はすべて円。月数は小数第1位までの文字列にしておく。
    """
    cash = parse_yen(current_cash)
    tax_reserve = max(0, parse_yen(tax_reserve))
    variable_out = max(0, parse_yen(avg_monthly_out))
    fixed_expense = max(0, parse_yen(fixed_monthly_expense))
    essential_expense = max(0, parse_yen(essential_monthly_expense))
    monthly_out = variable_out + fixed_expense + essential_expense
    fixed = max(0, parse_yen(monthly_fixed_income))
    variable = max(0, parse_yen(avg_variable_income))

    monthly_income = fixed + variable
    monthly_surplus = monthly_income - monthly_out
    net_cash = max(0, cash - tax_reserve)

    if monthly_out <= 0:
        now_label, now_months = "—", None
        quit_label, quit_months = "—", None
    else:
        if monthly_surplus > 0:
            now_label, now_months = f"黒字ペース（毎月 +¥{monthly_surplus:,}）", None
        elif monthly_surplus == 0:
            now_label, now_months = "収支均衡（余白キープ）", None
        else:
            now_months = _runway_months(net_cash, -monthly_surplus)
            now_label = runway_months_label(now_months, prefix="あと ")
        quit_months = _runway_months(net_cash, monthly_out)
        quit_label = runway_months_label(quit_months, prefix="あと ")

    return {
        "net_cash": net_cash,
        "monthly_fixed_income": fixed,
        "avg_variable_income": variable,
        "monthly_income": monthly_income,
        "monthly_out": monthly_out,
        "avg_variable_out": variable_out,
        "fixed_monthly_expense": fixed_expense,
        "essential_monthly_expense": essential_expense,
        "monthly_surplus": monthly_surplus,
        "tax_reserve": tax_reserve,
        "now_months": now_months,
        "now_label": now_label,
        "quit_months": quit_months,
        "quit_label": quit_label,
    }


# ==========================================
# Pro 明細編集 → un_transactions 差分（PATCH 用）
# ==========================================
# row_hash を構成する列。ここが変わると別取引扱いになるため row_hash も更新する。
# flow_type（入金/出金）も row_hash の材料なので、区分の変更で識別キーが変わる。
IDENTITY_FIELDS = ("tx_date", "flow_type", "partner", "amount")
# 画面編集で DB に反映する列。
SYNC_FIELDS = (
    "tx_date",
    "flow_type",
    "partner",
    "category",
    "cf_attribute",
    "amount",
    "memo",
    "tax_rate",
    "tax_amount",
    "invoice_no",
    "payment_method",
)


def _sync_value(field: str, value):
    if field in ("amount", "tax_rate", "tax_amount"):
        return parse_yen(value)
    if field == "tx_date":
        return normalize_date(value, default="")
    if field == "flow_type":
        return normalize_flow_type(value)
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


# ==========================================
# 文字サイズの基準（UN / Pro 共通）
# ==========================================
# iPhone（390px 幅）で読めることを最優先にした最小サイズ。
# 画面ごとに px を書き足すと、片方だけ小さいまま残るので、ここだけで決めて
# CSS 変数（--un-fs-*）として両アプリに配る。個別 CSS は必ずこの変数を参照する。
#
#   本文・説明文          16px 以上
#   注記・アイブロウ      14px（下限 13px。11〜12px は使わない）
#   補足・キャプション    16px
#     ※ Pro は以前、全文字を 16.8px に上げていたため、14px にすると
#       かえって小さくなる。両アプリで 16px に揃える。
#   セクション見出し      18px / 見出し 20px / 画面タイトル 24px
#   主役の数字            40px（残高・今月使っていいお金・UN スコア）
#   行間                  1.6〜1.7
#   タップ領域            44px 以上
TYPE_SCALE = {
    "body": "16px",
    "label": "16px",
    "caption": "16px",
    "note": "14px",
    "tab": "15px",
    "section": "18px",
    "heading": "20px",
    "title": "22px",
    "subnumber": "24px",
    "number": "40px",
    "lh_body": "1.7",
    "lh_small": "1.6",
    "tap": "44px",
}

# Streamlit の標準部品（本文・キャプション・ラベル・ボタン・入力欄・タブ・
# エクスパンダ・metric・アラート）を基準サイズへ寄せる。
# 画面固有の見た目（カードなど）は各アプリ側の CSS がこの変数を参照する。
_TYPOGRAPHY_CSS = """
<style>
:root {
    --un-fs-body: %(body)s;
    --un-fs-label: %(label)s;
    --un-fs-caption: %(caption)s;
    --un-fs-note: %(note)s;
    --un-fs-tab: %(tab)s;
    --un-fs-section: %(section)s;
    --un-fs-heading: %(heading)s;
    --un-fs-title: %(title)s;
    --un-fs-subnumber: %(subnumber)s;
    --un-fs-number: %(number)s;
    --un-lh-body: %(lh_body)s;
    --un-lh-small: %(lh_small)s;
    --un-tap: %(tap)s;
}

/* --- 本文・説明文（16px 以上） --- */
[data-testid="stAppViewContainer"],
[data-testid="stApp"] {
    font-size: var(--un-fs-body) !important;
    line-height: var(--un-lh-body);
}
[data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] p,
[data-testid="stAppViewContainer"] .stMarkdown p,
[data-testid="stAppViewContainer"] .stMarkdown li,
[data-testid="stAppViewContainer"] .stMarkdown td,
[data-testid="stAppViewContainer"] .stMarkdown th,
[data-testid="stAppViewContainer"] .stMarkdown blockquote {
    font-size: var(--un-fs-body) !important;
    line-height: var(--un-lh-body) !important;
}

/* --- 補足・キャプション（14px／下限 13px） --- */
[data-testid="stCaptionContainer"],
[data-testid="stCaptionContainer"] p,
[data-testid="stCaptionContainer"] li,
[data-testid="stCaptionContainer"] a,
.stCaption,
.stCaption p {
    font-size: var(--un-fs-caption) !important;
    line-height: var(--un-lh-small) !important;
}

/* --- 見出し --- */
[data-testid="stMarkdownContainer"] h4 {
    font-size: var(--un-fs-heading) !important;
    line-height: 1.5 !important;
}
[data-testid="stMarkdownContainer"] h5,
[data-testid="stMarkdownContainer"] h6 {
    font-size: var(--un-fs-section) !important;
    line-height: 1.5 !important;
}

/* --- 入力欄・ウィジェットのラベル（14px） --- */
[data-testid="stWidgetLabel"],
[data-testid="stWidgetLabel"] p,
[data-testid="stWidgetLabel"] label,
label p,
.stSelectbox label,
.stNumberInput label,
.stTextInput label,
.stDateInput label,
.stSlider label {
    font-size: var(--un-fs-label) !important;
    line-height: 1.5 !important;
}

/* --- ボタン（文字 16px・高さ 44px 以上） --- */
.stButton > button,
.stFormSubmitButton > button,
.stDownloadButton > button,
.stLinkButton > a {
    font-size: var(--un-fs-body) !important;
    line-height: 1.4 !important;
    min-height: var(--un-tap) !important;
}

/* --- 入力欄（文字 16px・高さ 44px 以上） --- */
[data-baseweb="input"],
[data-baseweb="base-input"] {
    min-height: var(--un-tap) !important;
}
[data-baseweb="input"] input,
[data-baseweb="base-input"] input,
textarea,
[data-baseweb="textarea"] textarea {
    font-size: var(--un-fs-body) !important;
    line-height: 1.5 !important;
}
[data-baseweb="select"] > div {
    min-height: var(--un-tap) !important;
}
/* パスワード表示切替（目のアイコン）は指で確実に押せる大きさにし、
   入力欄や装飾にクリックを遮られないようにする（2026-12-11 iPhone 実画面） */
/* 「Press Enter to submit form」ヒントは目アイコンと重なるため出さない */
[data-testid="InputInstructions"] { display: none !important; }
button[aria-label="Show password"],
button[aria-label="Hide password"],
button[aria-label="パスワードを表示"],
button[aria-label="パスワードを隠す"] {
    min-width: 44px !important;
    min-height: 44px !important;
    pointer-events: auto !important;
    position: relative;
    z-index: 2;
    touch-action: manipulation;
    -webkit-tap-highlight-color: transparent;
    overflow: hidden !important;
}
/* 切替後にアイコンが英字テキスト化しないよう Material Symbols を強制し、
   濃い入力欄でも見える色にする */
button[aria-label="Show password"] *,
button[aria-label="Hide password"] *,
button[aria-label="パスワードを表示"] *,
button[aria-label="パスワードを隠す"] * {
    font-family: "Material Symbols Rounded", "Material Icons" !important;
    font-size: 22px !important;
    line-height: 1 !important;
    letter-spacing: normal !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    color: inherit !important;
}
[data-baseweb="select"] div[role="button"],
[data-baseweb="menu"] li,
[role="option"] {
    font-size: var(--un-fs-body) !important;
}
[data-testid="stSliderTickBarMin"],
[data-testid="stSliderTickBarMax"],
[data-testid="stThumbValue"] {
    font-size: var(--un-fs-note) !important;
}
[data-testid="stRadio"] label p,
[data-testid="stCheckbox"] label p,
[data-testid="stToggle"] label p {
    font-size: var(--un-fs-body) !important;
}

/* --- タブ（文字 16px・タップ 44px） --- */
/* タブは 15px（16px だと UN の5タブが 390px 幅に収まらない） */
.stTabs [data-baseweb="tab"] {
    font-size: var(--un-fs-tab) !important;
    min-height: var(--un-tap) !important;
}
.stTabs [data-baseweb="tab"] p {
    font-size: var(--un-fs-tab) !important;
}
.stTabs [data-baseweb="tab"],
.stTabs [data-baseweb="tab"] p {
    white-space: nowrap !important;
}

/* --- エクスパンダの見出し（文字 16px・タップ 44px） --- */
[data-testid="stExpander"] summary {
    min-height: var(--un-tap) !important;
}
[data-testid="stExpander"] summary,
[data-testid="stExpander"] summary p {
    font-size: var(--un-fs-body) !important;
    line-height: 1.5 !important;
}

/* --- metric（ラベル 14px／数字は主役 40px） ---
   ※ 390px 幅の2列では長い金額が「…」で切れるので、折り返して全部見せる。 */
[data-testid="stMetricLabel"],
[data-testid="stMetricLabel"] p {
    font-size: var(--un-fs-label) !important;
    line-height: 1.5 !important;
}
[data-testid="stMetricValue"],
[data-testid="stMetricValue"] > div {
    font-size: var(--un-fs-number) !important;
    line-height: 1.2 !important;
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    word-break: normal;
    overflow-wrap: normal;
}
[data-testid="stMetricDelta"] {
    font-size: var(--un-fs-label) !important;
}

/* --- アラート・通知（本文 16px） --- */
[data-testid="stAlert"] p,
[data-testid="stAlert"] [data-testid="stMarkdownContainer"] p {
    font-size: var(--un-fs-body) !important;
    line-height: var(--un-lh-body) !important;
}

/* --- ファイルアップローダのボタン --- */
[data-testid="stFileUploader"] button {
    font-size: var(--un-fs-body) !important;
    min-height: var(--un-tap) !important;
}

/* --- 表（st.dataframe / st.data_editor）について ---
   表は canvas に描画され、文字サイズは CSS ではなくアプリ全体の基準サイズ
   （[theme] baseFontSize、既定 16px）× 0.875 で決まる。ここでは変えられないため、
   表の文字は既定の 14px のままになる（詳しくは PR の説明を参照）。 */
</style>
"""


def base_css() -> str:
    """両アプリ共通の文字サイズ基準（<style> ブロック全体）を返す。

    `st.set_page_config(...)` の直後に
    `st.markdown(base_css(), unsafe_allow_html=True)` で読み込む。
    画面固有の CSS はこの後に置き、色・レイアウトだけを上書きする。
    """
    return _TYPOGRAPHY_CSS % TYPE_SCALE


# ==========================================
# 接続診断（どの Supabase プロジェクト / アカウントを見ているか）
# ==========================================
def supabase_project_ref(url: str = "", key: str = "") -> str:
    """SUPABASE_URL / SUPABASE_KEY からプロジェクト参照（英数字20桁）を取り出す。

    Pro と UN が同じアカウント DB を見ているかを画面で確かめるための診断用。
    - URL が https://<ref>.supabase.co なら <ref>
    - キーが旧形式の JWT（anon / service_role）なら payload の ref
    どちらからも取れなければ空文字（publishable キーは JWT ではないので URL を見る）。
    """
    text = clean_text(url)
    match = re.search(r"https?://([a-z0-9]{16,24})\.supabase\.(?:co|in)", text)
    if match:
        return match.group(1)
    token = clean_text(key)
    parts = token.split(".")
    if len(parts) == 3:
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        try:
            decoded = json.loads(
                base64.urlsafe_b64decode(payload.encode("utf-8")).decode("utf-8")
            )
        except Exception:
            return ""
        ref = clean_text(decoded.get("ref")) if isinstance(decoded, dict) else ""
        if ref:
            return ref
    return ""


def mask_ref(ref: str) -> str:
    """診断表示用にプロジェクト参照を少しだけ隠す（例: ikt…etaa）。"""
    text = clean_text(ref)
    if len(text) <= 8:
        return text
    return f"{text[:4]}…{text[-4:]}"


# Supabase Auth の英語エラーを「次にやること」に翻訳する。
# そのまま出すと "Invalid login credentials" だけが残り、原因が分からなくなる。
AUTH_ERROR_HINTS = (
    (
        ("invalid login credentials", "invalid_grant"),
        "メールアドレスかパスワードが違います。レシー撮ると同じアカウントです。"
        "登録したメールアドレス・パスワードかご確認ください（別のメールアドレスを使っていませんか）。",
    ),
    (
        ("email not confirmed", "email_not_confirmed"),
        "メールアドレスの確認が済んでいません。届いている確認メールのリンクを開いてから"
        "ログインしてください。下の「確認メールを再送する」から送り直せます。",
    ),
    (
        ("user already registered", "already registered"),
        "このメールアドレスは登録済みです。「ログイン」タブからお入りください。",
    ),
    (
        ("password should be at least", "weak password"),
        "パスワードが短すぎます。8文字以上で設定してください。",
    ),
    (
        (
            "rate limit",
            "too many requests",
            "over_email_send_rate_limit",
            "over_request_rate_limit",
            "for security purposes",
            "you can only request this after",
        ),
        "短時間に何度も試したため一時的に制限されています。1分ほど待ってから、もう一度お試しください。",
    ),
    (
        ("signups not allowed", "signup is disabled"),
        "このプロジェクトでは新規登録が無効になっています。管理者にお問い合わせください。",
    ),
    (
        ("invalid api key", "no api key", "apikey"),
        "SUPABASE_KEY が正しくありません（Streamlit Secrets をご確認ください）。",
    ),
    (
        ("failed to fetch", "timed out", "timeout", "urlopen", "connection"),
        "サーバーに接続できませんでした。通信環境を確認して、もう一度お試しください。",
    ),
)


def auth_error_hint(message) -> str:
    """Supabase Auth のエラー文言を、利用者が次にできることに変える。

    該当がなければ元の文言をそのまま返す（情報を落とさない）。
    """
    raw = clean_text(message)
    low = raw.lower()
    for needles, hint in AUTH_ERROR_HINTS:
        if any(needle in low for needle in needles):
            return hint
    return raw


def auth_response_user(response) -> dict:
    """Supabase Auth 応答から user オブジェクトを取り出す。

    token 応答は ``{"user": {...}}``、signup（確認待ち）や
    ``GET /auth/v1/user`` は user 自体が返ることがある。どちらでも
    同じ形で扱えるようにする。
    """
    if not isinstance(response, dict):
        return {}
    user = response.get("user")
    if isinstance(user, dict):
        return user
    if any(key in response for key in ("email_confirmed_at", "confirmed_at", "identities")):
        return response
    if response.get("id") and response.get("email"):
        return response
    return {}


def email_confirmation_state(response) -> bool | None:
    """メール確認済みかどうかを True / False / None（判定材料なし）で返す。

    Supabase は確認済みなら ``email_confirmed_at``（旧称 ``confirmed_at``）に
    日時を入れ、未確認なら null にする。どちらのキーも無い応答は、
    確認済みとも未確認とも決めつけず None にして、呼び出し側で
    ``GET /auth/v1/user`` を引いて確かめる。
    """
    user = auth_response_user(response)
    if not user:
        return None
    for key in ("email_confirmed_at", "confirmed_at"):
        if clean_text(user.get(key)):
            return True
    if any(key in user for key in ("email_confirmed_at", "confirmed_at")):
        return False
    return None


def is_email_not_confirmed_error(message) -> bool:
    """ログイン失敗が「メール未確認」によるものか。"""
    low = clean_text(message).lower()
    return "email not confirmed" in low or "email_not_confirmed" in low


def is_rate_limit_error(message) -> bool:
    """送信間隔・回数の制限エラーか（Supabase の英語文言も含む）。"""
    low = clean_text(message).lower()
    return any(
        needle in low
        for needle in (
            "rate limit",
            "too many requests",
            "over_email_send_rate_limit",
            "over_request_rate_limit",
            "for security purposes",
            "you can only request this after",
        )
    )


def is_already_registered_error(message) -> bool:
    """登録済みメールでの再登録エラーか。"""
    low = clean_text(message).lower()
    return (
        "already registered" in low
        or "already been registered" in low
        or "email_exists" in low
        or "email exists" in low
        or "user_already_exists" in low
    )


# 新規登録直後の確認待ち画面の文言。Supabase は列挙防止のため、登録済みの
# メールでも成功のように応答して確認メールを送らないことがある。その場合に
# 「メールが来ない」と困らないよう、ログインを試す案内を必ず添える。
EMAIL_CONFIRMATION_SENT_MESSAGE = (
    "確認メールを送信しました。届かない場合は迷惑メールフォルダと、"
    "入力したアドレスをご確認ください。既に登録済みの場合はメールは届きませんので、"
    "ログインをお試しください。メール内のリンクを開いて登録を完了してから、"
    "ログインしてください。"
)
EMAIL_NOT_CONFIRMED_MESSAGE = (
    "メール確認が完了していません。確認メールのリンクを開いて登録を完了してから、"
    "ログインしてください。"
)


# 解析（OCR）まわりの例外は、API の生応答（"503 UNAVAILABLE {'error': ...}" の
# ような JSON 混じりの原文）をそのまま画面に出さない。混雑・一時障害かどうか
# だけ原文から判定し、利用者向けの短い文言に置き換える（原文はログ側で見る）。
_OCR_BUSY_MARKERS = (
    "503",
    "unavailable",
    "high demand",
    "overloaded",
    "resource_exhausted",
    "429",
    "too many requests",
    "rate limit",
    "deadline exceeded",
    "timed out",
)


def ocr_error_is_busy(exc) -> bool:
    """解析例外が「混雑・一時障害」系かどうか（原文には出さない判定専用）。"""
    raw = clean_text(exc).lower()
    return any(marker in raw for marker in _OCR_BUSY_MARKERS)


def friendly_ocr_error(exc) -> str:
    """Gemini 等の解析例外を、画面に出せる利用者向け文言に変える。

    戻り値は「理由」だけ（ファイル名は呼び出し側で付ける）。
    混雑・一時障害なら「少し待ってから」、それ以外は画像の確認を促す。
    """
    if ocr_error_is_busy(exc):
        return (
            "混み合っているため読み取れませんでした。"
            "少し待ってから、もう一度お試しください。"
        )
    return "読み取れませんでした。画像を確認して、もう一度お試しください。"


# ==========================================
# B段階: 日次の目安・初期設定の判定・パスワード再設定・法的表示
# ==========================================

def daily_allowance(spendable, today=None) -> dict:
    """「今月使っていいお金」を「今日使っていいお金」に日割りする（FlowUp の日次 HUD 対応）。

    土台の spendable は「手元資金 − 納税リザーブ − 毎月の支出 1 ヶ月分」という
    すでに実支出を反映した余白なので、今日の支出を二重に引かず、単純に
    月末までの残り日数（今日を含む）で割るのが整合的。

    戻り値: {"daily": 1日あたり円, "days_left": 今日を含む残り日数,
             "spendable": 土台の金額, "month_end": 月末日 (date)}
    """
    base = max(0, parse_yen(spendable))
    if today is None:
        today = date.today()
    if isinstance(today, datetime):
        today = today.date()
    if today.month == 12:
        next_month = date(today.year + 1, 1, 1)
    else:
        next_month = date(today.year, today.month + 1, 1)
    month_end = next_month - timedelta(days=1)
    days_left = max(1, (month_end - today).days + 1)
    return {
        "daily": base // days_left,
        "days_left": days_left,
        "spendable": base,
        "month_end": month_end,
    }


def monthly_budget_allowance(
    income=0,
    fixed_expense=0,
    savings_goal=0,
    tax_reserve_monthly=0,
    spent_this_month=0,
    today=None,
) -> dict:
    """「今日使っていいお金」を月予算から出す（残高基準にしない）。

    月予算 = 収入 − 固定費 − 貯蓄目標（毎月の積立）− 税金の取り置き（月割）。
    そこから今月すでに使った変動支出を引いた残りを、月末までの残り日数で
    割る。手元資金（残高）は土台にしないので、貯蓄できるお金 ¥0 の月に
    「残高のほぼ全部を使ってよい」表示にはならない。
    収入または固定費が未設定（0）のときは ready=False で、呼び出し側は
    数字の代わりに設定案内を出す。
    """
    income_yen = max(0, parse_yen(income))
    fixed_yen = max(0, parse_yen(fixed_expense))
    savings_yen = max(0, parse_yen(savings_goal))
    tax_yen = max(0, parse_yen(tax_reserve_monthly))
    spent_yen = max(0, parse_yen(spent_this_month))
    budget = income_yen - fixed_yen - savings_yen - tax_yen
    remaining = max(0, budget - spent_yen)
    daily = daily_allowance(remaining, today=today)
    return {
        "ready": income_yen > 0 and fixed_yen > 0,
        "income": income_yen,
        "fixed_expense": fixed_yen,
        "savings_goal": savings_yen,
        "tax_reserve_monthly": tax_yen,
        "budget": budget,
        "spent_this_month": spent_yen,
        "remaining": remaining,
        "daily": daily["daily"],
        "days_left": daily["days_left"],
    }


def needs_onboarding(tx_count, fixed_items, completed=False) -> bool:
    """数字の初期設定（オンボーディング）を出すべきかを判定する。

    条件: まだ取引が 1 件もなく、固定収入・固定費もどちらも未登録で、
    本人が「完了／あとで」を選んだ記録がないこと。
    既存ユーザーでも取引・固定収支が空の人には出るが、その場合は
    「あとで設定する」で 1 タップで閉じられる前提（呼び出し側で担保する）。
    """
    if completed:
        return False
    if int(tx_count or 0) > 0:
        return False
    income_total, expense_total = summarize_fixed_items(fixed_items)
    return income_total <= 0 and expense_total <= 0


def build_recover_endpoint(redirect_to: str) -> str:
    """Supabase Auth のパスワード再設定メール送信用エンドポイントを組み立てる。

    再設定リンクの戻り先（redirect_to）をアプリの URL に向ける。
    戻り先で新しいパスワードを確定する操作は、ログイン後の設定画面の
    パスワード変更で行う（GoTrue の recovery セッションは URL ハッシュで
    返るため、Streamlit 側では受け取れない。verified フローと同じ割り切り）。
    """
    import urllib.parse

    return "recover?redirect_to=" + urllib.parse.quote(str(redirect_to or ""), safe="")


# --- 明細CSV（人が見る表の書き出し） -----------------------------------------
# レシー撮るの明細一覧（Excel の1枚目「経費明細一覧」）と同じ列。
# 単体の書き出しはダウンロードボタン（iPhone で戻れない画面へ遷移）を
# やめ、この CSV を「共有・保存」ボタンで渡す（2026-12-10）。
# ZIP の中にも、この明細CSVと勘定科目別集計CSVが入る（Excel は入れない）。
DETAIL_CSV_COLUMNS = [
    "日付", "取引先・店名", "勘定科目", "税込金額", "税率(%)",
    "消費税額", "インボイス番号", "支払方法", "摘要・品目", "画像ファイル名",
]


def build_detail_csv(records: list) -> bytes:
    """レコードを明細CSV（UTF-8 BOM付き）で返す。

    列は Excel の1枚目「経費明細一覧」と同じ（DETAIL_CSV_COLUMNS）。
    Excel でそのまま開けるよう BOM を付け、税込金額は Excel 側と
    同じく整数にそろえる（読めない値は 0）。
    """
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(DETAIL_CSV_COLUMNS)
    for rec in records or []:
        row = []
        for col in DETAIL_CSV_COLUMNS:
            value = rec.get(col, "")
            if col == "税込金額":
                try:
                    value = int(float(value))
                except (TypeError, ValueError):
                    value = 0
            elif value is None:
                value = ""
            row.append(value)
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


SUMMARY_CSV_COLUMNS = ["勘定科目", "税込金額"]


def build_summary_csv(records: list) -> bytes:
    """レコードを勘定科目別集計CSV（UTF-8 BOM付き）で返す。

    Excel の2枚目「勘定科目別集計」と同じ列・集計（科目ごとに税込金額を
    合計し、金額の大きい順）。ZIP の中に明細CSVと一緒に入る。
    税込金額は明細CSVと同じく整数にそろえる（読めない値は 0）。
    """
    totals: dict = {}
    order: list = []
    for rec in records or []:
        category = rec.get("勘定科目", "")
        if category is None:
            category = ""
        try:
            amount = int(float(rec.get("税込金額", "")))
        except (TypeError, ValueError):
            amount = 0
        if category not in totals:
            totals[category] = 0
            order.append(category)
        totals[category] += amount
    ranked = sorted(order, key=lambda c: -totals[c])
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(SUMMARY_CSV_COLUMNS)
    for category in ranked:
        writer.writerow([category, totals[category]])
    return buf.getvalue().encode("utf-8-sig")


# --- 保存時の iPhone・iPad 向け案内 ------------------------------------------
# iPhone のアプリ内ブラウザやホーム画面アイコンから開いた場合、
# st.download_button を押すと「○○で開く」「その他...」だけの iOS の
# 文書画面に切り替わり、「完了」も「戻る」も無くてアプリに戻れない
# （2026-12-10 実機スクリーンショットで確認。当初案内の「プレビューの
# 完了を押す」は、その画面には無いボタンだったので誤りだった）。
# そのためダウンロードボタンは廃止し、保存は画面が切り替わらない
# 共有・保存ボタン（build_share_button）だけにした。両アプリの
# 保存ボタンの下に caption で出す。
IOS_DOWNLOAD_NOTE = (
    "iPhone・iPadの場合：保存は上の「共有・保存」ボタンから行ってください。"
    "共有シートがその場で開くので、画面は切り替わりません。"
    "ボタンが出ないときは、Safariで開き直すと出ることがあります。"
)
IOS_ZIP_DOWNLOAD_NOTE = "ZIPは「ファイル」アプリでタップすると中身を開けます。"


def ios_download_note(zip_file: bool = False) -> str:
    """保存ボタンの下に出す iPhone 向け案内文（ZIP のときは解凍の一言を足す）。"""
    if zip_file:
        return IOS_DOWNLOAD_NOTE + IOS_ZIP_DOWNLOAD_NOTE
    return IOS_DOWNLOAD_NOTE


# --- 共有・保存ボタン（Web Share API） -----------------------------------------
# st.download_button は iPhone のアプリ内ブラウザ／ホーム画面（Chrome の
# 無い WebView）だと「○○で開く」だけの文書画面へ遷移して戻れなくなる。
# Web Share API（navigator.share with files）なら共有シートがその場で
# 開くので画面が切り替わらない。呼び出し側は返った HTML を
# components.html(html, height=54) で描く前提。
# Web Share 非対応のデスクトップ等ではダウンロードに落とす。
# iPhone・iPad で非対応のときだけ JS 側でボタン自体を隠す。
# データは base64 で HTML に埋めるため、大きいファイルは描画しない。
SHARE_BUTTON_MAX_BYTES = 6 * 1024 * 1024


def build_share_button(
    data: bytes,
    filename: str,
    mime: str,
    label: str = "共有・保存",
) -> str:
    """Web Share API でファイルを共有・保存するボタンの HTML を返す。

    components.html 用の文字列。6MB を超えるデータ（と空データ）は
    埋め込みが重いので空文字列を返し、呼び出し側は描画を省く。
    """
    if not data or len(data) > SHARE_BUTTON_MAX_BYTES:
        return ""
    b64 = base64.b64encode(data).decode("ascii")
    # 同じ画面に複数置いても id が衝突しないよう、内容から接尾辞を作る。
    suffix = hashlib.md5(data).hexdigest()[:8]
    button_id = f"share-btn-{suffix}"
    return f"""<style>
  html, body {{ margin: 0; padding: 0; }}
  #{button_id} {{
    display: block; width: 100%; box-sizing: border-box;
    padding: 0.6rem 1rem; min-height: 3rem;
    font-size: 1.02rem; font-weight: 700; font-family: inherit; line-height: 1.4;
    letter-spacing: 0.02em;
    /* iframe 内では文字色 inherit が黒になり、半透明背景越しに
       UN の濃色画面が透けると黒文字×濃色で読めなくなる。
       背景・文字色とも明示して、どちらのアプリでも読める形にする。 */
    color: #1c1a17; background: #ffffff;
    border: 1.5px solid #8a8378; border-radius: 0.85rem;
    cursor: pointer;
  }}
  #{button_id}:hover {{ border-color: #5c564c; background: #f5f1ea; }}
</style>
<button id="{button_id}" type="button">{html.escape(label)}</button>
<script>
(function () {{
  var btn = document.getElementById({json.dumps(button_id)});
  var file = null;
  try {{
    var binary = atob({json.dumps(b64)});
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    file = new File([bytes], {json.dumps(filename)}, {{ type: {json.dumps(mime)} }});
  }} catch (e) {{ file = null; }}
  var canShareFiles = !!(file && navigator.canShare
    && navigator.canShare({{ files: [file] }}));
  if (!canShareFiles) {{
    // Web Share 非対応（デスクトップ等）ではダウンロードに落とす。
    // iPhone・iPad はダウンロードで文書画面に遷移して戻れないため、
    // 従来どおり隠して案内文に任せる。
    var isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent || "")
      || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (file && !isIOS) {{
      btn.addEventListener("click", function () {{
        var url = URL.createObjectURL(file);
        var a = document.createElement("a");
        a.href = url;
        a.download = {json.dumps(filename)};
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () {{ URL.revokeObjectURL(url); }}, 4000);
      }});
      return;
    }}
    btn.style.display = "none";
    // ボタンだけ隠すと components.html の iframe（height=54）が
    // 空白として残るため、枠ごと畳む（出力ページの大きな余白対策）。
    try {{
      var frame = window.frameElement;
      if (frame) {{
        var wrap = frame.closest('[data-testid="stElementContainer"]')
          || frame.parentElement;
        if (wrap) wrap.style.display = "none";
        frame.style.height = "0";
      }}
    }} catch (e) {{}}
    return;
  }}
  btn.addEventListener("click", function () {{
    navigator.share({{ files: [file] }}).catch(function () {{}});
  }});
}})();
</script>"""


def build_multi_share_button(
    files,
    label: str = "まとめて共有・保存",
    primary: bool = False,
    fallback_zip=None,
    zip_first: bool = False,
) -> str:
    """複数のファイルを1回の共有シートで渡すボタンの HTML を返す。

    zip_first=True のときは、まず fallback_zip の ZIP 1つだけを共有し、
    その端末が ZIP を共有できないときだけ files をそのまま渡す。
    2026-12-17 ONLEE 実機（iPhone Safari）：写真と CSV を複数ファイルで
    渡すと「"ファイル"に保存」で CSV しか残らなかった。1つの ZIP なら
    共有シートに渡るのは1ファイルだけなので、写真が落ちない。

    files は (bytes, ファイル名, MIME) の並び。iPhone の共有シートは
    複数ファイルでも「"ファイル"に保存」で一度に保存できる。ZIP は
    ブラウザによっては共有できない種類として扱われボタンごと隠れる
    ことがあるため（2026-12-17 体験で写真が保存できなかった件）、
    写真と CSV はそのままの形で渡す。Web Share 非対応のデスクトップは
    fallback_zip=(bytes, ファイル名) があればその ZIP をダウンロードする。
    合計が SHARE_BUTTON_MAX_BYTES を超える・空のときは空文字列を返す。
    """
    items = [(d, n, m) for d, n, m in (files or []) if d]
    if not items:
        return ""
    if sum(len(d) for d, _n, _m in items) > SHARE_BUTTON_MAX_BYTES:
        return ""
    payload = [
        {"b64": base64.b64encode(d).decode("ascii"), "name": n, "type": m}
        for d, n, m in items
    ]
    fallback = None
    if fallback_zip and fallback_zip[0] and len(fallback_zip[0]) <= SHARE_BUTTON_MAX_BYTES:
        fallback = {
            "b64": base64.b64encode(fallback_zip[0]).decode("ascii"),
            "name": fallback_zip[1],
            "type": "application/zip",
        }
    digest = hashlib.md5()
    for d, n, _m in items:
        digest.update(n.encode("utf-8"))
        digest.update(d)
    button_id = f"multi-share-btn-{digest.hexdigest()[:8]}"
    zip_first_js = "true" if (zip_first and fallback) else "false"
    if primary:
        colors = "color: #ffffff; background: #1c1a17; border: 1.5px solid #1c1a17;"
        hover = "background: #3a3631;"
    else:
        colors = "color: #1c1a17; background: #ffffff; border: 1.5px solid #8a8378;"
        hover = "border-color: #5c564c; background: #f5f1ea;"
    return f"""<style>
  html, body {{ margin: 0; padding: 0; }}
  #{button_id} {{
    display: block; width: 100%; box-sizing: border-box;
    padding: 0.6rem 1rem; min-height: 3rem;
    font-size: 1.02rem; font-weight: 700; font-family: inherit; line-height: 1.4;
    letter-spacing: 0.02em;
    {colors}
    border-radius: 0.85rem;
    cursor: pointer;
  }}
  #{button_id}:hover {{ {hover} }}
</style>
<button id="{button_id}" type="button">{html.escape(label)}</button>
<script>
(function () {{
  var btn = document.getElementById({json.dumps(button_id)});
  function toFile(item) {{
    var binary = atob(item.b64);
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new File([bytes], item.name, {{ type: item.type }});
  }}
  var files = [];
  var fallback = null;
  try {{
    files = {json.dumps(payload)}.map(toFile);
    var fb = {json.dumps(fallback)};
    if (fb) fallback = toFile(fb);
  }} catch (e) {{ files = []; }}
  function canShareSet(set) {{
    return !!(set.length && navigator.canShare && navigator.canShare({{ files: set }}));
  }}
  var shareSet = null;
  if ({zip_first_js} && fallback && canShareSet([fallback])) {{
    shareSet = [fallback];
  }} else if (canShareSet(files)) {{
    shareSet = files;
  }}
  if (!shareSet) {{
    var isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent || "")
      || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    var dl = fallback || (files.length === 1 ? files[0] : null);
    if (dl && !isIOS) {{
      btn.addEventListener("click", function () {{
        var url = URL.createObjectURL(dl);
        var a = document.createElement("a");
        a.href = url;
        a.download = dl.name;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(function () {{ URL.revokeObjectURL(url); }}, 4000);
      }});
      return;
    }}
    btn.style.display = "none";
    try {{
      var frame = window.frameElement;
      if (frame) {{
        var wrap = frame.closest('[data-testid="stElementContainer"]')
          || frame.parentElement;
        if (wrap) wrap.style.display = "none";
        frame.style.height = "0";
      }}
    }} catch (e) {{}}
    return;
  }}
  btn.addEventListener("click", function () {{
    navigator.share({{ files: shareSet }}).catch(function () {{}});
  }});
}})();
</script>"""


# --- 会員登録の同意（2026-12-14 発売前必須対応） -----------------------------
# 1) 利用規約・プライバシーポリシー同意は必須（未同意は登録不可）。
# 2) 案内メール（使い方・新機能等）は特定電子メール法に合わせ事前同意
#    （オプトイン、デフォルトOFF）。チェックした方にのみ送る。
#    確認メール・課金前通知など取引上必要なメールはこの同意の対象外。
TERMS_CONSENT_LABEL = "利用規約とプライバシーポリシーに同意します（必須）"
MARKETING_EMAIL_CONSENT_LABEL = "使い方や新機能のご案内メールを受け取る（任意）"
TERMS_CONSENT_REQUIRED_MESSAGE = (
    "登録するには、利用規約とプライバシーポリシーへの同意が必要です。"
    "チェックを入れてください。"
)


def signup_consent_error(terms_agreed) -> str:
    """規約同意が無ければ登録を止める警告文を返す（同意済みなら空文字）。"""
    return "" if terms_agreed else TERMS_CONSENT_REQUIRED_MESSAGE


def signup_consent_metadata(terms_agreed, marketing_opt_in, agreed_at=None) -> dict:
    """同意の記録を Supabase user_metadata 用 dict で返す。

    同意日時（JST ISO形式）まで残し、案内メール送信可否を後から
    判定できるようにする。案内メールは marketing_email_opt_in が
    True の方にのみ送ること。
    """
    stamp = agreed_at or datetime.now(timezone(timedelta(hours=9))).isoformat(
        timespec="seconds"
    )
    return {
        "terms_agreed": bool(terms_agreed),
        "terms_agreed_at": stamp if terms_agreed else None,
        "marketing_email_opt_in": bool(marketing_opt_in),
        "marketing_email_opted_at": stamp if marketing_opt_in else None,
    }


# --- 法的表示（利用規約・プライバシー・特商法） -------------------------------
# 単一ファイル構成の Streamlit アプリには独立ページが作れないため、両アプリとも
# フッターの折りたたみでこの文面を表示する（C4）。
# ※ 所在地・電話番号は正式表記（東京都中央区新富1-4-5-401 / 03-5542-0152）。
#    料金・解約条件は 2026-12-11 のアプリ別確定条件（レシー撮る: FREE
#    月150件常設＋Standard 月額550円／年額5,500円で月1,000件、体験なし・即時課金、
#    月額は最低3か月分・解約申請はいつでも可能。UN: 月額880円／年額8,800円・税込、申込時に
#    決済手段登録・最初の2ヶ月無料・自動課金、解約は課金日の15日前まで）と
#    一致させてある。
#    公開ページ docs/legal.html と本文を一致させること。
LEGAL_SECTIONS = (
    (
        "利用規約",
        """本サービス（「レシー撮る」および「UN｜金持ちのキャッシュフロー」、以下「本サービス」）は、オンリー株式会社（以下「当社」）が提供します。

1. 本サービスは、レシート等の読み取り、収支の記録、キャッシュフローの可視化を支援するツールです。税務申告の正確性を保証するものではなく、最終的な申告内容はご自身（または税理士）でご確認ください。また、本サービスは投資助言・金融商品の勧誘を行うものではありません。表示される金額・スコアは目安であり、将来の収支や資産の増減を保証するものではありません。
2. 無料利用の範囲：「レシー撮る」は、決済手段の登録なしに、FREEで月150件までレシート等を読み取ることができます。「UN｜金持ちのキャッシュフロー」は、有料プランの申込により、最初の2ヶ月間を無料で利用できます（次項）。
3. 有料プラン：「レシー撮る」のStandardは月額 550円／年額 5,500円（税込）で、月1,000件までレシート等を読み取ることができます。無料体験はなく、申込時に決済手段を登録していただき、初回料金が申込時に課金されます。以後は月額プランの場合は毎月、年額プランの場合は毎年、自動で更新・課金されます。なお、Standard月額プランは最低3か月分の課金となります。「UN｜金持ちのキャッシュフロー」の有料プランは月額 880円／年額 8,800円（税込）です。申込時に決済手段を登録していただき、申込から最初の2ヶ月間は無料です。無料期間の終了日（課金日）に、選択したプランの料金が登録された決済手段へ自動で課金され、以後は月額プランの場合は毎月、年額プランの場合は毎年、自動で更新・課金されます。
4. 解約：「レシー撮る」のStandardは、いつでも解約を申請できます。月額プランで契約開始から3か月以内に申請した場合は、3か月目の期間末日に解約の効力が生じ、それまでの更新課金が行われます。3か月経過後または年額プランの解約は、支払い済み期間の末日に効力が生じます。効力が生じるまではご利用いただけます。当社は、更新課金日の7日前に、登録メールアドレス宛てのメール等により課金予定をお知らせします。「UN｜金持ちのキャッシュフロー」は、課金日の15日前までに解約を申請した場合、その課金は行われません。課金日の15日前を過ぎてから解約を申請した場合は、次回課金が行われたうえで、その課金に対応する期間の末日に解約の効力が生じます。解約の効力が生じるまでは、ご利用いただけます。当社は、解約期限（課金日の15日前）および課金日の7日前に、登録メールアドレス宛てのメール等により課金予定をお知らせします。アプリストア内課金を利用する場合、解約および返金は各ストアの定める規則によります。
5. 友達紹介：招待リンクから登録した方と招待した方の両方に、アプリごとに次の特典を付与します。「レシー撮る」は、招待された方が最初のレシートを登録した時点で、両方のStandard（月1,000件まで）を1ヶ月（30日）無料とします。「UN｜金持ちのキャッシュフロー」は、招待された方のお支払い方法の登録が完了した時点で、両方の無料期間を1ヶ月（30日）延長します。招待1人ごとに1ヶ月ずつ積み上がりますが、特典の残りは最大3ヶ月（90日）までです。すでに有料課金中の方には、無料期間の代わりに次回請求から月額料金1ヶ月分を差し引きます。ご自身の招待リンクの利用、同一アプリでの特典の重複受取はできません。不正な利用が確認された場合、当社は特典を取り消すことがあります。
6. アカウント登録は、確認メールのリンクを開いてメールアドレスの確認が完了した時点で完了し、確認が完了するまでは本サービスを利用できません。アカウント（メールアドレス・パスワード）の管理はご自身の責任で行ってください。第三者への貸与・譲渡はできません。
7. 法令または公序良俗に反する利用、他者の権利を侵害する利用、当社の運営を妨げる行為を禁止します。
8. 本サービスの内容は、予告なく変更・中断・終了することがあります。これにより生じた損害について、当社は故意または重過失がある場合を除き責任を負いません。
9. 本規約は日本法に準拠します。
（2026年12月14日 制定・改定）""",
    ),
    (
        "プライバシーポリシー",
        """当社は、本サービスの提供にあたり次の情報を取り扱います。

- アカウント情報（メールアドレス）と、ご本人が入力・撮影したレシート画像および収支データ：アカウントに紐づけて当社のデータベース（Supabase）に保存します。ログインすると端末を変えても復元できます。
- お支払い情報：ウェブ決済は Stripe が、アプリストア内課金は各ストアが処理し、カード番号そのものを当社が保持することはありません。
- レシート画像の読み取りには Google Gemini（Google LLC が提供する AI 解析サービス、米国）を利用します。解析に必要な範囲でのみ画像を送信します。
- 取得した情報は、本サービスの提供・改善のためにのみ利用し、法令に基づく場合を除き第三者に提供しません。
- 使い方や新機能のご案内メールは、登録時に同意いただいた方にのみ送信します。同意はいつでも撤回（配信停止）できます。確認メールや課金前のお知らせなど、契約・取引上必要なメールは、同意の有無にかかわらず送信します。
- 個人情報の開示・訂正・削除のご請求や、その他のお問い合わせは info@onleeone.com（メール）までご連絡ください。退会時にアカウントと紐づくデータを削除します。
- 委託先：データベース・認証に Supabase、決済に Stripe、レシート読み取りに Google Gemini（Google LLC、米国）を利用します。これらの事業者のサーバーは日本国外（米国等）に所在する場合があります。当社は、アクセス制限等の安全管理措置を講じ、委託先を適切に監督します。
- 本ポリシーは2026年12月14日に改定しました。""",
    ),
    (
        "特定商取引法に基づく表記・解約条件",
        """- 販売事業者：オンリー株式会社
- 代表者：李粲淑
- 所在地：東京都中央区新富1-4-5-401
- 電話番号：03-5542-0152
- お問い合わせ：info@onleeone.com（メール）
- 販売価格：「レシー撮る」Standard月額 550円／年額 5,500円（月1,000件まで。FREEは月150件まで無料）、「UN｜金持ちのキャッシュフロー」月額 880円／年額 8,800円（いずれも税込）
- 商品代金以外の必要料金：インターネット接続料金等はお客様のご負担です。
- 支払方法・時期：クレジットカード（Stripe）。「レシー撮る」Standardは、申込時に決済手段を登録していただき、初回料金が申込時に課金されます（無料体験はありません）。Standard月額プランは最低3か月分の課金となります。以後は月額プランの場合は毎月、年額プランの場合は毎年、自動で更新・課金されます。「UN｜金持ちのキャッシュフロー」は、申込時に決済手段を登録していただき、申込から最初の2ヶ月間は無料です。無料期間の終了日に初回料金が課金され、以後は月額プランの場合は毎月、年額プランの場合は毎年、自動で更新・課金されます。アプリストア内課金を利用する場合は、各ストアの定める支払方法・時期によります。
- 提供時期：申込完了後、直ちにご利用いただけます。
- 課金前の通知：当社は、「レシー撮る」については更新課金日の7日前に、「UN｜金持ちのキャッシュフロー」については解約期限（課金日の15日前）および課金日の7日前に、登録メールアドレス宛てのメール等により課金予定をお知らせします。
- 解約：アプリ内の「ご契約・お支払い情報の確認」（Stripe ご契約管理ページ）から解約を申請できます。「レシー撮る」Standardはいつでも申請できます。月額プランで契約開始から3か月以内に申請した場合は、3か月目の期間末日までご利用いただけ、それまでの更新課金が行われたうえで解約の効力が生じます。3か月経過後または年額プランは、支払い済み期間の末日までご利用いただけます。解約の効力発生後の更新課金は行われません。「UN｜金持ちのキャッシュフロー」は、課金日の15日前までに申請した場合、その課金は行われず、無料期間中はその終了日まで、課金後は支払い済み期間の末日までご利用いただけます。課金日の15日前を過ぎてから申請した場合は、次回課金が行われたうえで、その課金に対応する期間の末日に解約の効力が生じます。アプリストア内課金を利用する場合は、各ストアの定める規則に従って解約してください。
- 返金：デジタルサービスの性質上、支払い済み料金の返金は原則として行いません（法令上必要な場合を除きます）。アプリストア内課金分の返金は、各ストアの定める規則によります。""",
    ),
)


def legal_markdown() -> str:
    """法的表示の全文を Markdown 文字列で返す（両アプリのフッター表示用）。"""
    parts = []
    for title, body in LEGAL_SECTIONS:
        parts.append(f"### {title}\n\n{body}")
    return "\n\n".join(parts)


# Streamlit 本体が英語で出す部品（ファイル選択・表ツールバー等）を
# 日本語表示に寄せるための DOM 置換スクリプト（両アプリ共通）。
# Streamlit にはロケール設定がないため、表示テキストと aria-label /
# title だけを置き換える。タブタイトル初期値「Streamlit」や URL が
# 画面で変わらない点は Streamlit 本体の仕様で、ここでは直せない。
STREAMLIT_UI_JA_JS = r"""
<script>
(function() {
  const doc = (window.parent && window.parent.document) || document;
  if (!doc) return;
  doc.documentElement.lang = "ja";
  if (doc.documentElement.dataset.uiJaLocalize) return;
  doc.documentElement.dataset.uiJaLocalize = "1";
  const TEXT = {
    "Drag and drop files here": "ここにファイルをドラッグ＆ドロップ",
    "Browse files": "ファイルを選択",
    "Show password": "パスワードを表示",
    "Hide password": "パスワードを隠す",
    "Download": "ダウンロード",
    "Search": "検索",
    "Add row": "行を追加",
    "Delete row": "行を削除",
    "Delete": "削除",
    "Undo": "元に戻す",
    "Redo": "やり直す",
    "Clear all": "すべて消去",
    "Fullscreen": "全画面表示",
    "Exit fullscreen": "全画面を終了",
    "No results": "該当なし",
    "Skip to main content": "本文へスキップ",
    "Running...": "処理中…",
    "Please wait...": "お待ちください…"
  };
  function jaText(value) {
    if (!value) return value;
    const trimmed = value.trim();
    if (TEXT[trimmed]) return value.replace(trimmed, TEXT[trimmed]);
    const limit = trimmed.match(/^Limit ([0-9.]+\s*[KMG]?B) per file/i);
    if (limit) return "1ファイルあたり上限 " + limit[1];
    const limit2 = trimmed.match(/^Limit ([0-9.]+\s*[KMG]?B) per file\s*[•·-]\s*(.+)$/i);
    if (limit2) return "1ファイルあたり上限 " + limit2[1] + "・" + limit2[2];
    return value;
  }
  function localize() {
    doc.documentElement.lang = "ja";
    doc.querySelectorAll('[data-testid="stIconMaterial"]').forEach(function(el) {
      el.setAttribute("aria-hidden", "true");
      el.setAttribute("translate", "no");
    });
    doc.querySelectorAll(
      '[data-testid="stFileUploader"], [data-testid="stDataFrame"], ' +
      '[data-testid="stDataEditor"], [data-testid="stStatusWidget"]'
    ).forEach(function(zone) {
      const walker = doc.createTreeWalker(zone, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const next = jaText(node.nodeValue);
        if (next !== node.nodeValue) node.nodeValue = next;
      }
    });
    doc.querySelectorAll("[aria-label], [title]").forEach(function(el) {
      ["aria-label", "title"].forEach(function(attr) {
        const cur = el.getAttribute(attr);
        const next = jaText(cur);
        if (next && next !== cur) el.setAttribute(attr, next);
      });
    });
  }
  let scheduled = false;
  function schedule() {
    if (scheduled) return;
    scheduled = true;
    setTimeout(function() { scheduled = false; localize(); }, 120);
  }
  localize();
  new MutationObserver(schedule).observe(doc.body, {
    childList: true, subtree: true, characterData: true
  });
})();
</script>
"""


def page_language_script() -> str:
    """ページ言語（lang=ja）と Streamlit 本体部品の日本語化スクリプト。

    PR#25 で page_language_script() として両アプリから注入する形に
    統一された。監修修正の STREAMLIT_UI_JA_JS に lang=ja・
    「本文へスキップ」・アイコン名の読み上げ抑止を統合済み。
    """
    return STREAMLIT_UI_JA_JS
