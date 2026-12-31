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
