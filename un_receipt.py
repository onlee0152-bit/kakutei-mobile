"""レシート・PDF の読み取り（レシー撮る）を両アプリで共有する。

- `kakutei_pro.py`（単体の無料版・10件まで）
- `un_cashflow.py`（UN メンバー向けの一体型タブ）

同じ抽出ルール・同じ保存行の形を使うため、Pro で撮ったものが UN の明細に
そのまま出る。ここは streamlit に依存しない（UI は呼び出し側）。
google-genai は解析実行時だけ読み込むので、単体テストは API キー無しで動く。
"""
from __future__ import annotations

import csv
import io
import itertools
import json
import logging
import re
import threading
import time
import unicodedata
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from un_common import (
    TAX_RATE_UNKNOWN,
    coerce_tax_rate,
    tax_rate_label,
    ACCOUNT_CATEGORIES,
    clean_text,
    classify_cf_attribute,
    make_row_hash,
    normalize_date,
    parse_yen,
)

# 既定モデル（kakutei_pro.py の PRIMARY_MODEL と同じ）
DEFAULT_MODEL = "gemini-3.1-flash-lite"

# Gemini 呼び出しの上限（F: ハング防止と再試行）
# timeout は google-genai の HttpOptions にそのまま渡すミリ秒。
DEFAULT_TIMEOUT_MS = 60_000
# 失敗したら 1 回だけ再試行する（合計 2 回まで）。
DEFAULT_MAX_RETRIES = 1
RETRY_BACKOFF_SECONDS = 0.8
# 複数枚の並列解析（A）の同時実行数。Gemini 側のレート制限に当たらない程度。
DEFAULT_MAX_WORKERS = 4

# 生成クライアントの使い回し（F）。呼び出しごとに作ると接続の初期化が毎回走る。
# キーは (api_key, timeout_ms)。genai.Client はスレッドセーフに使える。
_CLIENT_CACHE: dict = {}
_CLIENT_CACHE_LOCK = threading.Lock()

# 読み取り失敗の切り分け用ログ（2026-12-11 追加）。
# 画面には親切なエラー表示だけを出し、生の API エラー文は出さない方針のため、
# 原因（キーの無効・権限／混雑／タイムアウト／パース失敗）はサーバーログ側で
# 判別できるようにする。API キーと画像データは絶対にログへ出さない。
logger = logging.getLogger("un_receipt")


def _error_status_code(exc: Exception) -> int | None:
    """google-genai 等の例外から HTTP ステータスらしき値を拾う。"""
    for attr in ("code", "status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and 100 <= value <= 599:
            return value
    response = getattr(exc, "response", None)
    value = getattr(response, "status_code", None)
    if isinstance(value, int) and 100 <= value <= 599:
        return value
    return None


def classify_ocr_error(exc: Exception) -> str:
    """読み取り例外をログ・再試行判定用のカテゴリに分ける。

    - key_or_permission: API キー無効・権限不足（再試行しても直らない）
    - quota_or_busy: レート制限・混雑・一時障害（時間を置けば直りうる）
    - timeout: タイムアウト
    - parse: 応答が空・JSON として読めない
    - other: その他
    """
    status = _error_status_code(exc)
    text = str(exc).lower()
    if status in (401, 403) or any(
        marker in text
        for marker in (
            "api key not valid",
            "api_key_invalid",
            "invalid api key",
            "permission denied",
            "permission_denied",
            "unauthenticated",
        )
    ):
        return "key_or_permission"
    if status == 400 and "api key" in text:
        return "key_or_permission"
    if status in (429, 500, 502, 503, 504) or any(
        marker in text
        for marker in ("resource_exhausted", "quota", "overloaded", "unavailable")
    ):
        return "quota_or_busy"
    if "timeout" in text or "timed out" in text or "deadline" in text:
        return "timeout"
    if isinstance(exc, (ValueError, json.JSONDecodeError)) or "empty response" in text:
        return "parse"
    return "other"


def _log_ocr_failure(
    exc: Exception,
    *,
    api_key: str,
    model: str,
    mime_type: str,
    data_len: int,
    attempt: int,
    attempts: int,
) -> str:
    """失敗1回分をサーバーログへ出す（キー・画像は出さない）。カテゴリを返す。"""
    category = classify_ocr_error(exc)
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "<redacted>")
    logger.warning(
        "receipt OCR failed: category=%s error_type=%s status=%s "
        "model=%s mime=%s bytes=%d attempt=%d/%d message=%s",
        category,
        type(exc).__name__,
        _error_status_code(exc),
        model,
        mime_type,
        data_len,
        attempt + 1,
        attempts,
        message[:300],
    )
    return category


def _shared_client(api_key: str, timeout_ms: int):
    """API キー＋タイムアウト単位で genai.Client を保持して使い回す。"""
    cache_key = (api_key, int(timeout_ms))
    with _CLIENT_CACHE_LOCK:
        client = _CLIENT_CACHE.get(cache_key)
        if client is None:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=int(timeout_ms)),
            )
            _CLIENT_CACHE[cache_key] = client
        return client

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


# 勘定科目の判定基準（プロンプト用）。科目名だけを渡すとモデルの癖で
# ばらつくため、特に混同しやすい境界を文章で固定する。
CATEGORY_GUIDELINES = (
    "【勘定科目の判定基準】\n"
    "- 科目は店名だけで決めず、必ず品目（summary）を見て判断してください。\n"
    "- コンビニ・スーパー: 品目優先です。文房具・電池・日用品など業務に使う物は 消耗品費。"
    "来客・打合せ用と分かる飲食物は 会議費。食材・飲料だけで用途が読み取れない場合は"
    " 消耗品費 とし、category_confidence を low にしてください（断定しない）。\n"
    "- カフェ・飲食店: 打合せ・商談に伴う飲食は 会議費、取引先をもてなす飲食は 接待交際費。"
    "1人分の飲食は、業務中の利用として 会議費 に統一してください（雑費に落とさない）。"
    "ただし合計が10,000円以下の1人分の飲食は、下の1人あたりルールで 会議費 が"
    "確定するため、category_confidence は low にしないでください。\n"
    "- 飲食の1人あたり1万円ルール（2024年改正）: 領収書から人数が読み取れる場合のみ、"
    "税込合計÷人数で判定してください。1人あたり10,000円以下なら 会議費、10,000円を"
    "超えるなら 接待交際費。人数が読み取れない場合は1人あたりを計算せず、人数を"
    "推測して決めないでください。その場合、合計が10,000円以下なら1人あたりも必ず"
    "10,000円以下になるため 会議費 でよく low は不要ですが、合計が10,000円を超える"
    "場合は科目が人数次第で変わるため category_confidence を low にしてください。\n"
    "- 交通: 電車・バス・タクシー・駐車場代は 旅費交通費。ガソリン・車検・修理・"
    "自動車保険など車そのものの維持費は 車両費。月極駐車場の賃料は 地代家賃。\n"
    "- Amazon・ホームセンター・文具店: 文房具・PC周辺機器・日用品は 消耗品費。"
    "ソフトウェア購入・サブスクリプション・クラウド利用料・電話/ネット回線は 通信費、"
    "決済・振込・発行などの手数料は 支払手数料。\n"
    "- 税金・公課の納付書（固定資産税・自動車税・印紙代・各種証明書の発行手数料など）は"
    " 租税公課。水道・電気・ガス料金は 水道光熱費。\n"
    "- 家賃・事務所賃料は 地代家賃。新聞・書籍・雑誌・有料記事は 新聞図書費。"
    "チラシ・広告出稿・看板・Web広告は 広告宣伝費。人に作業を依頼した対価は 外注工賃。"
    "備品・設備の修理は 修繕費。\n"
    "- 販売する商品や材料の仕入れと分かる場合だけ 仕入高（自分で使う物は 消耗品費）。"
    "商品を送る宅配便・梱包資材は 荷造運賃（書類の郵送・切手は 通信費）。"
    "従業員向けと明記された飲食物・慶弔・健康診断は 福利厚生費。"
    "火災・賠償責任などの事業用の損害保険は 保険料（非課税。自動車保険は 車両費）。\n"
    "- どの科目にも決めきれない場合だけ 雑費 とし、その場合は category_confidence を"
    "必ず low にしてください。"
)

