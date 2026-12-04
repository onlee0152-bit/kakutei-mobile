"""レシート・PDF の読み取り（撮るだけ確定申告 Pro）を両アプリで共有する。

- `kakutei_pro.py`（単体の無料版・10件まで）
- `un_cashflow.py`（UN メンバー向けの一体型タブ）

同じ抽出ルール・同じ保存行の形を使うため、Pro で撮ったものが UN の明細に
そのまま出る。ここは streamlit に依存しない（UI は呼び出し側）。
google-genai は解析実行時だけ読み込むので、単体テストは API キー無しで動く。
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile

from un_common import (
    ACCOUNT_CATEGORIES,
    clean_text,
    classify_cf_attribute,
    make_row_hash,
    normalize_date,
    parse_yen,
)

# 既定モデル（kakutei_pro.py の PRIMARY_MODEL と同じ）
DEFAULT_MODEL = "gemini-3.1-flash-lite"

# 1リクエストで受け付ける画像/PDF の種類
IMAGE_MIME_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
    "heic": "image/heic",
    "heif": "image/heic",
}


def mime_type_for(filename: str, declared: str = "") -> str:
    """アップロードされたファイルの MIME を決める（宣言より拡張子を信じる）。"""
    name = clean_text(filename).lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in IMAGE_MIME_TYPES:
        return IMAGE_MIME_TYPES[ext]
    declared = clean_text(declared).lower()
    if declared in IMAGE_MIME_TYPES.values():
        return declared
    return "image/jpeg"


def is_pdf(filename: str, declared: str = "") -> bool:
    return mime_type_for(filename, declared) == "application/pdf"


def receipt_prompt() -> str:
    """レシートから抜く項目の指示（Pro / UN 共通）。"""
    return (
        "レシート・領収書・請求書から項目を抽出し、JSONのみで返してください。\n"
        "- date: 日付（YYYY-MM-DD形式。不明時は今日の日付）\n"
        "- store: 取引先・店舗名\n"
        f"- category: 勘定科目（次から1つ選択: {', '.join(ACCOUNT_CATEGORIES)}）\n"
        "- amount: 税込合計金額（整数）\n"
        "- tax_rate: 主な消費税率（10 または 8 または 0）\n"
        "- tax_amount: 消費税額（整数。記載なければ税込金額から逆算）\n"
        "- invoice_no: インボイス登録番号（Tから始まる13桁。なければ空文字）\n"
        "- payment_method: 支払方法（現金 / クレジットカード / 電子マネー・QR / 振込 / 不明）\n"
        "- summary: 主な品目・用途の簡潔な説明"
    )


def receipt_schema() -> dict:
    """Gemini の response_schema（JSON 構造を固定する）。"""
    return {
        "type": "OBJECT",
        "properties": {
            "date": {"type": "STRING"},
            "store": {"type": "STRING"},
            "category": {"type": "STRING"},
            "amount": {"type": "INTEGER"},
            "tax_rate": {"type": "INTEGER"},
            "tax_amount": {"type": "INTEGER"},
            "invoice_no": {"type": "STRING"},
            "payment_method": {"type": "STRING"},
            "summary": {"type": "STRING"},
        },
        "required": [
            "date",
            "store",
            "category",
            "amount",
            "tax_rate",
            "tax_amount",
            "invoice_no",
            "payment_method",
            "summary",
        ],
    }


def parse_json_text(raw_text: str) -> dict:
    """モデルの返答（```json 付きもあり得る）を dict にする。"""
    text = clean_text(raw_text)
    if text.startswith("```"):
        text = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("```")
        ).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("レシートの読み取り結果が想定の形ではありません。")
    return data


def analyze_receipt_bytes(
    api_key: str,
    data_bytes: bytes,
    mime_type: str = "image/jpeg",
    model: str = DEFAULT_MODEL,
    client_factory=None,
) -> dict:
    """画像/PDF を Gemini に渡して項目を抜く。

    client_factory(api_key) を差し替えればテストできる（既定は google-genai）。
    失敗は呼び出し側で画面に出すので、ここでは例外をそのまま投げる。
    """
    if not clean_text(api_key):
        raise RuntimeError("GEMINI_API_KEY が未設定です。")

    if client_factory is None:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents=[types.Part.from_bytes(data=data_bytes, mime_type=mime_type), receipt_prompt()],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=receipt_schema(),
                temperature=0.1,
            ),
        )
        raw_text = getattr(response, "text", "") or ""
    else:
        client = client_factory(api_key)
        raw_text = client.analyze(data_bytes, mime_type, model, receipt_prompt(), receipt_schema())

    return parse_json_text(raw_text)


def normalize_receipt(parsed: dict) -> dict:
    """モデルの出力を、画面・DB で使う値に整える（欠損・文字列金額に強い）。"""
    parsed = parsed or {}
    category = clean_text(parsed.get("category"))
    if category not in ACCOUNT_CATEGORIES:
        category = category or "雑費"
    try:
        tax_rate = int(parsed.get("tax_rate") or 10)
    except (TypeError, ValueError):
        tax_rate = 10
    if tax_rate not in (0, 8, 10):
        tax_rate = 10
    return {
        "date": normalize_date(parsed.get("date"), default=""),
        "store": clean_text(parsed.get("store")),
        "category": category,
        "amount": parse_yen(parsed.get("amount")),
        "tax_rate": tax_rate,
        "tax_amount": parse_yen(parsed.get("tax_amount")),
        "invoice_no": clean_text(parsed.get("invoice_no")),
        "payment_method": clean_text(parsed.get("payment_method")),
        "summary": clean_text(parsed.get("summary")),
    }


