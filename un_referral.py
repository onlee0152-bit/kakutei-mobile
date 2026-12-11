"""友達紹介（招待）と「1日10件まで無料」の計算をまとめた純粋モジュール。

Pro（レシー撮る）と UN（金持ちのキャッシュフロー）の両方から使う。

- 1日の無料枠: 日本時間（JST）の「今日」に登録した件数で数える。日付が変われば 0 に戻る。
- 月の無料枠（Pro の無料お試し）: 日本時間（JST）の「今月」に登録した件数で数える（月300件）。
  月が変われば 0 に戻る。月末にまとめて撮っても枠に当たらないようにするための形。
- 友達紹介: 招待リンク（?ref=CODE）から登録した人と、招待した人の両方に
  UN を1ヶ月（30日）無料で開放する。1人ごとに30日ずつ延びて、最大90日まで。
- 保存先は Supabase の RPC（deploy/referral.sql）。SQL をまだ実行していない環境でも
  画面が止まらないよう、`fetch_status` は None を返して「準備中」に落とす。

このモジュールは stdlib だけで動く（stripe と同じく、通信は呼び出し側が
base_url / api_key / token を渡す）。Streamlit には依存しない。
"""
from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

# 無料お試しは「1日（JST）」10件まで。日付が変わると 0 に戻る。
FREE_DAILY_LIMIT = 10
# 友達紹介1人につき30日、合計は最大90日（3ヶ月）まで。
TRIAL_DAYS = 30
TRIAL_MAX_DAYS = 90
# 招待コードは紛らわしい文字（0/O/1/I）を避けた 8 文字（A-Z 2-9）。
CODE_RE = re.compile(r"^[A-Z0-9]{4,16}$")

CLAIM_MESSAGES = {
    "ok": "友達紹介の特典を受け取りました。お互いに1ヶ月無料になりました。",
    "invalid_code": "招待コードが見つかりませんでした。送られてきたリンクをもう一度ご確認ください。",
    "self_referral": "自分の招待リンクは使えません。友達に送って使ってもらいましょう。",
    "already_claimed": "このアカウントは、すでに友達紹介の特典を受け取っています。",
    "mutual": "お互いの招待リンクを使うことはできません（1組につき1回まで）。",
}

CARD_TITLE = "友達紹介で 互いに1ヶ月無料"
CARD_BODY = (
    "招待リンクから友達が登録すると、友達もあなたも UN を1ヶ月（30日）無料で使えます。"
    "招待1人ごとに1ヶ月ずつ延びて、最大3ヶ月（90日）まで。"
)