# 飲食費の1人あたり判定の上限（2024年改正）。税込合計÷人数がこの額以下なら
# 会議費、超えるなら接待交際費。人数が読めない場合は適用しない。
PER_PERSON_MEETING_LIMIT = 10000

# プロンプトに載せる過去分類ヒントの上限（プロンプトを太らせないため）。
MAX_STORE_HINTS = 30


def receipt_prompt(store_hints: dict | None = None) -> str:
    """レシートから抜く項目の指示（Pro / UN 共通）。

    store_hints は {取引先名: 勘定科目} の「このユーザーの過去の分類」。
    同じ取引先では過去の分類に寄せるようモデルへ伝える（最終判断はモデル側で、
    品目から明らかに異なる場合は品目を優先させる）。
    """
    lines = [
        "レシート・領収書・請求書から項目を抽出し、JSONのみで返してください。",
        "- date: 日付（YYYY-MM-DD形式。不明時は今日の日付）",
        "- store: 取引先・店舗名",
        f"- category: 勘定科目（次から1つ選択: {', '.join(ACCOUNT_CATEGORIES)}）",
        "- category_confidence: 勘定科目の確信度（high / low のどちらか）。"
        "品目が読み取れない、複数の科目に当てはまって決めきれない、"
        "判定基準で low と指定された場合は low にしてください。",
        "- amount: 税込合計金額（整数）。返品・返金の伝票は、「返金額」の欄に"
        "符号がなくても「合計」の符号どおりマイナスの整数にしてください。",
        "- is_refund: 返品・返金・取消の伝票なら true（「レジマイナス」「返品」"
        "「返金額」「取消」の表示がある、または合計や支払額に - や ▲ が付いて"
        "いる）。通常の購入は false。返品の案内文があるだけのレシートや、"
        "値引きの行だけがマイナスの購入レシートは false。",
        "- party_count: 飲食の人数（「○名様」「人数」などが領収書に明記されている"
        "場合のみ整数。不明時は 0）。品目の個数や金額から人数を推測しないでください。"
        "会議費・接待交際費の1人あたり判定にだけ使います。",
        "- tax_rate: 主な消費税率（10 または 8 または 1 または 0）。"
        "レシートの税率の表記や消費税額から判断してください。0 は非課税・"
        "不課税と分かる場合だけです。判断できない場合は -1 にしてください"
        "（日付や店の種類だけで推測しないでください）。",
        "- tax_amount: 消費税額（整数。レシートに書かれた額をそのまま。"
        "記載がなければ 0）",
        "- tax_breakdown: 税率が2種類以上あるレシートだけ、税率ごとに1要素の配列。"
        "1種類だけなら空配列。食料品のレシートに数円のレジ袋（10%）があるときも"
        "2種類です。返品・返金の伝票でも同じように出します。"
        "各要素は tax_rate（10 / 8 / 1 / 0、分からなければ -1）、"
        "amount（その税率の対象の税込合計。外税（税抜）で書かれていれば消費税を"
        "足した額、内税なら書かれた額のまま。消費税額が 0 円でも金額は省かない。"
        "読み取れなければ 0 とし、推測しない。各要素を足すと全体の amount に"
        "なります）、tax_amount（その税率の消費税額。記載がなければ 0）、"
        "category（その品目に合う勘定科目）、summary（その税率の主な品目）。",
        "- invoice_no: インボイス登録番号（Tから始まる13桁。なければ空文字）",
        "- payment_method: 支払方法（現金 / クレジットカード / 電子マネー・QR / 振込 / 不明）",
        "- summary: 主な品目・用途の簡潔な説明",
        "",
        CATEGORY_GUIDELINES,
    ]
    hints = [
        (clean_text(store), clean_text(category))
        for store, category in (store_hints or {}).items()
        if clean_text(store) and clean_text(category) in ACCOUNT_CATEGORIES
    ][:MAX_STORE_HINTS]
    if hints:
        lines += [
            "",
            "【このユーザーの過去の分類】",
            "同じ取引先のレシートでは、品目から明らかに異なると分かる場合を除き、"
            "原則として次の科目に合わせてください。",
        ]
        lines += [f"- {store}: {category}" for store, category in hints]
    return "\n".join(lines)


def receipt_schema() -> dict:
    """Gemini の response_schema（JSON 構造を固定する）。"""
    return {
        "type": "OBJECT",
        "properties": {
            "date": {"type": "STRING"},
            "store": {"type": "STRING"},
            "category": {"type": "STRING"},
            # 確信度は任意項目（required に入れない）。古い応答・他経路の応答に
            # 無くても、パース側の既定値（high）で下位互換を保つ。
            "category_confidence": {"type": "STRING"},
            "amount": {"type": "INTEGER"},
            # 返品・返金の伝票か（金額をマイナスにする）。
            "is_refund": {"type": "BOOLEAN"},
            # 人数は任意項目（required に入れない）。読めない応答でも壊れない。
            "party_count": {"type": "INTEGER"},
            "tax_rate": {"type": "INTEGER"},
            "tax_amount": {"type": "INTEGER"},
            "invoice_no": {"type": "STRING"},
            "payment_method": {"type": "STRING"},
            "summary": {"type": "STRING"},
            # 税率が混ざるレシートの内訳（1種類なら空配列）。
            "tax_breakdown": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "tax_rate": {"type": "INTEGER"},
                        "amount": {"type": "INTEGER"},
                        "tax_amount": {"type": "INTEGER"},
                        "category": {"type": "STRING"},
                        "summary": {"type": "STRING"},
                    },
                    "required": ["tax_rate", "amount", "tax_amount"],
                },
            },
        },
        "required": [
            "date",
            "store",
            "category",
            "amount",
            "is_refund",
            "tax_rate",
            "tax_amount",
            "invoice_no",
            "payment_method",
            "summary",
            "tax_breakdown",
        ],
    }


