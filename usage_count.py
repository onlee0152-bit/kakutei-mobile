"""利用状況を日ごとの回数で数える（2026-12-31 ONLEE「お客さんの動きが分からないのは困る」）。

送るのは出来事の名前・回数・読み取りにかかった秒だけ。メールアドレス、IP、
端末の識別子、Cookie、写真、レシートの中身は送らない。
保存先は Supabase の app_daily_counts（sql/app_usage_counts.sql）。
表がまだ無い・通信できないときは、何も起こさず画面もそのまま進む。
"""
import json
import threading
import urllib.request

EVENTS = (
    "app_open",
    "trial_open",
    "trial_sample",
    "trial_read_ok",
    "trial_read_ng",
    "trial_limit",
    "trial_export",
    "member_read_ok",
    "member_read_ng",
    "member_batch_ok",
    "member_batch_ng",
    "signup",
)

# 流入元（utm）ごとにも数える出来事（2027-01-02 会議室319・322行）。
SOURCE_EVENTS = ("app_open", "trial_open", "signup")

# 受け付ける値（会議室322行の仮ルール + LINE + ランディング経由）。ここに無い値は "other"、
# 付いていないときは "none" として数える。URL の文字列そのものは保存しない。
UTM_SOURCES = ("x", "instagram", "linkedin", "accountant", "openpress", "line", "landing")
UTM_MEDIUMS = ("social", "email", "pr", "web")
UTM_CAMPAIGNS = ("reshitoru_app_launch",)
NO_UTM = "none"
OTHER_UTM = "other"


def _pick(value, allowed) -> str:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    text = str(value or "").strip().lower()
    if not text:
        return NO_UTM
    return text if text in allowed else OTHER_UTM


def utm_from_params(params) -> dict:
    """URL の utm_source / utm_medium / utm_campaign を、決めた値だけに絞る。"""
    get = getattr(params, "get", None)
    if get is None:
        return {"source": NO_UTM, "medium": NO_UTM, "campaign": NO_UTM}
    return {
        "source": _pick(get("utm_source", ""), UTM_SOURCES),
        "medium": _pick(get("utm_medium", ""), UTM_MEDIUMS),
        "campaign": _pick(get("utm_campaign", ""), UTM_CAMPAIGNS),
    }


def _post(url: str, api_key: str, payload: bytes) -> None:
    try:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "apikey": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception:
        pass  # 数え漏れより、撮影と読み取りを止めないことを優先する


def count(base_url: str, api_key: str, event: str, seconds: float = 0.0, times: int = 1):
    """裏で 1 回だけ送る。画面は待たない。送らないときは None。"""
    if event not in EVENTS or not base_url or not api_key or times < 1:
        return None
    payload = json.dumps(
        {"p_event": event, "p_seconds": round(float(seconds or 0), 2), "p_times": int(times)}
    ).encode("utf-8")
    thread = threading.Thread(
        target=_post,
        args=(f"{base_url.rstrip('/')}/rest/v1/rpc/app_count", api_key, payload),
        daemon=True,
    )
    thread.start()
    return thread


def count_source(base_url: str, api_key: str, event: str, utm):
    """流入元ごとの回数に 1 を足す（裏で送る）。送らないときは None。"""
    if event not in SOURCE_EVENTS or not base_url or not api_key:
        return None
    utm = utm or {}
    payload = json.dumps(
        {
            "p_event": event,
            "p_source": _pick(utm.get("source"), UTM_SOURCES + (OTHER_UTM,)),
            "p_medium": _pick(utm.get("medium"), UTM_MEDIUMS + (OTHER_UTM,)),
            "p_campaign": _pick(utm.get("campaign"), UTM_CAMPAIGNS + (OTHER_UTM,)),
        }
    ).encode("utf-8")
    thread = threading.Thread(
        target=_post,
        args=(f"{base_url.rstrip('/')}/rest/v1/rpc/app_count_source", api_key, payload),
        daemon=True,
    )
    thread.start()
    return thread