# ==========================================
# 日時（日本時間）
# ==========================================
def to_utc(value=None) -> datetime | None:
    """datetime / ISO 文字列を UTC の aware datetime にする（解釈できなければ None）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value).strip()
        if not text:
            return None
        text = text.replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    if moment.tzinfo is None:
        # Supabase の timestamptz は UTC。naive は UTC とみなす。
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def jst_now(now=None) -> datetime:
    """日本時間の現在（テストでは now を渡して固定できる）。"""
    moment = to_utc(now)
    if moment is None:
        return datetime.now(timezone.utc).astimezone(JST)
    return moment.astimezone(JST)


def day_key(now=None) -> str:
    """日本時間の「今日」を YYYY-MM-DD で返す（無料枠の区切り）。"""
    return jst_now(now).strftime("%Y-%m-%d")


def jst_date(value) -> date | None:
    moment = to_utc(value)
    return moment.astimezone(JST).date() if moment else None


# ==========================================
# 1日の無料枠
# ==========================================
def normalize_usage(raw, now=None) -> dict:
    """{'date': 'YYYY-MM-DD', 'count': n} に整える。日付が変わっていれば 0 に戻す。"""
    today = day_key(now)
    if not isinstance(raw, dict):
        return {"date": today, "count": 0}
    try:
        count = max(0, int(raw.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    if str(raw.get("date") or "") != today:
        return {"date": today, "count": 0}
    return {"date": today, "count": count}


def bump_usage(raw, add: int = 1, now=None) -> dict:
    """登録1件ごとに今日の件数を増やす（日付が変わっていれば 1 から数え直す）。"""
    usage = normalize_usage(raw, now)
    usage["count"] += max(0, int(add))
    return usage


def daily_remaining(used, limit: int = FREE_DAILY_LIMIT) -> int:
    try:
        used_int = max(0, int(used))
    except (TypeError, ValueError):
        used_int = 0
    return max(0, int(limit) - used_int)


def count_registered_today(created_values, now=None) -> int:
    """クラウドの created_at 一覧から、日本時間の今日に登録された件数を数える。

    列が無い（空文字）・解釈できない値は数えない。ログイン無料会員が、別の端末や
    再読み込みのあとでも同じ1日の枠を引き継げるようにするための補助。
    """
    today = jst_now(now).date()
    count = 0
    for value in created_values or []:
        moment = to_utc(value)
        if moment and moment.astimezone(JST).date() == today:
            count += 1
    return count


def daily_status_text(used, limit: int = FREE_DAILY_LIMIT, suffix: str = "") -> str:
    return f"無料お試し 本日残り {daily_remaining(used, limit)}/{int(limit)} 件{suffix}"


def free_badge_text(limit: int = FREE_DAILY_LIMIT) -> str:
    return f"無料お試し ・ 1日{int(limit)}件まで"


def limit_reached_text(limit: int = FREE_DAILY_LIMIT) -> str:
    return (
        f"本日の無料お試し（1日{int(limit)}件）に達しました。日本時間の0時にリセットされ、"
        "また無料で使えます。今日の分を続けるには、UN メンバーシップをご登録ください。"
    )


def is_daily_limit_reached(used, limit: int = FREE_DAILY_LIMIT) -> bool:
    return daily_remaining(used, limit) <= 0


# ==========================================
# 月の無料枠（Pro の無料お試し）
# ==========================================
# Pro（レシー撮る）の無料お試しは「月（JST）300件」まで（2026-12-10 決定）。
# 日割り（1日10件）だと月末に領収書の山をまとめて撮る人が初日に壁に当たるため、
# 同じ月間総量（10件×30日）を「月300件・毎月1日（日本時間）にリセット」に変えた。
FREE_MONTHLY_LIMIT = 300
# レシー撮るStandardの上限（2026-12-11 決定）。無料体験は無く、
# Standard転換でFREE月300件 → 月1,000件になる。
PAID_MONTHLY_LIMIT = 1000


def month_key(now=None) -> str:
    """日本時間の「今月」を YYYY-MM で返す（月の無料枠の区切り）。"""
    return jst_now(now).strftime("%Y-%m")


def normalize_monthly_usage(raw, now=None) -> dict:
    """{'month': 'YYYY-MM', 'count': n} に整える。月が変わっていれば 0 に戻す。"""
    month = month_key(now)
    if not isinstance(raw, dict):
        return {"month": month, "count": 0}
    try:
        count = max(0, int(raw.get("count") or 0))
    except (TypeError, ValueError):
        count = 0
    if str(raw.get("month") or "") != month:
        return {"month": month, "count": 0}
    return {"month": month, "count": count}


def bump_monthly_usage(raw, add: int = 1, now=None) -> dict:
    """登録1件ごとに今月の件数を増やす（月が変わっていれば 1 から数え直す）。"""
    usage = normalize_monthly_usage(raw, now)
    usage["count"] += max(0, int(add))
    return usage


def monthly_remaining(used, limit: int = FREE_MONTHLY_LIMIT) -> int:
    try:
        used_int = max(0, int(used))
    except (TypeError, ValueError):
        used_int = 0
    return max(0, int(limit) - used_int)


def count_registered_this_month(created_values, now=None) -> int:
    """クラウドの created_at 一覧から、日本時間の今月に登録された件数を数える。

    月の判定はレコードの日時を日本時間に直した年月で行う（JST の月境界）。
    列が無い（空文字）・解釈できない値は数えない。ログイン無料会員が、別の端末や
    再読み込みのあとでも同じ月の枠を引き継げるようにするための補助。
    """
    current = jst_now(now)
    count = 0
    for value in created_values or []:
        moment = to_utc(value)
        if not moment:
            continue
        jst_moment = moment.astimezone(JST)
        if (jst_moment.year, jst_moment.month) == (current.year, current.month):
            count += 1
    return count


def monthly_status_text(used, limit: int = FREE_MONTHLY_LIMIT, suffix: str = "") -> str:
    return f"FREE 今月残り {monthly_remaining(used, limit)}/{int(limit)} 件{suffix}"


def monthly_free_badge_text(limit: int = FREE_MONTHLY_LIMIT) -> str:
    return f"FREE ・ 月{int(limit)}件まで"


def monthly_limit_reached_text(
    limit: int = FREE_MONTHLY_LIMIT, *, paid: bool = False
) -> str:
    if paid:
        return (
            f"今月のStandard上限（月{int(limit):,}件）に達しました。"
            "毎月1日（日本時間）にリセットされ、また読み取れるようになります。"
        )
    return (
        f"今月のFREE（月{int(limit)}件）に達しました。毎月1日（日本時間）にリセットされ、"
        f"またFREEで使えます。今月さらに登録するには、Standard"
        f"（月{PAID_MONTHLY_LIMIT:,}件まで・月額500円）をご検討ください。"
    )


def is_monthly_limit_reached(used, limit: int = FREE_MONTHLY_LIMIT) -> bool:
    return monthly_remaining(used, limit) <= 0


# ==========================================
# 招待コードとリンク
# ==========================================
def normalize_code(raw) -> str:
    """招待コードを A-Z0-9 に寄せる（小文字・空白・記号は落とす）。"""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw or ""))
    return text.upper()[:16]


def is_valid_code(raw) -> bool:
    """招待コードとして受け付けられる形か（長すぎるものは切り捨てないで弾く）。"""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    text = re.sub(r"[^A-Za-z0-9]", "", str(raw or "")).upper()
    return bool(CODE_RE.fullmatch(text))


def referral_link(base_url: str, code) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base or not is_valid_code(code):
        return ""
    return f"{base}/?ref={urllib.parse.quote(normalize_code(code))}"


def share_text(link: str) -> str:
    text = (
        "レシー撮ると UN（金持ちのキャッシュフロー）。"
        "このリンクから登録すると、お互いに1ヶ月無料になります。"
    )
    return f"{text} {link}".strip()


def share_targets(link: str) -> dict:
    """共有ボタン用の URL（LINE / X / メール）。リンクが無ければ空。"""
    if not link:
        return {}
    text = share_text(link)
    return {
        "line": "https://line.me/R/msg/text/?" + urllib.parse.quote(f"{text}"),
        "x": "https://twitter.com/intent/tweet?" + urllib.parse.urlencode({"text": text}),
        "mail": "mailto:?"
        + urllib.parse.urlencode(
            {"subject": "レシー撮る（友達紹介）", "body": text}
        ),
    }


# ==========================================
# 友達紹介の無料体験（30日 × 最大90日）
# ==========================================
def extend_trial_end(current_end=None, now=None, days: int = TRIAL_DAYS, max_days: int = TRIAL_MAX_DAYS) -> datetime:
    """体験の終了日時を「今日から days 日」延ばす（最大 max_days 日先まで）。

    まだ体験中なら残りの上に積み上げる。終わっていれば今日から数え直す。
    返り値は UTC の aware datetime。
    """
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    base = now_dt
    end = to_utc(current_end)
    if end and end > now_dt:
        base = end
    extended = base + timedelta(days=max(1, int(days)))
    cap = now_dt + timedelta(days=max(1, int(max_days)))
    return min(extended, cap)


def trial_active(trial_end, now=None) -> bool:
    end = to_utc(trial_end)
    if not end:
        return False
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    return end > now_dt


def trial_days_left(trial_end, now=None) -> int:
    """残り日数（24時間未満の端数は1日として数える）。"""
    end = to_utc(trial_end)
    if not end:
        return 0
    now_dt = to_utc(now) or datetime.now(timezone.utc)
    seconds = (end - now_dt).total_seconds()
    if seconds <= 0:
        return 0
    return max(1, int(math.ceil(seconds / 86400.0)))


def trial_label(trial_end, now=None) -> str:
    """会員ラベル用（体験中だけ）。例: 友達紹介トライアル 残り 23日（最大3ヶ月）"""
    if not trial_active(trial_end, now):
        return ""
    return f"友達紹介トライアル 残り {trial_days_left(trial_end, now)}日（最大3ヶ月）"


def trial_summary(trial_end, invite_count=0, now=None) -> str:
    """紹介カードに出す、いまの体験の状態。"""
    try:
        invites = max(0, int(invite_count or 0))
    except (TypeError, ValueError):
        invites = 0
    if trial_active(trial_end, now):
        base = f"無料体験中：残り {trial_days_left(trial_end, now)}日（最大3ヶ月）"
        return f"{base}・招待 {invites}人" if invites else base
    if invites:
        return f"招待 {invites}人（無料体験は終了しました）"
    return "まだ無料体験は始まっていません（友達がリンクから登録すると、お互いに1ヶ月）"


def is_self_referral(inviter_email, invitee_email) -> bool:
    """自分自身の招待コードを使おうとしていないか（大小文字・空白は無視）。"""
    a = str(inviter_email or "").strip().lower()
    b = str(invitee_email or "").strip().lower()
    return bool(a and b and a == b)


def claim_message(reason) -> str:
    return CLAIM_MESSAGES.get(str(reason or "").strip(), CLAIM_MESSAGES["invalid_code"])


# ==========================================
# RPC の戻り値
# ==========================================
def _as_dict(payload) -> dict:
    data = payload
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def parse_status(payload) -> dict:
    """un_referral_status() の戻りを、画面で使う形に整える。"""
    data = _as_dict(payload)
    try:
        invites = max(0, int(data.get("invite_count") or 0))
    except (TypeError, ValueError):
        invites = 0
    end = to_utc(data.get("trial_ends_at"))
    return {
        "code": normalize_code(data.get("code")),
        "trial_ends_at": end.isoformat() if end else "",
        "invite_count": invites,
        "invited_by": str(data.get("invited_by") or "").strip().lower(),
    }


def parse_claim(payload) -> dict:
    """un_referral_claim() の戻りを、画面で使う形に整える。"""
    data = _as_dict(payload)
    reason = str(data.get("reason") or "").strip() or ("ok" if data.get("ok") else "invalid_code")
    end = to_utc(data.get("trial_ends_at"))
    inviter_end = to_utc(data.get("inviter_trial_ends_at"))
    try:
        invites = max(0, int(data.get("invite_count") or 0))
    except (TypeError, ValueError):
        invites = 0
    return {
        "ok": bool(data.get("ok")) and reason == "ok",
        "reason": reason,
        "message": claim_message(reason),
        "trial_ends_at": end.isoformat() if end else "",
        "inviter_trial_ends_at": inviter_end.isoformat() if inviter_end else "",
        "invite_count": invites,
    }


# ==========================================
# Supabase RPC（deploy/referral.sql）
# ==========================================
class ReferralUnavailable(RuntimeError):
    """deploy/referral.sql がまだ適用されていない（または通信できない）。"""


class ReferralError(RuntimeError):
    """RPC が返した業務エラー。"""


_UNAVAILABLE_MARKERS = (
    "pgrst202",
    "does not exist",
    "could not find the function",
    "undefined table",
    "42p01",
    "42883",
    "un_referral",
)


def _rpc(base_url: str, api_key: str, token: str, function: str, payload: dict, timeout: int = 12):
    base = str(base_url or "").rstrip("/")
    if not base or not api_key or not token:
        raise ReferralUnavailable("Supabase の設定がありません。")
    url = f"{base}/rest/v1/rpc/{function}"
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        lowered = body.lower()
        if exc.code == 404 or any(marker in lowered for marker in _UNAVAILABLE_MARKERS):
            raise ReferralUnavailable(body[:300]) from exc
        raise ReferralError(body[:300]) from exc
    except Exception as exc:  # 通信エラー → 画面は「準備中」に落とす
        raise ReferralUnavailable(str(exc)) from exc
    if not body:
        return {}
    try:
        return json.loads(body)
    except ValueError:
        return {}


def fetch_status(base_url: str, api_key: str, token: str) -> dict | None:
    """自分の招待コードと体験の残りを取る。SQL 未適用・通信不可なら None。"""
    try:
        return parse_status(_rpc(base_url, api_key, token, "un_referral_status", {}))
    except (ReferralUnavailable, ReferralError):
        return None


def claim(base_url: str, api_key: str, token: str, code) -> dict:
    """招待コードを使う（呼び出した本人＝被招待者）。SQL 未適用なら ReferralUnavailable。"""
    clean = normalize_code(code)
    if not is_valid_code(clean):
        return parse_claim({"ok": False, "reason": "invalid_code"})
    return parse_claim(_rpc(base_url, api_key, token, "un_referral_claim", {"p_code": clean}))