def normalize_store_name(store) -> str:
    """取引先名の照合キー（表記ゆれを吸収する）。

    全角/半角を寄せ（NFKC）、大小文字と空白の違いを無視する。
    支店名などの除去はしない（別店舗を誤って同一視しないため）。
    """
    text = unicodedata.normalize("NFKC", clean_text(store)).lower()
    return re.sub(r"\s+", "", text)


# 履歴行から取引先・科目を取り出すときのキー候補（画面レコード形 / DB 形の両対応）
_STORE_KEYS = ("取引先・店名", "取引先・内容", "partner", "store")
_CATEGORY_KEYS = ("勘定科目", "category")
_DATE_KEYS = ("日付", "tx_date", "date")
_FLOW_KEYS = ("区分", "flow_type")


def _first_value(row: dict, keys) -> str:
    for key in keys:
        value = clean_text(row.get(key))
        if value:
            return value
    return ""


def build_store_category_hints(rows, max_hints: int = MAX_STORE_HINTS) -> dict:
    """ユーザーの既存履歴から {取引先名: 勘定科目} の学習ヒントを作る。

    DB スキーマは変えず、既存の取引履歴（UN の un_transactions を読み込んだ行や
    Pro の画面レコード）から都度導出する。ルール:

    - 取引先名は normalize_store_name で寄せて突き合わせる。
    - 科目リスト（ACCOUNT_CATEGORIES）にある科目だけを使う。入金行は対象外。
    - その取引先で一番多い科目を採る。同数なら一番新しい日付（同日なら後の行）。
    - 採用条件: 一番多い科目が 2 件以上、またはその取引先の履歴が 1 件だけ
      （=直近の分類そのもの）。1 件ずつ割れているような一貫しない履歴は
      ヒントにしない（誤った学習を増幅させないため）。

    注意（既知の限界）: 履歴には「ユーザーが手で直した行」と「自動分類のままの
    行」が混ざっており、区別する印が既存データには無い。自動分類の誤りも
    ヒントになり得るため、ヒントはプロンプト経由の助言に留め、モデルの結果を
    機械的に上書きはしない。
    """
    grouped: dict[str, dict] = {}
    for index, row in enumerate(rows or []):
        if not isinstance(row, dict):
            continue
        flow = _first_value(row, _FLOW_KEYS)
        if flow.startswith("入金"):
            continue
        store = _first_value(row, _STORE_KEYS)
        category = _first_value(row, _CATEGORY_KEYS)
        key = normalize_store_name(store)
        if not key or category not in ACCOUNT_CATEGORIES:
            continue
        date_str = _first_value(row, _DATE_KEYS)
        entry = grouped.setdefault(key, {"display": store, "counts": Counter(), "last": {}})
        entry["counts"][category] += 1
        marker = (date_str, index)
        if category not in entry["last"] or marker >= entry["last"][category]:
            entry["last"][category] = marker
            entry["display"] = store

    scored = []
    for entry in grouped.values():
        counts = entry["counts"]
        total = sum(counts.values())
        winner = max(
            counts,
            key=lambda cat: (counts[cat], entry["last"].get(cat, ("", -1))),
        )
        if counts[winner] >= 2 or total == 1:
            recent = entry["last"].get(winner, ("", -1))
            scored.append((counts[winner], recent, entry["display"], winner))
    # よく使う取引先（件数→新しい順）を先に載せる
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    hints: dict[str, str] = {}
    for _count, _recent, display, category in scored[: max(0, int(max_hints))]:
        hints[display] = category
    return hints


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


def _generate_content_text(
    api_key: str,
    data_bytes: bytes,
    mime_type: str,
    model: str,
    timeout_ms: int,
    prompt: str | None = None,
) -> str:
    """実クライアントで 1 回だけ生成して本文テキストを返す（F の実体）。"""
    from google.genai import types

    client = _shared_client(api_key, timeout_ms)
    response = client.models.generate_content(
        model=model,
        contents=[
            types.Part.from_bytes(data=data_bytes, mime_type=mime_type),
            prompt if prompt is not None else receipt_prompt(),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=receipt_schema(),
            temperature=0.1,
        ),
    )
    text = getattr(response, "text", "") or ""
    if not text.strip():
        # 空応答（安全フィルタ・途中終了など）。パース失敗として切り分けるため、
        # finish_reason だけを添えて例外にする（応答本文はログに出さない）。
        finish_reason = ""
        candidates = getattr(response, "candidates", None) or []
        if candidates:
            finish_reason = str(getattr(candidates[0], "finish_reason", "") or "")
        raise ValueError(f"empty response from Gemini (finish_reason={finish_reason})")
    return text


def analyze_receipt_bytes(
    api_key: str,
    data_bytes: bytes,
    mime_type: str = "image/jpeg",
    model: str = DEFAULT_MODEL,
    client_factory=None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    sleep_fn=None,
    store_hints: dict | None = None,
) -> dict:
    """画像/PDF を Gemini に渡して項目を抜く。

    client_factory(api_key) を差し替えればテストできる（既定は google-genai）。
    失敗は呼び出し側で画面に出すので、ここでは例外をそのまま投げる。

    F: 実クライアントには timeout（ミリ秒）を渡し、失敗したら
    max_retries 回まで再試行する（一時的な遅延・エラーで 1 枚を落とさない）。
    sleep_fn はテスト用の差し替え（既定は time.sleep）。
    store_hints は build_store_category_hints の結果（ユーザーの過去分類）。
    プロンプトにだけ効かせ、結果の上書きはしない。
    """
    if not clean_text(api_key):
        raise RuntimeError("GEMINI_API_KEY が未設定です。")
    if sleep_fn is None:
        sleep_fn = time.sleep
    prompt = receipt_prompt(store_hints)

    attempts = max(1, int(max_retries) + 1)
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            if client_factory is None:
                raw_text = _generate_content_text(
                    api_key, data_bytes, mime_type, model, timeout_ms, prompt=prompt
                )
            else:
                client = client_factory(api_key)
                raw_text = client.analyze(
                    data_bytes, mime_type, model, prompt, receipt_schema()
                )
            parsed = parse_json_text(raw_text)
            logger.info(
                "receipt OCR ok: model=%s mime=%s bytes=%d attempt=%d/%d",
                model,
                mime_type,
                len(data_bytes or b""),
                attempt + 1,
                attempts,
            )
            return parsed
        except Exception as exc:  # 再試行のために握って、最後に投げ直す
            last_error = exc
            category = _log_ocr_failure(
                exc,
                api_key=api_key,
                model=model,
                mime_type=mime_type,
                data_len=len(data_bytes or b""),
                attempt=attempt,
                attempts=attempts,
            )
            # キー無効・権限不足は再試行しても直らないので、すぐ諦める。
            if category == "key_or_permission":
                break
            if attempt + 1 < attempts:
                sleep_fn(RETRY_BACKOFF_SECONDS * (attempt + 1))
    raise last_error  # type: ignore[misc]


