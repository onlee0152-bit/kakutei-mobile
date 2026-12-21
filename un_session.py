"""ログイン状態をブラウザに覚えておき、再読み込みのあとも復元する。

Streamlit はブラウザを再読み込み（更新）すると st.session_state を全部失うため、
これまでは画面を更新するたびにログインし直す必要があった。

そこで Supabase の refresh token をブラウザの Cookie に預けておき、次の訪問で
その Cookie からログインを戻す。アクセストークン（1時間で切れる）ではなく
refresh token（30日）を預けるので、翌日開いても自動で戻る。

Cookie の読み書きを Python から直接は行えない。
- st.context.cookies は「最初のリクエストの Cookie」しか見えず、Community Cloud の
  プロキシは既知の Cookie 以外をアプリへ転送しない（= 独自 Cookie は届かない）。
そこで、ブラウザ側で動く小さなコンポーネント（extra-streamlit-components の
CookieManager）に読み書きを任せる。このパッケージが無い・動かない環境では、
Cookie を使わず「その画面だけのログイン」に静かに戻る（アプリは壊れない）。

ホーム画面シェル（別ドメインの iframe）の中では、Cookie は第三者 Cookie として
扱われ、iPhone Safari では保存自体がブロックされる。そのため同じ内容を
localStorage にもミラーする。localStorage は iframe のオリジンごとに
（シェル経由ではシェルごとに）分かれて保持されるので、シェルの中でも
再接続・再読み込みのあとにログインを戻せる。Cookie は SameSite=None; Secure
にして、第三者 Cookie を許すブラウザでもシェル内で使えるようにする。

テスト（AppTest）ではブラウザの JS が動かないため、st.session_state の
TEST_COOKIE_KEY に辞書を入れると Cookie の代わりにそれを使う。
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
from datetime import datetime, timedelta

import streamlit as st

# Cookie の寿命（日）。Supabase の refresh token も既定で長く持つ。
COOKIE_MAX_AGE_DAYS = 30
# ブラウザのコンポーネントが応答するまでに、何回まで描き直して待つか。
# UN のように画面が重いと応答が遅れ、少ない回数では「Cookie なし」と
# 誤判定して再読み込みのたびにログアウト状態へ戻るため、余裕を持たせる。
MAX_COOKIE_PROBES = 20
PROBE_SLEEP_SECONDS = 0.15
# テスト用: {"cookie_name": "encoded value"} を入れると Cookie の代わりに使う。
TEST_COOKIE_KEY = "_un_test_cookies"
# 消す処理は「予約」しておき、画面が落ち着いたログイン画面で同じ key のまま描く
# （描画の途中で st.rerun() されると iframe が読み込まれずに消えることがあるため）。
DELETE_KEY = "_un_cookie_delete"

# refresh token が「もう使えない」ことを示す応答の手がかり（ネットワーク障害と区別する）。
EXPIRED_HINTS = (
    "invalid refresh",
    "refresh token",
    "refresh_token_not_found",
    "invalid_grant",
    "not found",
    "not_found",
    "revoked",
    "expired",
    "already used",
)


def encode_session(email: str, refresh_token: str) -> str:
    """Cookie に置く 1 本の文字列にする（メール＋refresh token の JSON を base64url で）。"""
    payload = {
        "e": str(email or "").strip().lower(),
        "r": str(refresh_token or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_session(value) -> dict | None:
    """Cookie の文字列を {"email", "refresh_token"} に戻す。壊れていれば None。"""
    text = str(value or "").strip()
    if not text:
        return None
    padding = "=" * (-len(text) % 4)
    try:
        raw = base64.urlsafe_b64decode(text + padding)
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    email = str(data.get("e") or "").strip().lower()
    token = str(data.get("r") or "")
    if "@" not in email or not token:
        return None
    return {"email": email, "refresh_token": token}


def is_expired_refresh_error(message) -> bool:
    """refresh token が失効している（＝ログインし直しが必要）かを判定する。"""
    text = str(message or "").lower()
    return any(hint in text for hint in EXPIRED_HINTS)


def _manager(manager_key: str):
    """Cookie を読み書きするコンポーネント。使えなければ None。"""
    try:
        from extra_streamlit_components import CookieManager
    except Exception:
        return None
    try:
        return CookieManager(key=manager_key)
    except Exception:
        return None


# --- localStorage ミラー -------------------------------------------------------
# シェル iframe では Cookie が第三者扱いで保存できないことがあるため、同じ
# 文字列を localStorage にも置く。読み取りは Cookie と合わせて 1 つの辞書に
# まとめ、競合したら localStorage 側（token 回転のたびに書き直される側）を取る。
_STORAGE_COMPONENT = None
_STORAGE_COMPONENT_TRIED = False


def _storage_component():
    """localStorage を読み書きする自前コンポーネント。使えなければ None。"""
    global _STORAGE_COMPONENT, _STORAGE_COMPONENT_TRIED
    if _STORAGE_COMPONENT_TRIED:
        return _STORAGE_COMPONENT
    _STORAGE_COMPONENT_TRIED = True
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "components", "session_storage"
    )
    if not os.path.isfile(os.path.join(path, "index.html")):
        return None
    try:
        import streamlit.components.v1 as components

        _STORAGE_COMPONENT = components.declare_component(
            "un_session_storage", path=path
        )
    except Exception:
        _STORAGE_COMPONENT = None
    return _STORAGE_COMPONENT


def _storage_call(action: str, key: str, entries=None, names=None, cookies=None):
    """localStorage コンポーネントを 1 回描く。応答前は None。

    action="write" は値を返さない（書くだけ。返すと画面全体が描き直される）。
    cookies を渡すと、同じ iframe で Cookie も書く。
    """
    component = _storage_component()
    if component is None:
        return {} if action == "read" else "error"
    try:
        kwargs = {}
        if cookies:
            kwargs["cookies"] = cookies
        return component(
            action=action,
            entries=entries or {},
            names=names or [],
            key=key,
            default=None,
            **kwargs,
        )
    except Exception:
        return {} if action == "read" else "error"


def probe_storage(manager_key: str = "un_storage_read") -> dict | None:
    """localStorage の保存内容を読む。応答前は None、無ければ {}。"""
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        return dict(override)
    value = _storage_call("read", manager_key)
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items() if isinstance(v, str)}
    counter_key = f"{manager_key}::probes"
    probes = int(st.session_state.get(counter_key, 0) or 0)
    st.session_state[counter_key] = probes + 1
    return None if probes < MAX_COOKIE_PROBES else {}


def wait_for_storage(manager_key: str = "un_storage_read") -> dict:
    """localStorage が読めるまで、短い待ち＋描き直しで待ってから返す。"""
    stored = probe_storage(manager_key)
    if stored is not None:
        return stored
    time.sleep(PROBE_SLEEP_SECONDS)
    st.rerun()
    return {}  # st.rerun() でここには来ない


def merge_cookie_snapshots(cookies: dict, stored: dict) -> dict:
    """Cookie と localStorage の保存内容をまとめる（localStorage を優先）。"""
    merged = dict(cookies or {})
    merged.update(stored or {})
    return merged


def _write_storage_value(cookie_name: str, value: str, key: str) -> None:
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        override[cookie_name] = value
        return
    _storage_call("write", key, entries={cookie_name: value})


def _delete_storage_value(cookie_name: str, key: str) -> None:
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        override.pop(cookie_name, None)
        return
    _storage_call("delete", key, names=[cookie_name])


def _next_operation_id() -> int:
    """同じ描画の中で同じ key を 2 度使わないための連番。"""
    current = int(st.session_state.get("_un_cookie_ops", 0) or 0)
    st.session_state["_un_cookie_ops"] = current + 1
    return current


def cookie_component_suffix(cookie_name: str, occurrence: int = 0) -> str:
    """Cookie ごとに安定したコンポーネント key の接尾辞。

    以前は全 Cookie で同じ key を使っていたため、1 回の描画で複数の
    Cookie を書く（登録時のプラン選択＋メール記憶など）と
    DuplicateWidgetID で落ち、登録成功後も画面が進まなかった。
    """
    safe = re.sub(r"[^A-Za-z0-9_]+", "_", str(cookie_name or "cookie")).strip("_")
    suffix = f"_{safe or 'cookie'}"
    if occurrence:
        suffix += f"_{occurrence}"
    return suffix


def _script_run_id() -> str:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        return str(getattr(ctx, "script_run_id", "") or "")
    except Exception:
        return ""


def _write_occurrence(cookie_name: str, value: str) -> int | None:
    """同じ描画での同一 Cookie・同一値の二重描画を避ける。

    戻り値は、その Cookie について何番目の異なる値か。既に同じ値を
    描いていれば None（描き直さない）。
    """
    run_id = _script_run_id()
    registry = st.session_state.get("_un_cookie_write_registry")
    if not isinstance(registry, dict) or registry.get("run_id") != run_id:
        registry = {"run_id": run_id, "values": {}}
        st.session_state["_un_cookie_write_registry"] = registry
    values = registry["values"].setdefault(str(cookie_name), [])
    if value in values:
        return None
    values.append(value)
    return len(values) - 1


def probe_session_cookies(manager_key: str = "un_cookie_read") -> dict | None:
    """ブラウザの Cookie 一覧を読む。

    戻り値:
      None  … コンポーネントがまだ応答していない（少し待って描き直す）
      {}    … 応答済みで Cookie が無い
      {...} … 読み取れた Cookie
    """
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        return dict(override)

    manager = _manager(manager_key)
    if manager is None:
        return {}
    cookies = dict(getattr(manager, "cookies", None) or {})
    if cookies:
        return cookies

    counter_key = f"{manager_key}::probes"
    probes = int(st.session_state.get(counter_key, 0) or 0)
    st.session_state[counter_key] = probes + 1
    return None if probes < MAX_COOKIE_PROBES else {}


def wait_for_session_cookies(manager_key: str = "un_cookie_read") -> dict:
    """Cookie が読めるまで、短い待ち＋描き直しで待ってから返す（最大 MAX_COOKIE_PROBES 回）。"""
    cookies = probe_session_cookies(manager_key)
    if cookies is not None:
        return cookies
    time.sleep(PROBE_SLEEP_SECONDS)
    st.rerun()
    return {}  # st.rerun() でここには来ない


def read_session_cookie(cookie_name: str, manager_key: str = "un_cookie_read") -> dict | None:
    """Cookie から {"email", "refresh_token"} を取り出す。無ければ None。"""
    cookies = wait_for_session_cookies(manager_key)
    return decode_session(cookies.get(cookie_name))


def _stable_expires(days: int) -> datetime:
    """Cookie の期限を日付単位に丸める。

    expires_at に現在時刻をそのまま入れると描画のたびにコンポーネントの
    引数が変わり、iframe が再描画されて値の返送→再実行が繰り返される。
    その再実行が本文の途中で割り込むと、押したはずのボタン（下部タブや
    ログイン送信）が1回分消えて「2回押して初めて遷移する」状態になる。
    日付単位に丸めれば同じ日の引数は安定し、無駄な再実行が起きない。
    """
    return (datetime.now() + timedelta(days=days)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def _write_cookie_value(
    cookie_name: str,
    value: str,
    manager_prefix: str,
    stable: bool,
) -> bool:
    """決められた文字列を Cookie に保存する（30日）。成功したら True。"""
    if not value:
        return False

    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        override[cookie_name] = value
        return True

    if stable:
        occurrence = _write_occurrence(cookie_name, value)
        if occurrence is None:
            return True
        suffix = cookie_component_suffix(cookie_name, occurrence)
    else:
        suffix = cookie_component_suffix(cookie_name) + f"_{_next_operation_id()}"
    # Cookie と localStorage を自前の部品 1 つでまとめて書く。
    # 以前は CookieManager の部品（読み取り＋書き込みの 2 つ）も置いていたが、
    # 部品は描かれるたびに値を返し、そのたびに画面全体が描き直されるため、
    # ログイン直後にメイン画面が 3 回ほどちらついていた（2026-12-21 ONLEE）。
    # 自前の部品は書くだけで値を返さないので、描き直しが起きない。
    if _storage_component() is not None:
        _storage_call(
            "write",
            f"{manager_prefix}_storage{suffix}",
            # Cookie が保存できないシェル iframe でも戻れるよう localStorage にも置く
            entries={cookie_name: value},
            cookies={
                cookie_name: {
                    "value": value,
                    "path": "/",
                    "expires": _stable_expires(COOKIE_MAX_AGE_DAYS).isoformat(),
                    "max_age": COOKIE_MAX_AGE_DAYS * 24 * 60 * 60,
                }
            },
        )
        return True
    # 自前の部品が無い環境だけ、従来どおり CookieManager で書く
    try:
        manager = _manager(f"{manager_prefix}_get{suffix}")
    except Exception:
        # Cookie 保存の失敗で登録・ログイン等の本処理を止めない
        return False
    if manager is None:
        return True
    try:
        manager.set(
            cookie_name,
            value,
            key=f"{manager_prefix}_set{suffix}",
            path="/",
            expires_at=_stable_expires(COOKIE_MAX_AGE_DAYS),
            max_age=COOKIE_MAX_AGE_DAYS * 24 * 60 * 60,
            same_site="none",
            secure=True,
        )
        return True
    except Exception:
        return False


def write_session_cookie(
    cookie_name: str,
    email: str,
    refresh_token: str,
    manager_prefix: str = "un_cookie_set",
    stable: bool = False,
) -> bool:
    """ログイン状態を Cookie に保存する（30日）。成功したら True。

    stable=True のときは毎回同じ key で描く（描き直しで iframe が消えない）。
    ログイン中の「Cookie を保つ」用途で使う。
    """
    value = encode_session(email, refresh_token)
    if not value:
        return False
    return _write_cookie_value(cookie_name, value, manager_prefix, stable)


# --- ログインとは別に「この端末が覚えている文字列」を置く Cookie -----------------
# 無料お試しのメール登録など、トークンを持たない小さな記憶に使う。
# 値は「t:」＋base64 で入れる（ログイン Cookie と取り違えないため）。
TEXT_PREFIX = "t:"


def encode_text(value: str) -> str:
    raw = str(value or "").strip().encode("utf-8")
    if not raw:
        return ""
    return TEXT_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_text(value) -> str:
    text = str(value or "").strip()
    if not text.startswith(TEXT_PREFIX):
        return ""
    body = text[len(TEXT_PREFIX):]
    if not body:
        return ""
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        return raw.decode("utf-8").strip()
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return ""


def write_text_cookie(
    cookie_name: str,
    value: str,
    manager_prefix: str = "un_cookie_text",
    stable: bool = True,
) -> bool:
    """短い文字列（メールアドレスなど）を Cookie に保存する（30日）。"""
    encoded = encode_text(value)
    if not encoded:
        return False
    return _write_cookie_value(cookie_name, encoded, manager_prefix, stable)


def read_text_cookie(cookies: dict, cookie_name: str) -> str:
    """read_cookies() で読んだ一覧から、保存した文字列を取り出す。"""
    return decode_text((cookies or {}).get(cookie_name))


# ログイン保持・削除のコンポーネントを、値が変わってから何回描くか。
# 毎回描き続けるとコンポーネントの応答による再実行が本文に割り込み、
# ボタンの1回目のクリックを消すことがある（下部タブ・ログインで発生）。
# 変わった直後の数回だけ描けば iframe の JS は実行され、その後は描かない。
KEEP_COOKIE_DRAWS = 2


def keep_session_cookie(cookie_name: str, email: str, refresh_token: str) -> bool:
    """ログイン中、Cookie を最新の状態に保つ。

    値（メール＋refresh token）が変わった直後の KEEP_COOKIE_DRAWS 回だけ
    同じ key・同じ位置に描く。描き直しで iframe が消える前に JS が実行される
    よう数回描き、安定したら描くのを止めて無駄な再実行を起こさない。
    """
    if not email or not refresh_token:
        return False
    value = encode_session(email, refresh_token)
    drawn = st.session_state.get("_un_keep_cookie_drawn")
    if not isinstance(drawn, dict):
        drawn = {}
        st.session_state["_un_keep_cookie_drawn"] = drawn
    state = drawn.get(cookie_name)
    if not isinstance(state, dict) or state.get("value") != value:
        state = {"value": value, "draws": 0}
        drawn[cookie_name] = state
    if int(state.get("draws", 0)) >= KEEP_COOKIE_DRAWS:
        return True
    state["draws"] = int(state.get("draws", 0)) + 1
    return write_session_cookie(
        cookie_name, email, refresh_token, manager_prefix="un_cookie_keep", stable=True
    )


def clear_session_cookie(
    cookie_name: str,
    manager_prefix: str = "un_cookie_clear",
    stable: bool = False,
) -> None:
    """Cookie を消す（ログアウト・期限切れ時）。

    コンポーネントの delete は、同じ描画で先に読み取り用コンポーネントを出していると
    実行されないことがあったため、確実に動く「期限切れの set」で消す。
    """
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        override.pop(cookie_name, None)
        return

    suffix = cookie_component_suffix(cookie_name)
    if not stable:
        suffix += f"_{_next_operation_id()}"
    _delete_storage_value(cookie_name, f"{manager_prefix}_storage_del{suffix}")
    try:
        manager = _manager(f"{manager_prefix}_get{suffix}")
    except Exception:
        return
    if manager is None:
        return
    try:
        manager.set(
            cookie_name,
            "",
            key=f"{manager_prefix}_del{suffix}",
            path="/",
            expires_at=_stable_expires(-1),
            max_age=0,
            same_site="none",
            secure=True,
        )
    except Exception:
        # 消せなくても、期限切れの token は次回の復元で失敗するだけ（アプリは止めない）
        pass


def mark_session_cookie_deleted(cookie_name: str) -> None:
    """「この Cookie は消す」と記録する。

    消す処理を描画するのは画面が落ち着いた場所（ログイン画面）にする。同じ key で
    毎回描くことで、描き直しがあっても iframe が消えず、確実に実行される。
    """
    st.session_state[DELETE_KEY] = str(cookie_name or "")
    st.session_state.pop("_un_cookie_delete_draws", None)


def render_pending_deletes(manager_prefix: str = "un_cookie_clear") -> bool:
    """消す予約があれば、Cookie を期限切れにする要素を描く。

    keep_session_cookie と同じ理由で、予約直後の数回だけ描いて止める
    （毎回描くとコンポーネント応答の再実行がクリックを消すことがある）。
    """
    cookie_name = str(st.session_state.get(DELETE_KEY) or "")
    if not cookie_name:
        return False
    draws = int(st.session_state.get("_un_cookie_delete_draws", 0) or 0)
    if draws >= KEEP_COOKIE_DRAWS:
        st.session_state.pop(DELETE_KEY, None)
        st.session_state.pop("_un_cookie_delete_draws", None)
        return False
    st.session_state["_un_cookie_delete_draws"] = draws + 1
    clear_session_cookie(cookie_name, manager_prefix=manager_prefix, stable=True)
    return True


def forget_pending_deletes() -> None:
    """ログインし直したら「消す予約」は不要になる。"""
    st.session_state.pop(DELETE_KEY, None)


def _clean_str_dict(value) -> dict:
    if not isinstance(value, dict):
        return {}
    return {str(k): v for k, v in value.items() if isinstance(v, str)}


def probe_browser_snapshot(manager_key: str = "un_browser_snapshot") -> dict | None:
    """Cookie と localStorage を自前コンポーネント 1 回の応答でまとめて読む。

    戻り値:
      None  … コンポーネントがまだ応答していない（少し待って描き直す）
      {...} … 応答済み（Cookie と localStorage をまとめたもの。無ければ {}）

    CookieManager と違い「応答前」と「Cookie が 0 個」を見分けられるので、
    Cookie が無い人でも応答が来た時点ですぐ進める。
    """
    override = st.session_state.get(TEST_COOKIE_KEY)
    if isinstance(override, dict):
        return dict(override)
    value = _storage_call("snapshot", manager_key)
    if isinstance(value, dict):
        if "storage" in value or "cookies" in value:
            return merge_cookie_snapshots(
                _clean_str_dict(value.get("cookies")),
                _clean_str_dict(value.get("storage")),
            )
        # コンポーネントが使えない環境（_storage_call が {} を返す）
        return _clean_str_dict(value)
    counter_key = f"{manager_key}::probes"
    probes = int(st.session_state.get(counter_key, 0) or 0)
    st.session_state[counter_key] = probes + 1
    return None if probes < MAX_COOKIE_PROBES else {}


def read_cookies(manager_key: str = "un_cookie_read") -> dict:
    """ブラウザの Cookie 一覧を読む（コンポーネントの応答を待つ）。

    ログイン復元と無料お試しの記憶を 1 回の読み取りで済ませるために使う。
    自前の localStorage コンポーネントが Cookie も一緒に返すので、通常は
    その応答 1 回で決まる。コンポーネントが置けない環境だけ、従来どおり
    CookieManager の応答を待つ。
    """
    if _storage_component() is not None or isinstance(
        st.session_state.get(TEST_COOKIE_KEY), dict
    ):
        snapshot = probe_browser_snapshot()
        if snapshot is not None:
            return snapshot
        time.sleep(PROBE_SLEEP_SECONDS)
        st.rerun()
        return {}  # st.rerun() でここには来ない
    cookies = wait_for_session_cookies(manager_key)
    stored = wait_for_storage()
    return merge_cookie_snapshots(cookies, stored)


def refresh_from_cookie(cookie_name: str, refresh, cookies: dict | None = None) -> tuple[str, dict]:
    """Cookie の refresh token でログインを復元する。

    refresh(refresh_token) は Supabase の token?grant_type=refresh_token を叩く
    呼び出し側の関数（成功で dict、失敗で例外）。

    戻り値: (状態, セッション情報)
      "none"    … Cookie が無い（初めての人・ログアウト済み）
      "ok"      … 復元できた（session には email / access_token / refresh_token /
                  user。user はメール確認済み判定に使う）
      "expired" … Cookie はあるがもう使えない（消してログイン画面へ）
      "error"   … 通信など一時的な失敗（Cookie は残す／ログイン画面も出す）
    """
    if cookies is None:
        saved = read_session_cookie(cookie_name)
    else:
        saved = decode_session((cookies or {}).get(cookie_name))
    if not saved:
        return "none", {}

    try:
        res = refresh(saved["refresh_token"]) or {}
    except Exception as exc:
        if is_expired_refresh_error(exc):
            # 消す処理は描画が落ち着いた場所で実行する（ここで描画すると、直後の
            # 描き直しで iframe が消えて Cookie が残ることがある）。
            mark_session_cookie_deleted(cookie_name)
            return "expired", {}
        return "error", {}

    token = str(res.get("access_token") or "")
    if not token:
        mark_session_cookie_deleted(cookie_name)
        return "expired", {}

    new_refresh = str(res.get("refresh_token") or saved["refresh_token"])
    session = {
        "email": saved["email"],
        "access_token": token,
        "refresh_token": new_refresh,
        # メール確認済みかどうかは呼び出し側が user で判定する
        # （未確認セッションでメイン画面へ進ませないため）。
        "user": res.get("user") if isinstance(res.get("user"), dict) else {},
    }
    # token が回ったときは、次の描画の keep_session_cookie() が新しい値を書く。
    return "ok", session


def capture_auth_fragment(cookie_name: str) -> None:
    """確認メールのリンク（#access_token=...&refresh_token=...）を受け取る。

    Supabase の確認リンクはトークンを URL フラグメントで返すが、Streamlit は
    フラグメントを読めない。そのままでは Gmail 等のアプリ内ブラウザで開いた
    人が「確認は済んだのにログイン画面でパスワードが自動入力されない」状態に
    なる（2026-12-13 実機）。ブラウザ側でフラグメントを読み、通常ログインと
    同じ形（Cookie＋localStorage）で保存してから、フラグメントなしで
    再読み込みする。再読み込み後は通常の Cookie 復元でログイン済みになる。
    """
    try:
        import streamlit.components.v1 as components
    except Exception:
        return
    components.html(
        r"""
        <script>
        (function() {
          try {
            var win = window.parent || window;
            var hash = (win.location.hash || "").replace(/^#/, "");
            if (!hash || hash.indexOf("refresh_token=") < 0) return;
            var params = new URLSearchParams(hash);
            var refresh = params.get("refresh_token") || "";
            var access = params.get("access_token") || "";
            if (!refresh || !access) return;
            var email = "";
            try {
              var payload = access.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
              while (payload.length % 4) payload += "=";
              email = (JSON.parse(atob(payload)).email || "").toLowerCase();
            } catch (e) {}
            if (!email || email.indexOf("@") < 0) return;
            var raw = JSON.stringify({e: email, r: refresh});
            var value = btoa(unescape(encodeURIComponent(raw)))
              .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
            var name = __COOKIE_NAME__;
            try { win.localStorage.setItem(name, value); } catch (e) {}
            try {
              win.document.cookie = name + "=" + value +
                "; path=/; max-age=" + (30 * 24 * 60 * 60) +
                "; SameSite=None; Secure";
            } catch (e) {}
            // パスワード再設定メールのリンク（type=recovery）なら、
            // 戻った画面で新しいパスワードを決めてもらう（?reset=1）。
            // それ以外（登録確認メール）は従来どおり ?verified=1。
            var isRecovery = params.get("type") === "recovery";
            var url = win.location.pathname + (isRecovery ? "?reset=1" : "?verified=1");
            win.location.replace(url);
          } catch (e) {}
        })();
        </script>
        """.replace("__COOKIE_NAME__", json.dumps(cookie_name)),
        height=0,
    )


RESET_QUERY_PARAM = "reset"


def recovery_requested() -> bool:
    """パスワード再設定メールのリンクから戻ってきたか（?reset=1）。"""
    try:
        return str(st.query_params.get(RESET_QUERY_PARAM) or "") == "1"
    except Exception:
        return False


def _clear_reset_query_param() -> None:
    try:
        if RESET_QUERY_PARAM in st.query_params:
            del st.query_params[RESET_QUERY_PARAM]
    except Exception:
        pass


def render_recovery_password_form(
    change_password,
    access_token: str,
    key_prefix: str,
    error_hint=str,
) -> None:
    """再設定リンクから戻った人に、その場で新しいパスワードを決めてもらう。

    以前は「リンクで自動ログイン → 設定 → パスワード変更」と案内するだけで、
    パスワードを忘れた人には分かりにくかった（2026-12-14 検収10・UN 再検収）。
    再設定リンクのトークンは capture_auth_fragment が通常のログインと同じ形で
    保存して ?reset=1 付きで読み直すので、ここではログイン済みのはず。
    表示中は st.stop() でメイン画面を出さない（「あとで」で閉じられる）。
    """
    if not recovery_requested() or not access_token:
        return
    st.markdown("### 新しいパスワードを決めてください")
    st.caption(
        "パスワード再設定メールのリンクからログインしました。"
        "次回から使うパスワードをここで決めます（8文字以上）。"
    )
    with st.form(f"{key_prefix}_recovery_pw_form"):
        new_pw = st.text_input(
            "新しいパスワード（8文字以上）",
            type="password",
            key=f"{key_prefix}_recovery_pw",
        )
        new_pw2 = st.text_input(
            "新しいパスワード（確認用）",
            type="password",
            key=f"{key_prefix}_recovery_pw2",
        )
        submitted = st.form_submit_button(
            "このパスワードにする", type="primary", width="stretch"
        )
    if submitted:
        if len(str(new_pw or "")) < 8:
            st.warning("パスワードは8文字以上で設定してください。")
        elif new_pw != new_pw2:
            st.warning("確認用パスワードが一致していません。")
        else:
            try:
                change_password(access_token, new_pw)
            except Exception as exc:
                st.error(f"変更できませんでした：{error_hint(exc)}")
            else:
                _clear_reset_query_param()
                st.session_state[f"{key_prefix}_recovery_done"] = True
                st.rerun()
    if st.button("あとで設定する", key=f"{key_prefix}_recovery_later", width="stretch"):
        _clear_reset_query_param()
        st.rerun()
    st.stop()


def pop_recovery_done_note(key_prefix: str) -> str:
    """再設定が終わった直後の1回だけ出す案内。"""
    if st.session_state.pop(f"{key_prefix}_recovery_done", False):
        return "新しいパスワードを設定しました。次回からは新しいパスワードでログインしてください。"
    return ""
