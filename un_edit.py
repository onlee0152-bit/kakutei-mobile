"""明細（un_transactions）の画面上編集を、DB への差分に変える。

UN の「明細」タブで、取り込んだ取引の日付・区分・金額・科目・メモを直したり、
重複した行を消したりできるようにする。画面（st.data_editor）と DB の間で
何を足し・直し・消すかは、ここで一度だけ決める（テストできるように streamlit 非依存）。

編集の反映は「保存」ボタンを押したときだけ行う。編集中は何も書き換えないので、
行を間違えて消してしまっても、保存する前に戻せる。
"""
from __future__ import annotations

from un_common import (
    SYNC_FIELDS,
    classify_cf_attribute,
    clean_text,
    dedupe_row_hashes,
    make_row_hash,
    normalize_date,
    normalize_flow_type,
    parse_yen,
    transaction_identity_changed,
    transaction_patch_payload,
)

# 明細エディタに出す列（ID は内部用で画面には出さない）
ID_COLUMN = "ID"
DISPLAY_COLUMNS = ("日付", "区分", "取引先・内容", "勘定科目", "金額", "メモ")
EDIT_COLUMNS = (ID_COLUMN,) + DISPLAY_COLUMNS

FLOW_OPTIONS = ("入金", "出金")

# 変更内容を画面に出すときの日本語名
FIELD_LABELS = {
    "tx_date": "日付",
    "flow_type": "区分",
    "partner": "取引先",
    "category": "勘定科目",
    "cf_attribute": "CF属性",
    "amount": "金額",
    "memo": "メモ",
}

# 追加行の出所（あとから「手で足した行」と分かるように）
MANUAL_SOURCE = "un_edit"


def db_row_to_edit_row(row: dict) -> dict:
    """un_transactions の1行を、明細エディタの1行にする。"""
    row = row or {}
    return {
        ID_COLUMN: row.get("id"),
        "日付": str(row.get("tx_date") or "")[:10],
        "区分": normalize_flow_type(row.get("flow_type")),
        "取引先・内容": clean_text(row.get("partner")),
        "勘定科目": clean_text(row.get("category")),
        "金額": parse_yen(row.get("amount")),
        "メモ": clean_text(row.get("memo")),
    }


def _row_to_tx(row: dict, row_hash: str = "") -> dict:
    """エディタの1行を un_transactions の形（PATCH 比較用）にする。"""
    row = row or {}
    flow_type = normalize_flow_type(row.get("区分"))
    category = clean_text(row.get("勘定科目")) or "雑費"
    return {
        "row_hash": clean_text(row_hash),
        "tx_date": normalize_date(row.get("日付"), default=""),
        "flow_type": flow_type,
        "partner": clean_text(row.get("取引先・内容")),
        "category": category,
        "cf_attribute": classify_cf_attribute(category, flow_type),
        "amount": parse_yen(row.get("金額")),
        "memo": clean_text(row.get("メモ")),
    }


def row_label(row: dict) -> str:
    """削除の確認などに出す短い説明。"""
    row = row or {}
    return (
        f"{str(row.get('日付') or '')[:10]} / "
        f"{clean_text(row.get('取引先・内容')) or '（取引先なし）'} / "
        f"¥{parse_yen(row.get('金額')):,}"
    )


def _is_blank_row(row: dict) -> bool:
    """data_editor で行を足しただけ（全欄が空）の行は無視する。"""
    if not isinstance(row, dict):
        return True
    return not any(
        clean_text(row.get(key)) for key in ("日付", "取引先・内容", "勘定科目", "メモ")
    ) and parse_yen(row.get("金額")) <= 0


def build_transaction_plan(original_rows: list[dict], edited_rows: list[dict]) -> dict:
    """明細エディタの結果を、更新・追加・削除の差分にする。

    original_rows は DB から読んだ行（id / row_hash / tx_date / flow_type /
    partner / category / cf_attribute / amount / memo を持つ）。
    edited_rows は st.data_editor の値を dict にしたもの（ID 列つき）。

    戻り値:
      updates: [{"id": 1, "payload": {...}, "label": "...", "changes": ["金額", ...]}]
      inserts: [{"日付": ..., "区分": ..., ...}]  （保存時に user_email などを足す）
      deletes: [{"id": 1, "label": "..."}]
      unchanged: 変更のない行数
    """
    original = [row for row in (original_rows or []) if isinstance(row, dict)]
    by_id = {row.get("id"): row for row in original}
    edited = [row for row in (edited_rows or []) if isinstance(row, dict)]

    plan = {"updates": [], "inserts": [], "deletes": [], "unchanged": 0, "warnings": []}
    seen_ids: set = set()

    for row in edited:
        if _is_blank_row(row):
            continue
        row_id = row.get(ID_COLUMN)
        if row_id in (None, "") or row_id not in by_id:
            plan["inserts"].append({key: row.get(key) for key in DISPLAY_COLUMNS})
            continue
        seen_ids.add(row_id)
        old_row = by_id[row_id]
        old_tx = _row_to_tx(
            {
                "日付": old_row.get("tx_date"),
                "区分": old_row.get("flow_type"),
                "取引先・内容": old_row.get("partner"),
                "勘定科目": old_row.get("category"),
                "金額": old_row.get("amount"),
                "メモ": old_row.get("memo"),
            },
            row_hash=old_row.get("row_hash", ""),
        )
        # DB に保存されている CF属性を優先（分類規則を変えても勝手に書き換えない）
        old_tx["cf_attribute"] = clean_text(old_row.get("cf_attribute")) or old_tx["cf_attribute"]
        new_tx = _row_to_tx(row, row_hash=old_row.get("row_hash", ""))
        # 日付が読み取れない（打ち間違い）ときは、元の日付のまま保存して知らせる
        if not new_tx["tx_date"]:
            new_tx["tx_date"] = old_tx["tx_date"]
            plan.setdefault("warnings", []).append(
                f"{row_label(db_row_to_edit_row(old_row))}: 日付を読み取れないため、"
                "元の日付のまま保存します"
            )
        # 金額 0 はクラウドに送らない（入出金として意味を持たないため）
        if new_tx["amount"] <= 0:
            plan.setdefault("warnings", []).append(
                f"{row_label(db_row_to_edit_row(old_row))}: 金額が 0 のため保存しません"
            )
            continue

        new_hash = ""
        if transaction_identity_changed(old_tx, new_tx):
            new_hash = make_row_hash(
                new_tx["tx_date"], new_tx["flow_type"], new_tx["partner"], new_tx["amount"]
            )
        payload = transaction_patch_payload(old_tx, new_tx, new_row_hash=new_hash)
        if not payload:
            plan["unchanged"] += 1
            continue
        fields = [field for field in SYNC_FIELDS if field in payload and field != "row_hash"]
        plan["updates"].append(
            {
                "id": row_id,
                "payload": payload,
                "label": row_label(db_row_to_edit_row(old_row)),
                "fields": fields,
                "changes": [FIELD_LABELS.get(field, field) for field in fields],
            }
        )

    for row in original:
        row_id = row.get("id")
        if row_id in seen_ids:
            continue
        plan["deletes"].append({"id": row_id, "label": row_label(db_row_to_edit_row(row))})

    return plan