LOCATE_PROMPT = (
    "この写真に写っているレシート・領収書の紙を、1枚ずつすべて見つけてください。"
    "各紙の端まで欠けずに入る枠を box_2d = [ymin, xmin, ymax, xmax]"
    "（写真の高さ・幅をそれぞれ 0〜1000 とした整数）で返してください。"
    "紙1枚につき枠は1つです。紙がくっついていても別々にします。"
    "机・キーボード・手などレシートでないものは含めないでください。"
)
LOCATE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "receipts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"box_2d": {"type": "ARRAY", "items": {"type": "INTEGER"}}},
                "required": ["box_2d"],
            },
        }
    },
    "required": ["receipts"],
}
# 枠探しは撮影のたびに走るので、待たせすぎない（失敗しても撮影は進む）。
LOCATE_TIMEOUT_MS = 20_000


def locate_receipts(
    api_key: str,
    jpeg_bytes: bytes,
    model: str = DEFAULT_MODEL,
    client_factory=None,
    timeout_ms: int = LOCATE_TIMEOUT_MS,
) -> list:
    """写真の中のレシート1枚ごとの枠 [ymin, xmin, ymax, xmax]（0〜1000）を返す。"""
    if not clean_text(api_key):
        raise RuntimeError("GEMINI_API_KEY が未設定です。")
    if client_factory is None:
        from google.genai import types

        response = _shared_client(api_key, timeout_ms).models.generate_content(
            model=model,
            contents=[
                types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                LOCATE_PROMPT,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=LOCATE_SCHEMA,
                temperature=0.0,
            ),
        )
        raw_text = getattr(response, "text", "") or ""
    else:
        raw_text = client_factory(api_key).analyze(
            jpeg_bytes, "image/jpeg", model, LOCATE_PROMPT, LOCATE_SCHEMA
        )
    receipts = parse_json_text(raw_text).get("receipts") or []
    return [item.get("box_2d") for item in receipts if isinstance(item, dict)]


def analyze_receipts_parallel(
    api_key: str,
    items: list[dict],
    model: str = DEFAULT_MODEL,
    max_workers: int = DEFAULT_MAX_WORKERS,
    client_factory=None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    on_progress=None,
    sleep_fn=None,
    store_hints: dict | None = None,
) -> list[dict]:
    """複数レシートの「解析だけ」を並列化する（A）。

    items は {"data_bytes": bytes, "mime_type": str} のリスト。
    戻り値は入力と同じ順序のリストで、各要素は
    {"ok": True, "parsed": dict} か {"ok": False, "error": Exception}。
    1 件の失敗はその要素だけに閉じる（他のレシートは巻き込まない）。

    スレッドの中では Gemini 解析だけを行い、session_state や DB には
    一切触らない。保存は呼び出し側がメインスレッドで順次行う前提。
    on_progress(done, total, index, result) は完了順に「呼び出し側の
    スレッド」で呼ばれる（st.progress 等の更新用、D）。
    """
    results: list[dict | None] = [None] * len(items)
    if not items:
        return []

    def _run(pair):
        index, item = pair
        try:
            parsed = analyze_receipt_bytes(
                api_key,
                (item or {}).get("data_bytes") or b"",
                mime_type=(item or {}).get("mime_type") or "image/jpeg",
                model=model,
                client_factory=client_factory,
                timeout_ms=timeout_ms,
                max_retries=max_retries,
                sleep_fn=sleep_fn,
                store_hints=store_hints,
            )
            return index, {"ok": True, "parsed": parsed}
        except Exception as exc:
            return index, {"ok": False, "error": exc}

    done = 0
    total = len(items)
    workers = max(1, min(int(max_workers), total))
    if workers == 1:
        for pair in enumerate(items):
            index, result = _run(pair)
            results[index] = result
            done += 1
            if on_progress is not None:
                on_progress(done, total, index, result)
        return results  # type: ignore[return-value]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run, pair) for pair in enumerate(items)]
        for future in as_completed(futures):
            index, result = future.result()
            results[index] = result
            done += 1
            if on_progress is not None:
                on_progress(done, total, index, result)
    return results  # type: ignore[return-value]


def _parse_party_count(value) -> int:
    """party_count を 0 以上の整数に寄せる。読めない・負の値は 0（不明）。"""
    try:
        count = int(value)
    except (TypeError, ValueError):
        return 0
    return count if count > 0 else 0


def inclusive_tax_amount(amount, tax_rate) -> int:
    """税込金額に含まれる消費税額（1円未満切り捨て）。

    レシートに消費税額が書かれていないときだけ使う。四捨五入だと
    ¥1,560（10%）が ¥142 になり、レシートどおりの ¥141 とずれる
    （2026-12-14 再検収）。小売の表示は切り捨てが一般的なのでそろえる。
    """
    total = parse_yen(amount)
    try:
        rate = int(tax_rate or 0)
    except (TypeError, ValueError):
        rate = 0
    if total == 0 or rate <= 0:
        return 0
    # 返品（マイナス）は、購入と同じ額に - を付ける。
    tax = abs(total) * rate // (100 + rate)
    return tax if total > 0 else -tax


def is_refund(parsed: dict) -> bool:
    """返品・返金の伝票か（モデルの印、または合計がマイナス）。"""
    parsed = parsed or {}
    flag = parsed.get("is_refund")
    return (
        flag is True
        or str(flag).strip().lower() == "true"
        or parse_yen(parsed.get("amount")) < 0
    )