def receipt_to_record(parsed: dict, image_filename: str = "") -> dict:
    """UN / Pro の画面レコード（日本語カラム）にする。"""
    item = normalize_receipt(parsed)
    return {
        "日付": item["date"],
        "取引先・店名": item["store"],
        "勘定科目": item["category"],
        "税込金額": item["amount"],
        "税率(%)": item["tax_rate"],
        "消費税額": item["tax_amount"],
        "インボイス番号": item["invoice_no"],
        "支払方法": item["payment_method"],
        "摘要・品目": item["summary"],
        "画像ファイル名": image_filename,
    }


def receipt_to_transaction(
    parsed: dict,
    email: str,
    row_hash: str = "",
    memo_suffix: str = "",
) -> dict:
    """un_transactions の1行にする（Pro / UN 一体型の共通保存形）。

    source は 'kakutei_pro' にして、UN の明細でも「確定申告 Pro 由来」と分かるようにする。
    amount が 0 の行は作らない（呼び出し側で弾く）。
    """
    item = normalize_receipt(parsed)
    date_str = normalize_date(item["date"])
    partner = item["store"]
    memo = item["summary"]
    if memo_suffix:
        memo = f"{memo} {memo_suffix}".strip()
    return {
        "user_email": clean_text(email).lower(),
        "row_hash": row_hash or make_row_hash(date_str, "出金", partner, item["amount"]),
        "tx_date": date_str,
        "flow_type": "出金",
        "partner": partner,
        "category": item["category"],
        "cf_attribute": classify_cf_attribute(item["category"], "出金"),
        "amount": item["amount"],
        "memo": memo,
        "source": "kakutei_pro",
    }


def safe_filename_part(value: str, fallback: str = "receipt") -> str:
    """画像ファイル名に使える文字だけ残す。"""
    text = re.sub(r"[^0-9A-Za-z_\-.]+", "_", clean_text(value))
    return text.strip("_") or fallback


def record_key(date_str, store, amount) -> tuple:
    """同一日・同一店名・同一金額の判定キー。"""
    return (
        normalize_date(date_str, default=""),
        clean_text(store).lower(),
        parse_yen(amount),
    )


def next_record_hash(existing: list[dict], date_str: str, store, amount) -> str:
    """同じ日付・店名・金額のレシートが既にある場合、2件目以降に別キーを振る。

    同じ店で同じ金額を1日に2回買った場合でも、2枚目が黙って消えないようにする。
    """
    key = record_key(date_str, store, amount)
    seq = sum(
        1
        for rec in existing or []
        if isinstance(rec, dict)
        and record_key(rec.get("日付"), rec.get("取引先・店名"), rec.get("税込金額")) == key
    )
    return make_row_hash(key[0], "出金", key[1], key[2], seq=seq)


def receipt_image_filename(date_str, seq: int, ext: str = "jpg") -> str:
    """ZIP に入れるレシート画像のファイル名（Pro と同じ「日付_連番.拡張子」）。"""
    day = normalize_date(date_str, default="").replace("-", "") or "undated"
    clean_ext = re.sub(r"[^0-9A-Za-z]", "", str(ext or "").lower()) or "jpg"
    try:
        number = max(1, int(seq))
    except (TypeError, ValueError):
        number = 1
    return f"{day}_{number:03d}.{clean_ext}"


IMAGE_INDEX_COLUMNS = ["日付", "取引先・内容", "金額", "画像ファイル名"]


def build_receipt_zip(
    excel_bytes: bytes,
    excel_name: str,
    images: dict | None = None,
    index_rows: list[dict] | None = None,
) -> bytes:
    """Excel とレシート画像を1つの ZIP にまとめる（Pro の「画像もZIPに同梱する」と同じ形）。

    images は {ファイル名: 画像/PDF のバイト}。index_rows があれば
    `receipts/index.csv`（日付・取引先・金額・画像ファイル名）も入れて、
    Excel の明細と画像を突き合わせられるようにする。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        if excel_bytes and excel_name:
            zf.writestr(excel_name, excel_bytes)
        for name, data in (images or {}).items():
            if not name or data is None:
                continue
            zf.writestr(f"receipts/{name}", data)
        rows = [row for row in (index_rows or []) if isinstance(row, dict)]
        if rows:
            text = io.StringIO()
            writer = csv.DictWriter(text, fieldnames=IMAGE_INDEX_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, "") for key in IMAGE_INDEX_COLUMNS})
            zf.writestr("receipts/index.csv", text.getvalue().encode("utf-8-sig"))
    return buf.getvalue()


def summarize_records(records: list[dict]) -> dict:
    """画面レコードの件数と合計（出力前の確認用）。"""
    rows = [rec for rec in records or [] if isinstance(rec, dict)]
    total = sum(parse_yen(rec.get("税込金額")) for rec in rows)
    return {"count": len(rows), "total": total}