def plan_is_empty(plan: dict) -> bool:
    plan = plan or {}
    return not (plan.get("updates") or plan.get("inserts") or plan.get("deletes"))


def describe_plan(plan: dict) -> str:
    """保存前に出す要約（例: 更新 2件 ・ 追加 1件 ・ 削除 1件）。"""
    plan = plan or {}
    parts = []
    if plan.get("updates"):
        parts.append(f"更新 {len(plan['updates'])}件")
    if plan.get("inserts"):
        parts.append(f"追加 {len(plan['inserts'])}件")
    if plan.get("deletes"):
        parts.append(f"削除 {len(plan['deletes'])}件")
    if not parts:
        return "変更はありません。"
    return " ・ ".join(parts)


def build_insert_rows(plan: dict, email: str) -> list[dict]:
    """追加行を un_transactions の行にする（row_hash は呼び出し側で重複調整）。"""
    rows = []
    for row in (plan or {}).get("inserts", []):
        amount = parse_yen(row.get("金額"))
        if amount <= 0:
            continue
        flow_type = normalize_flow_type(row.get("区分"))
        category = clean_text(row.get("勘定科目")) or "雑費"
        partner = clean_text(row.get("取引先・内容"))
        date_str = normalize_date(row.get("日付"))
        rows.append(
            {
                "user_email": clean_text(email).lower(),
                "row_hash": make_row_hash(date_str, flow_type, partner, amount),
                "tx_date": date_str,
                "flow_type": flow_type,
                "partner": partner,
                "category": category,
                "cf_attribute": classify_cf_attribute(category, flow_type),
                "amount": amount,
                "memo": clean_text(row.get("メモ")),
                "source": MANUAL_SOURCE,
            }
        )
    dedupe_row_hashes(rows)
    return rows


def apply_plan(plan: dict, patch_one, delete_one, insert_many) -> dict:
    """差分を実行する。I/O は呼び出し側の関数に任せる（テストしやすくするため）。

    patch_one(row_id, payload) -> 更新件数
    delete_one(row_id) -> 削除件数
    insert_many(rows) -> 追加件数
    payload の row_hash が既存行と衝突したら、row_hash を外して1度だけ再送する。
    """
    result = {"updated": 0, "added": 0, "deleted": 0, "failed": []}
    plan = plan or {}

    for item in plan.get("updates", []):
        payload = dict(item.get("payload") or {})
        try:
            result["updated"] += int(patch_one(item.get("id"), payload) or 0)
        except Exception as exc:
            if "row_hash" in payload and _is_duplicate_hash_error(exc):
                payload.pop("row_hash", None)
                try:
                    result["updated"] += int(patch_one(item.get("id"), payload) or 0)
                    result["failed"].append(
                        f"{item.get('label', '')}: 同じ日付・取引先・金額の明細がすでにあるため、"
                        "識別キーは変えずに内容だけ更新しました"
                    )
                except Exception as retry_exc:
                    result["failed"].append(f"{item.get('label', '')}: 更新できませんでした（{retry_exc}）")
            else:
                result["failed"].append(f"{item.get('label', '')}: 更新できませんでした（{exc}）")

    for item in plan.get("deletes", []):
        try:
            result["deleted"] += int(delete_one(item.get("id")) or 0)
        except Exception as exc:
            result["failed"].append(f"{item.get('label', '')}: 削除できませんでした（{exc}）")

    inserts = plan.get("insert_rows") or []
    if inserts:
        try:
            result["added"] += int(insert_many(inserts) or 0)
        except Exception as exc:
            result["failed"].append(f"追加できませんでした（{exc}）")

    return result


def _is_duplicate_hash_error(exc) -> bool:
    message = str(exc).lower()
    return any(token in message for token in ("409", "23505", "duplicate key", "conflict"))