def _unsigned_refund(parsed: dict) -> dict:
    """返品の読み取り結果を、符号を外した形にそろえる（符号は最後に付ける）。

    「合計 -4,299」と「返金額 ¥4,299」が両方ある伝票では、金額や内訳の
    符号がまちまちに返ることがある。
    """
    out = {
        **parsed,
        "is_refund": True,
        "amount": abs(parse_yen(parsed.get("amount"))),
        "tax_amount": abs(parse_yen(parsed.get("tax_amount"))),
    }
    lines = parsed.get("tax_breakdown")
    if isinstance(lines, list):
        out["tax_breakdown"] = [
            {
                **line,
                "amount": abs(parse_yen(line.get("amount"))),
                "tax_amount": abs(parse_yen(line.get("tax_amount"))),
            }
            if isinstance(line, dict)
            else line
            for line in lines
        ]
    return out


def normalize_receipt(parsed: dict) -> dict:
    """モデルの出力を、画面・DB で使う値に整える（欠損・文字列金額に強い）。

    科目の確信度（category_confidence）もここで確定させる:
    - 応答に無い・読めない場合は high（下位互換の既定値）。
    - needs_review（要確認）は、モデルが low を返した場合と、科目が
      リスト外だった場合（空→雑費フォールバック／未知の科目名を保持）に
      True になる。黙って確定せず、画面で確認を促すための印。
    - ただし飲食の1人あたり1万円ルールで科目が確定した場合は、モデルが
      low を返していても needs_review は False になる（下の後処理参照）。
    """
    parsed = parsed or {}
    refund = is_refund(parsed)
    if refund:
        parsed = _unsigned_refund(parsed)
    raw_category = clean_text(parsed.get("category"))
    category_valid = raw_category in ACCOUNT_CATEGORIES
    category = raw_category
    if not category_valid:
        category = category or "雑費"
    confidence = clean_text(parsed.get("category_confidence")).lower()
    confidence = "low" if confidence == "low" else "high"
    needs_review = confidence == "low" or not category_valid
    amount = parse_yen(parsed.get("amount"))
    party_count = _parse_party_count(parsed.get("party_count"))
    # 飲食の1人あたり1万円ルール（2024年改正）。会議費・接待交際費の2択の
    # ときだけ、コードで確定させる（プロンプト任せにしない）。
    # - 人数が読めた場合: 税込合計÷人数で振り分け、ルールで科目が確定する
    #   ため、モデルが low を返していても要確認は付けない。
    # - 人数が読めない場合: 合計が1万円以下なら、人数にかかわらず1人あたりも
    #   必ず1万円以下になるため 会議費 で確定し、要確認は付けない。合計が
    #   1万円を超える場合は1人あたりが人数次第で変わるため、モデルの選択を
    #   残したうえで要確認にする（人数を推測しない）。
    # category_fixed は split_receipt が付ける印。分けた行の金額で判定し直さない。
    if category in ("会議費", "接待交際費") and amount > 0 and not parsed.get("category_fixed"):
        if party_count >= 1:
            category = (
                "会議費"
                if amount / party_count <= PER_PERSON_MEETING_LIMIT
                else "接待交際費"
            )
            confidence = "high"
            needs_review = False
        elif amount <= PER_PERSON_MEETING_LIMIT:
            category = "会議費"
            confidence = "high"
            needs_review = False
        else:
            confidence = "low"
            needs_review = True
    # 読めない税率は 10% にせず TAX_RATE_UNKNOWN（画面では「要確認」）。
    tax_rate = coerce_tax_rate(parsed.get("tax_rate"))
    # レシートの消費税額を優先し、無いときだけ切り捨てで逆算する
    tax_amount = parse_yen(parsed.get("tax_amount")) or inclusive_tax_amount(amount, tax_rate)
    if refund:
        amount, tax_amount = -amount, -tax_amount
    return {
        "date": normalize_date(parsed.get("date"), default=""),
        "store": clean_text(parsed.get("store")),
        "category": category,
        "category_confidence": confidence,
        "needs_review": needs_review,
        "amount": amount,
        "party_count": party_count,
        "tax_rate": tax_rate,
        "tax_amount": tax_amount,
        "invoice_no": clean_text(parsed.get("invoice_no")),
        "payment_method": clean_text(parsed.get("payment_method")),
        "summary": clean_text(parsed.get("summary")),
    }


# --- 税率が混ざるレシート（2026-12-28 ONLEE：%ごとに読んで分けて入力する） ---
# 分けた行は摘要の末尾の印で見分ける。列を増やさないので SQL は要らず、
# 月の無料件数と UN の付与は「1枚のレシート＝1件」のまま数えられる。
_SPLIT_MARK_RE = re.compile(r"［税率分割 (\d+)/(\d+)］")
MIXED_RATE_MARK = "［税率混在・要確認］"
MEETING_CATEGORIES = ("会議費", "接待交際費")


def is_split_followup(memo) -> bool:
    """分けた2行目以降か（件数に数えない行）。"""
    match = _SPLIT_MARK_RE.search(clean_text(memo))
    return bool(match) and int(match.group(1)) > 1


def _breakdown_by_rate(parsed: dict) -> dict:
    """内訳を税率ごとにまとめる。金額も税額もない要素は捨てる。"""
    groups: dict = {}
    lines = (parsed or {}).get("tax_breakdown")
    for line in lines if isinstance(lines, list) else []:
        if not isinstance(line, dict):
            continue
        rate = coerce_tax_rate(line.get("tax_rate"))
        group = groups.setdefault(
            rate, {"amount": 0, "tax_amount": 0, "category": "", "summary": []}
        )
        group["amount"] += parse_yen(line.get("amount"))
        group["tax_amount"] += parse_yen(line.get("tax_amount"))
        group["category"] = group["category"] or clean_text(line.get("category"))
        summary = clean_text(line.get("summary"))
        if summary:
            group["summary"].append(summary)
    return groups


def _reconcile_breakdown(groups: dict, total: int) -> dict:
    """内訳の合計が合わないときに、税込にそろえ直す。直せなければそのまま返す。

    - 外税のレシートは対象額が税抜で返ることがある（8% 3,976 + 税318 = 4,294）。
    - 数円のレジ袋は、金額が 0 で返ることがある（残りを当てる。内税が合うときだけ）。
    どちらも、レシートの合計とぴったり一致し、答えが1通りのときだけ使う。
    """
    if total <= 0 or TAX_RATE_UNKNOWN in groups or len(groups) < 2:
        return groups
    if sum(g["amount"] for g in groups.values()) == total:
        return groups

    def included(rate, amount):
        tax = groups[rate]["tax_amount"]
        return abs(inclusive_tax_amount(amount, rate) - tax) <= 1

    rates = list(groups)
    empty = [rate for rate in rates if not groups[rate]["amount"]]
    if len(empty) > 1:
        return groups
    options = []
    for rate in rates:
        amount, tax = groups[rate]["amount"], groups[rate]["tax_amount"]
        if rate not in empty:
            options.append({amount, amount + tax} if tax > 0 else {amount})
        else:
            options.append({None})
    fits = []
    for choice in itertools.product(*options):
        rest = total - sum(value or 0 for value in choice)
        if None in choice:
            rate = rates[choice.index(None)]
            if rest <= 0 or inclusive_tax_amount(rest, rate) != groups[rate]["tax_amount"]:
                continue
            choice = tuple(rest if value is None else value for value in choice)
        elif rest:
            continue
        fits.append(choice)
    if len(fits) > 1:
        fits = [c for c in fits if all(included(rate, value) for rate, value in zip(rates, c))]
    if len(fits) != 1:
        return groups
    return {rate: {**groups[rate], "amount": value} for rate, value in zip(rates, fits[0])}


def split_receipt(parsed: dict) -> list[dict]:
    """1枚の読み取り結果を、税率ごとの読み取り結果に分ける。

    - 税率が1種類ならそのまま1件。
    - 2種類以上で、税率ごとの税込額の合計がレシートの合計と一致すれば分ける。
    - 一致しない・税率が読めない行があるときは分けず、税率を「要確認」にする
      （どれかの税率に黙って寄せない）。
    """
    parsed = parsed or {}
    if is_refund(parsed):
        # 返品も購入と同じ分け方にし、各行の符号は normalize_receipt で付ける。
        parsed = _unsigned_refund(parsed)
    groups = _breakdown_by_rate(parsed)
    total = parse_yen(parsed.get("amount"))
    groups = _reconcile_breakdown(groups, total)
    if total > 0 and sum(g["amount"] for g in groups.values()) == total:
        # 「8%対象 0円」のような行は混在に数えない。
        groups = {rate: g for rate, g in groups.items() if g["amount"]}
    if len(groups) < 2:
        return [parsed]
    whole = normalize_receipt(parsed)
    splittable = (
        total > 0
        and TAX_RATE_UNKNOWN not in groups
        and all(g["amount"] > 0 for g in groups.values())
        and sum(g["amount"] for g in groups.values()) == total
    )
    if not splittable:
        summary = f"{whole['summary']}{MIXED_RATE_MARK}"
        return [{**parsed, "tax_rate": TAX_RATE_UNKNOWN, "summary": summary}]
    order = [rate for rate in (10, 8, 1, 0) if rate in groups]
    parts = []
    for number, rate in enumerate(order, start=1):
        group = groups[rate]
        summary = "・".join(group["summary"]) or whole["summary"]
        part = {
            **parsed,
            "amount": group["amount"],
            "tax_rate": rate,
            "tax_amount": group["tax_amount"],
            "summary": f"{summary}［税率分割 {number}/{len(order)}］",
            "tax_breakdown": [],
        }
        category = group["category"]
        if category not in ACCOUNT_CATEGORIES or (
            category in MEETING_CATEGORIES and whole["category"] in MEETING_CATEGORIES
        ):
            # 飲食の1人あたり判定はレシート全体の金額で決めた結果を使う。
            part.update(
                category=whole["category"],
                category_confidence="low" if whole["needs_review"] else "high",
                category_fixed=True,
            )
        else:
            part["category"] = category
        parts.append(part)
    return parts


def split_note(records: list) -> str:
    """分けて登録したことのお知らせ文（分けていなければ空文字）。"""
    if len(records or []) < 2:
        return ""
    detail = " ・ ".join(
        f"{tax_rate_label(r.get('税率(%)'))} ¥{parse_yen(r.get('税込金額')):,}"
        for r in records
    )
    return f"税率ごとに{len(records)}行に分けました（{detail}）"


def receipt_to_record(parsed: dict, image_filename: str = "") -> dict:
    """UN / Pro の画面レコード（日本語カラム）にする。

    「要確認」は科目の自動判定が怪しい行の印（normalize_receipt の
    needs_review）。レコードに残すので、あとから絞り込み・確認ができる。
    """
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
        "要確認": bool(item["needs_review"]),
    }


def receipt_to_transaction(
    parsed: dict,
    email: str,
    row_hash: str = "",
    memo_suffix: str = "",
) -> dict:
    """un_transactions の1行にする（Pro / UN 一体型の共通保存形）。

    source は 'kakutei_pro' にして、UN の明細でも「レシー撮る由来」と分かるようにする。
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
        # UN で撮った分も税率を保存する（レシー撮るで開いても変わらないように）。
        "tax_rate": item["tax_rate"],
        "tax_amount": item["tax_amount"],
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


# ==========================================
# 会計ソフト向け仕訳CSV（freee / マネーフォワード / 弥生会計）
# ==========================================
# 画面レコード（経費のレシート）を「借方=経費科目／貸方=支払手段の科目」の
# 1行仕訳に直し、各ソフトの仕訳インポート形式でダウンロードできるようにする。
# Excel（人が見る表）では閉じなかった「会計ソフトへそのまま取り込む」最後の
# 一歩を埋めるための変換で、形式は各社の公式ヘルプ・公式テンプレートで
# 確認したものだけを実装している（出典は各ビルダーの docstring 参照）。
#
# 共通の前提（各ソフトの初期設定に合わせた既定値。取り込み時に直せる）:
# - 相手勘定科目は支払方法から決める（COUNTER_ACCOUNT_BY_PAYMENT）。
# - 税区分は税込経理を前提に、借方だけ付ける。貸方は「対象外」。
# - 税率8%は軽減税率として扱う（現在のレシートの8%はほぼ飲食料品のため。
#   旧税率8%の取引は取り込み側で税区分を直す前提）。
# - 税率が要確認の行と、そのソフトの税区分名が確かめられていない税率の行が
#   ある間は仕訳CSVを作らない。別の税区分で黙って出さないため（journal_block_reason）。

# 支払方法 → 相手勘定科目（貸方）。電子マネー・QR は現金同等物として
# 現金に寄せ、振込は普通預金、不明・その他は現金に落とす。
COUNTER_ACCOUNT_BY_PAYMENT = {
    "現金": "現金",
    "クレジットカード": "未払金",
    "電子マネー・QR": "現金",
    "振込": "普通預金",
    "不明": "現金",
}


def counter_account_for_payment(payment_method) -> str:
    """支払方法から相手勘定科目（貸方）を返す。未知の値は現金。"""
    return COUNTER_ACCOUNT_BY_PAYMENT.get(clean_text(payment_method), "現金")


# ソフトごとの、仕訳CSVに出せる税率。
# 1% は freee だけ税区分名が公表されている（freee会計API の変更のお知らせ
# 2026-12-25「課対仕入1%（軽）」）。マネーフォワードと弥生は公式の名称を
# 確認できたら、税区分の関数に足してからここに 1 を加える。
JOURNAL_TAX_RATES = {
    "freee": (10, 8, 1, 0),
    "mf": (10, 8, 0),
    "yayoi": (10, 8, 0),
}
# 飲食料品の1%が使える取引日（2027-04-01 から 2029-03-31 まで）。
ONE_PERCENT_PERIOD = ("2027-04-01", "2029-03-31")


class JournalTaxRateError(ValueError):
    """仕訳CSVに出せない税率の行があるとき。"""


def journal_block_reason(records, format_key: str = "freee") -> str:
    """仕訳CSVを作れない理由（作れるときは空文字）。"""
    key = format_key if format_key in JOURNAL_TAX_RATES else "freee"
    unknown = unsupported = out_of_period = 0
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        rate = coerce_tax_rate(rec.get("税率(%)"))
        if rate == TAX_RATE_UNKNOWN:
            unknown += 1
            continue
        if rate == 1:
            day = normalize_date(rec.get("日付"), default="")
            if day and not ONE_PERCENT_PERIOD[0] <= day <= ONE_PERCENT_PERIOD[1]:
                out_of_period += 1
                continue
        if rate not in JOURNAL_TAX_RATES[key]:
            unsupported += 1
    reasons = []
    if unknown:
        reasons.append(f"税率が要確認の明細が{unknown}件あります。税率を選ぶと出力できます。")
    if out_of_period:
        reasons.append(
            f"日付が1%の期間（2027年4月1日〜2029年3月31日）の外なのに税率1%の明細が"
            f"{out_of_period}件あります。日付か税率を直すと出力できます。"
        )
    if unsupported:
        label = JOURNAL_CSV_FORMATS[key][0]
        reasons.append(
            f"税率1%の明細が{unsupported}件あります。{label}の1%の税区分名を"
            "確認中のため、このCSVはまだ出力できません（明細CSVは出力できます）。"
        )
    return "".join(reasons)


# アプリの科目名と、会計ソフトの標準の科目名が違うもの（仕訳CSVだけ読み替える）。
# freee の個人事業主は「保険料」が標準。マネーフォワードと弥生の個人は
# 「損害保険料」が標準で、「保険料」という科目は無い（各社の公式ページ、2026-12 確認）。
JOURNAL_ACCOUNT_NAMES = {
    "mf": {"保険料": "損害保険料"},
    "yayoi": {"保険料": "損害保険料"},
}


def _journal_entries(records, format_key: str) -> list[dict]:
    reason = journal_block_reason(records, format_key)
    if reason:
        raise JournalTaxRateError(reason)
    names = JOURNAL_ACCOUNT_NAMES.get(format_key, {})
    entries = [
        _journal_entry_from_record(rec)
        for rec in records or []
        if isinstance(rec, dict)
    ]
    for entry in entries:
        entry["debit_account"] = names.get(entry["debit_account"], entry["debit_account"])
    return entries


def _journal_entry_from_record(record: dict) -> dict:
    """画面レコード1件を仕訳CSV共通の中間形にする。"""
    date = normalize_date(record.get("日付"), default="")
    if date:
        date = date.replace("-", "/")
    else:
        date = clean_text(record.get("日付"))
    return {
        "date": date,
        "debit_account": clean_text(record.get("勘定科目")) or "雑費",
        "credit_account": counter_account_for_payment(record.get("支払方法")),
        "amount": parse_yen(record.get("税込金額")),
        "tax_amount": parse_yen(record.get("消費税額")),
        "tax_rate": coerce_tax_rate(record.get("税率(%)")),
        "store": clean_text(record.get("取引先・店名")),
        "summary": clean_text(record.get("摘要・品目")),
        "invoice_no": clean_text(record.get("インボイス番号")),
    }


def _csv_bytes(rows: list[list]) -> bytes:
    """行リストを CSV（CRLF・cp932）にする。会計ソフト側の想定は Windows
    環境が中心なので、3形式とも Shift_JIS 系で出す。"""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    for row in rows:
        writer.writerow(row)
    return text.getvalue().encode("cp932", errors="replace")


def _truncate_east_asian_width(text: str, max_width: int) -> str:
    """半角幅（全角=2）で max_width までに切り詰める（弥生の桁数制限用）。"""
    result = []
    width = 0
    for ch in text:
        ch_width = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if width + ch_width > max_width:
            break
        result.append(ch)
        width += ch_width
    return "".join(result)


def _invoice_memo(invoice_no: str) -> str:
    """インボイス登録番号を落とさないためのメモ文（番号がある場合のみ）。"""
    return f"インボイス番号: {invoice_no}" if invoice_no else ""


# --- freee 会計（仕訳帳形式） ---

FREEE_JOURNAL_HEADER = [
    "日付", "伝票番号", "決算整理仕訳",
    "借方勘定科目", "借方科目コード", "借方補助科目", "借方取引先",
    "借方取引先コード", "借方部門", "借方品目", "借方メモタグ",
    "借方セグメント1", "借方セグメント2", "借方セグメント3",
    "借方金額", "借方税区分", "借方税額",
    "貸方勘定科目", "貸方科目コード", "貸方補助科目", "貸方取引先",
    "貸方取引先コード", "貸方部門", "貸方品目", "貸方メモタグ",
    "貸方セグメント1", "貸方セグメント2", "貸方セグメント3",
    "貸方金額", "貸方税区分", "貸方税額",
    "摘要",
]


def _freee_tax_category(tax_rate: int, *, debit: bool) -> str:
    """freee の税区分名（税区分名＋税率サフィックスの公式表記）。"""
    if not debit:
        return "対象外"
    if tax_rate == 10:
        return "課対仕入10%"
    if tax_rate == 8:
        return "課対仕入8%（軽）"
    if tax_rate == 1:
        return "課対仕入1%（軽）"
    return "対象外"


def build_freee_journal_csv(records: list[dict]) -> bytes:
    """freee 会計の仕訳帳形式 CSV（[表題行]／[明細行]マーカー付き）。

    出典: freee ヘルプセンター「他社会計ソフトから仕訳データを移行する」
    と同ページの公式テンプレート（仕訳インポート Shift-JIS）のヘッダ行。
    金額は税込で入れ、取り込み時に「全ての金額が内税（税込）」を選ぶ前提。
    """
    rows = [["[表題行]"] + FREEE_JOURNAL_HEADER]
    entries = _journal_entries(records, "freee")
    for index, entry in enumerate(entries, start=1):
        summary = entry["summary"]
        memo = _invoice_memo(entry["invoice_no"])
        if memo:
            summary = f"{summary}（{memo}）" if summary else memo
        rows.append([
            "[明細行]",
            entry["date"],
            str(index),  # 伝票番号: 1件ずつ別番号にして単一仕訳として取り込む
            "",  # 決算整理仕訳
            entry["debit_account"],
            "",  # 借方科目コード
            "",  # 借方補助科目
            entry["store"],  # 借方取引先
            "",  # 借方取引先コード
            "",  # 借方部門
            "",  # 借方品目
            "",  # 借方メモタグ
            "", "", "",  # 借方セグメント1〜3
            str(entry["amount"]),
            _freee_tax_category(entry["tax_rate"], debit=True),
            str(entry["tax_amount"]),
            entry["credit_account"],
            "",  # 貸方科目コード
            "",  # 貸方補助科目
            "",  # 貸方取引先
            "",  # 貸方取引先コード
            "",  # 貸方部門
            "",  # 貸方品目
            "",  # 貸方メモタグ
            "", "", "",  # 貸方セグメント1〜3
            str(entry["amount"]),
            _freee_tax_category(entry["tax_rate"], debit=False),
            "0",  # 貸方税額（対象外なので 0。公式サンプルと同じ）
            summary[:1024],
        ])
    return _csv_bytes(rows)


# --- マネーフォワード クラウド会計・確定申告（仕訳帳形式） ---

MF_JOURNAL_HEADER = [
    "取引No", "取引日",
    "借方勘定科目", "借方補助科目", "借方部門", "借方取引先",
    "借方税区分", "借方インボイス", "借方金額(円)", "借方税額",
    "貸方勘定科目", "貸方補助科目", "貸方部門", "貸方取引先",
    "貸方税区分", "貸方インボイス", "貸方金額(円)", "貸方税額",
    "摘要", "仕訳メモ", "タグ", "MF仕訳タイプ", "決算整理仕訳",
    "作成日時", "作成者", "最終更新日時", "最終更新者",
]


def _mf_tax_category(tax_rate: int, *, debit: bool) -> str:
    """マネーフォワードの税区分名称（公式の税区分一覧の正式名称）。"""
    if not debit:
        return "対象外"
    if tax_rate == 10:
        return "課税仕入 10%"
    if tax_rate == 8:
        return "課税仕入 (軽)8%"
    return "対象外仕入"


def build_mf_journal_csv(records: list[dict]) -> bytes:
    """マネーフォワード クラウド会計・確定申告の仕訳帳形式 CSV。

    出典: マネーフォワード クラウド確定申告サポート「「仕訳帳」を
    インポートする」の項目リスト（A〜AA列。クラウド会計と共通の形式）。
    税額の列は同ガイドの指示どおり 0 にする（税額は税区分から
    マネーフォワード側で計算されるため、金額は税込で入れる）。
    """
    rows = [MF_JOURNAL_HEADER]
    entries = _journal_entries(records, "mf")
    for index, entry in enumerate(entries, start=1):
        rows.append([
            str(index),  # 取引No: 1件ずつ別番号にして単一仕訳として取り込む
            entry["date"],
            entry["debit_account"],
            "",  # 借方補助科目
            "",  # 借方部門
            entry["store"],  # 借方取引先
            _mf_tax_category(entry["tax_rate"], debit=True),
            "",  # 借方インボイス（空欄は「適格」判定）
            str(entry["amount"]),
            "0",  # 借方税額（ガイド指示: 0 か空欄）
            entry["credit_account"],
            "",  # 貸方補助科目
            "",  # 貸方部門
            "",  # 貸方取引先
            _mf_tax_category(entry["tax_rate"], debit=False),
            "",  # 貸方インボイス
            str(entry["amount"]),
            "0",  # 貸方税額
            entry["summary"][:200],
            _invoice_memo(entry["invoice_no"])[:200],
            "",  # タグ
            "",  # MF仕訳タイプ（未入力は「インポート」種別になる）
            "",  # 決算整理仕訳
            "", "", "", "",  # 作成日時・作成者・最終更新日時・最終更新者（未使用）
        ])
    return _csv_bytes(rows)


# --- 弥生会計（仕訳日記帳インポート形式） ---

YAYOI_JOURNAL_COLUMNS = 25


def _yayoi_tax_category(tax_rate: int, *, debit: bool) -> str:
    """弥生の税区分の記述形式（税込経理・「込」表記）。"""
    if not debit:
        return "対象外"
    if tax_rate == 10:
        return "課対仕入込10%"
    if tax_rate == 8:
        return "課対仕入込軽減8%"
    return "対象外"


def build_yayoi_journal_csv(records: list[dict]) -> bytes:
    """弥生会計の仕訳日記帳インポート形式 CSV（ヘッダなし・25項目）。

    出典: 弥生サポート「仕訳データの項目と記述形式（弥生会計 05以降）」
    と「課税方式別税区分・税計算区分一覧」。金額は税込の整数、税区分は
    税込経理の記述形式（課対仕入込○%）を使う前提。
    摘要は半角64桁・仕訳メモは半角180桁で切り捨てられるため先に丸める。
    """
    rows = []
    entries = _journal_entries(records, "yayoi")
    for entry in entries:
        summary = " ".join(
            part for part in (entry["store"], entry["summary"]) if part
        )
        rows.append([
            "2000",  # 識別フラグ（伝票以外の仕訳データ）
            "",  # 伝票No.
            "",  # 決算（通常仕訳）
            entry["date"],
            entry["debit_account"],
            "",  # 借方補助科目
            "",  # 借方部門
            _yayoi_tax_category(entry["tax_rate"], debit=True),
            str(entry["amount"]),
            str(entry["tax_amount"]),
            entry["credit_account"],
            "",  # 貸方補助科目
            "",  # 貸方部門
            _yayoi_tax_category(entry["tax_rate"], debit=False),
            str(entry["amount"]),
            "0",  # 貸方税金額（対象外なので 0）
            _truncate_east_asian_width(summary, 64),
            "",  # 番号
            "",  # 期日
            "0",  # タイプ（0: 仕訳データ）
            "",  # 生成元
            _truncate_east_asian_width(
                _invoice_memo(entry["invoice_no"]), 180
            ),
            "",  # 付箋1
            "",  # 付箋2
            "no",  # 調整（チェックなし）
        ])
    return _csv_bytes(rows)


# UI から形式キーで引くための対応表（表示名・ファイル名の接尾辞・ビルダー）
JOURNAL_CSV_FORMATS = {
    "freee": ("freee会計", "freee", build_freee_journal_csv),
    "mf": ("マネーフォワード", "mf", build_mf_journal_csv),
    "yayoi": ("弥生会計", "yayoi", build_yayoi_journal_csv),
}


def build_journal_csv(records: list[dict], format_key: str) -> bytes:
    """形式キー（freee / mf / yayoi）で仕訳CSVを作る。未知のキーは freee。"""
    builder = JOURNAL_CSV_FORMATS.get(format_key, JOURNAL_CSV_FORMATS["freee"])[2]
    return builder(records)
