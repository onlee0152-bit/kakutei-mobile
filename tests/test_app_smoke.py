"""Streamlit AppTest による画面スモークテスト（外部ネットワークなし）。

Supabase REST はローカルの偽サーバーで応答し、Secrets は一時ディレクトリの
.streamlit/secrets.toml に置く。streamlit の AppTest が使えない環境では skip する。

確認していること:
- UN: 会員 / 無料プレビューの両方が描画でき、会員バッジと3つの判断カードが出る
- UN: 契約管理の expander がタブより下にあり、全幅の濃い解約ボタンが無い
- UN / Pro: メールアドレスが生のまま描画されない（mailto 自動リンク防止）
- Pro: 会員バッジと新しい value-prop コピーが出る

実行: python3 -m unittest discover -s tests -v
"""
import copy
import csv
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

try:
    from streamlit.testing.v1 import AppTest
except Exception:  # streamlit 未導入の環境では skip
    AppTest = None

MEMBER_EMAIL = "member@example.com"
MONITOR_EMAIL = "monitor@example.com"
FREE_EMAIL = "free@example.com"
# メール確認が完了し、ログイン済みの FREE ユーザー（メイン画面に入れる状態）
CONFIRMED_FREE_PRO_SESSION = {
    "pro_free_email": FREE_EMAIL,
    "un_sync_email": FREE_EMAIL,
    "un_access_token": "test-access-token",
    "pro_email_confirmed": True,
}
# ログイン記憶（Cookie）テスト用: 偽 Supabase が受け付ける値
GOOD_PASSWORD = "correct-password"
VALID_REFRESH_TOKEN = "valid-refresh-token"

FIXED_ITEMS = [
    {"id": "fx_salary", "flow_type": "入金", "name": "給与（手取り）", "amount": 250000},
    {"id": "fx_rent", "flow_type": "出金", "name": "事務所家賃", "amount": 90000},
]

USER_ROW = {
    "opening_balance": 500000,
    "tax_reserve_rate": 20,
    "un_balance": 0,
    "current_stage": "Stage 1：整頓のはじまり",
    "monthly_fixed_income": 250000,
    "fixed_items": FIXED_ITEMS,
}

# 変動必須費（電気・食費など）を登録しているユーザー
ESSENTIAL_ITEMS = [
    {"id": "es_denki", "name": "電気", "amount": 8000},
    {"id": "es_food", "name": "食費", "amount": 40000},
]
ESSENTIAL_USER_ROW = {**USER_ROW, "essential_items": ESSENTIAL_ITEMS}

# 旧スキーマ（fixed_items 列なし・monthly_fixed_income だけ）のユーザー
LEGACY_USER_ROW = {
    "opening_balance": 500000,
    "tax_reserve_rate": 20,
    "un_balance": 0,
    "current_stage": "Stage 1：整頓のはじまり",
    "monthly_fixed_income": 250000,
}

TX_ROWS = [
    {
        "id": 1,
        "tx_date": "2026-11-05",
        "flow_type": "入金",
        "partner": "テスト商事",
        "category": "事業売上",
        "cf_attribute": "入金・売上",
        "amount": 800000,
        "memo": "",
    },
    {
        "id": 2,
        "tx_date": "2026-11-08",
        "flow_type": "出金",
        "partner": "事務所家賃",
        "category": "地代家賃",
        "cf_attribute": "日々のベース",
        "amount": 120000,
        "memo": "",
    },
    {
        "id": 3,
        "tx_date": "2026-12-01",
        "flow_type": "出金",
        "partner": "文具店",
        "category": "消耗品費",
        "cf_attribute": "日々のベース",
        "amount": 30000,
        "memo": "",
    },
]


class _FakeSupabaseHandler(BaseHTTPRequestHandler):
    """PostgREST の最小モック。読み取り系だけ意味のあるデータを返す。"""

    def log_message(self, *args):  # テスト出力を汚さない
        return

    def _send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            return self.rfile.read(length)
        return b""

    def _auth_user(self, email=""):
        state = _STATE.get("auth_confirmation_state", True)
        user = {
            "id": "user-1",
            "email": email or _STATE.get("auth_email", MEMBER_EMAIL),
        }
        if state is True:
            user["email_confirmed_at"] = "2026-12-01T00:00:00Z"
            user["confirmed_at"] = "2026-12-01T00:00:00Z"
        elif state is False:
            user["email_confirmed_at"] = None
            user["confirmed_at"] = None
        return user

    def do_GET(self):
        if "/auth/v1/user" in self.path:
            self._send_json(self._auth_user())
        elif "un_users" in self.path:
            self._send_json([_STATE.get("user_row", dict(USER_ROW))])
        elif "un_transactions" in self.path:
            self._send_json(_STATE.get("tx_rows", TX_ROWS))
        else:
            self._send_json([])

    def _note_write(self, method):
        _STATE.setdefault("writes", []).append(method + " " + self.path)

    def do_POST(self):
        body = self._read_body()
        if "rpc/un_register_lead" in self.path:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            _STATE.setdefault("leads", []).append(payload)
            self._send_json({})
            return
        if "rpc/un_referral_status" in self.path:
            _STATE.setdefault("referral_status_calls", []).append(self.path)
            payload = _STATE.get("referral_status_payload")
            # 確定（confirm）後は、特典付与済みの status に切り替える
            if _STATE.get("confirms") and _STATE.get("referral_status_after_confirm"):
                payload = _STATE["referral_status_after_confirm"]
            if payload is None:
                self._send_json([], status=404)
            else:
                self._send_json(payload)
            return
        if "rpc/un_referral_confirm" in self.path:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            _STATE.setdefault("confirms", []).append(payload)
            response = _STATE.get("referral_confirm_payload")
            if response is None:
                self._send_json([], status=404)
            else:
                self._send_json(response)
            return
        if "rpc/un_referral_mark_reward" in self.path:
            self._send_json({"ok": True})
            return
        if "rpc/un_referral_claim" in self.path:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            _STATE.setdefault("claims", []).append(payload)
            response = _STATE.get("referral_claim_payload")
            if response is None:
                self._send_json([], status=404)
            else:
                self._send_json(response)
            return
        if "/auth/v1/" in self.path:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}

            if "grant_type=refresh_token" in self.path:
                # ログイン記憶（Cookie）の復元を確かめるための応答
                if str(payload.get("refresh_token") or "") == VALID_REFRESH_TOKEN:
                    self._send_json(
                        {
                            "access_token": "access-restored",
                            "refresh_token": VALID_REFRESH_TOKEN,
                            "token_type": "bearer",
                            "expires_in": 3600,
                            "user": self._auth_user(),
                        }
                    )
                else:
                    self._send_json(
                        {
                            "error": "invalid_grant",
                            "error_description": "Invalid Refresh Token: Refresh Token Not Found",
                        },
                        status=400,
                    )
                return

            if "grant_type=password" in self.path:
                if _STATE.get("login_error"):
                    self._send_json({"msg": _STATE["login_error"]}, status=400)
                elif str(payload.get("password") or "") == GOOD_PASSWORD:
                    self._send_json(
                        {
                            "access_token": "access-from-password",
                            "refresh_token": VALID_REFRESH_TOKEN,
                            "token_type": "bearer",
                            "expires_in": 3600,
                            "user": self._auth_user(payload.get("email", "")),
                        }
                    )
                else:
                    self._send_json({"msg": "Invalid login credentials"}, status=400)
                return

            if "resend" in self.path:
                _STATE.setdefault("resends", []).append(
                    {"path": self.path, "payload": payload}
                )
                self._send_json({})
                return

            if "signup" in self.path:
                _STATE.setdefault("signups", []).append(self.path)
                signup_mode = _STATE.get("signup_mode", "")
                email = str(payload.get("email") or "")
                if signup_mode == "already_registered_success":
                    # Supabase の列挙防止応答: 成功のように見えるがメールは送られない
                    user = self._auth_user(email)
                    user["identities"] = []
                    self._send_json(user)
                    return
                if signup_mode in ("token_unconfirmed", "token_confirmed"):
                    previous = _STATE.get("auth_confirmation_state", True)
                    _STATE["auth_confirmation_state"] = (
                        signup_mode == "token_confirmed"
                    )
                    user = self._auth_user(email)
                    _STATE["auth_confirmation_state"] = previous
                    self._send_json(
                        {
                            "access_token": "access-from-signup",
                            "refresh_token": VALID_REFRESH_TOKEN,
                            "token_type": "bearer",
                            "expires_in": 3600,
                            "user": user,
                        }
                    )
                    return
                # 登録済みのメール（メンバー登録でよくあるケース）
                if email == MEMBER_EMAIL:
                    self._send_json({"msg": "User already registered"}, status=422)
                    return
                # メール確認が必要な状態（access_token なし）を返す
                user = self._auth_user(email)
                user["email_confirmed_at"] = None
                user["confirmed_at"] = None
                self._send_json(user)
                return
            # その他の Auth は失敗応答（ログイン失敗の案内を確かめるため）
            self._send_json({"msg": "Invalid login credentials"}, status=400)
            return
        self._send_json([])

    def do_PATCH(self):
        body = self._read_body()
        if "un_users" in self.path:
            try:
                payload = json.loads(body or b"{}")
            except ValueError:
                payload = {}
            if isinstance(payload, dict):
                _STATE.setdefault("user_row", dict(USER_ROW)).update(payload)
            self._send_json([])
            return
        self._note_write("PATCH")
        self._send_json([{"id": 1}])

    def do_DELETE(self):
        self._read_body()
        self._note_write("DELETE")
        self._send_json([{"id": 1}])


def _ui_text(at) -> str:
    parts = []
    for collection in (at.markdown, at.caption, at.info, at.warning, at.success, at.error):
        for element in collection:
            value = str(getattr(element, "value", ""))
            if value.lstrip().startswith("<style"):
                continue  # 見た目の CSS は判定に使わない
            parts.append(value)
    return "\n".join(parts)


def _open_pro_signup(at):
    """入口（ログイン主役）から新規会員登録画面を開く。"""
    next(
        b for b in at.button if b.label == "FREE 月30件まで 新規会員登録"
    ).click().run()
    return at


def _open_un_signup(at):
    """UN 入口（ログイン主役）から新規会員登録画面を開く。"""
    next(b for b in at.button if b.label == "新規会員登録").click().run()
    return at


def _open_un_section(at, label: str):
    """UN の左ドロワーを開いて行を選び、そのセクションへ移る。"""
    next(b for b in at.button if b.label == "メニュー").click().run()
    next(b for b in at.button if b.label == label).click().run()
    return at


def _open_un_record(at, mode: str):
    """UN の「記録」を開き、上部の3ボタン（撮影／スマート決済／手入力）から選ぶ。"""
    _open_un_section(at, "記録")
    next(b for b in at.button if b.label == mode).click().run()
    return at


def _main_order(at):
    return [
        (str(getattr(element, "type", type(element).__name__)), getattr(element, "label", None))
        for element in at.main
    ]


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class _AppSmokeBase(unittest.TestCase):
    def run_app(
        self,
        filename: str,
        session_state: dict,
        user_row: dict | None = None,
        referral_status: dict | None = None,
        referral_claim: dict | None = None,
        referral_confirm: dict | None = None,
        referral_status_after_confirm: dict | None = None,
        query_params: dict | None = None,
        tx_rows: list | None = None,
    ):
        # 各アプリ実行のたびに DB のユーザー行を初期値に戻す（テスト間の独立性）
        _STATE["user_row"] = copy.deepcopy(user_row or USER_ROW)
        _STATE["tx_rows"] = copy.deepcopy(TX_ROWS if tx_rows is None else tx_rows)
        _STATE["writes"] = []
        _STATE["leads"] = []
        _STATE["signups"] = []
        _STATE["claims"] = []
        _STATE["referral_status_calls"] = []
        # 友達紹介の RPC: 既定は「準備中」（404）。テストごとに応答を差し替える。
        _STATE["referral_status_payload"] = copy.deepcopy(referral_status)
        _STATE["referral_claim_payload"] = copy.deepcopy(referral_claim)
        _STATE["referral_confirm_payload"] = copy.deepcopy(referral_confirm)
        _STATE["referral_status_after_confirm"] = copy.deepcopy(
            referral_status_after_confirm
        )
        _STATE["confirms"] = []
        _STATE["auth_confirmation_state"] = True
        _STATE["auth_email"] = MEMBER_EMAIL
        _STATE["signup_mode"] = ""
        _STATE["login_error"] = ""
        _STATE["resends"] = []
        at = AppTest.from_file(str(REPO / filename), default_timeout=90)
        for key, value in (query_params or {}).items():
            at.query_params[key] = value
        for key, value in session_state.items():
            at.session_state[key] = value
        at.run()
        return at


_STATE = {}


def setUpModule():
    """全テストで 1 つの偽 Supabase と 1 つの secrets.toml を共有する。

    Streamlit の st.secrets は最初に読んだ内容を保持するため、クラスごとに
    secrets.toml を書き換えると古いポートを見てしまう。
    """
    if AppTest is None:
        return
    tmpdir = tempfile.mkdtemp(prefix="kakutei_apptest_")
    os.makedirs(os.path.join(tmpdir, ".streamlit"), exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeSupabaseHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    with open(os.path.join(tmpdir, ".streamlit", "secrets.toml"), "w", encoding="utf-8") as handle:
        handle.write(
            f'SUPABASE_URL = "http://127.0.0.1:{port}"\n'
            'SUPABASE_KEY = "test-anon-key"\n'
            f'ADMIN_EMAILS = "{MEMBER_EMAIL}"\n'
            'STRIPE_PORTAL_URL = "https://billing.stripe.com/p/session/test_portal"\n'
        )
    _STATE.update(
        writes=[],
        tmpdir=tmpdir,
        old_cwd=os.getcwd(),
        server=server,
        thread=thread,
        user_row=dict(USER_ROW),
    )
    os.chdir(tmpdir)


def tearDownModule():
    if not _STATE:
        return
    os.chdir(_STATE["old_cwd"])
    _STATE["server"].shutdown()
    _STATE["server"].server_close()


class UnCashflowSmokeTest(_AppSmokeBase):
    def _run(self, email: str, user_row: dict | None = None):
        return self.run_app(
            "un_cashflow.py",
            {"user_email": email, "access_token": "test-access-token"},
            user_row=user_row,
        )

    def test_entry_is_title_login_and_signup_button_only(self):
        # はじめての人には短い説明と料金、体験ボタンを先に出す（2026-12-17）。
        # 写真ヒーローは登録画面の中だけ（2026-12-11 Kim 指示）
        at = self.run_app("un_cashflow.py", {})
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("金持ちのキャッシュフロー", text)
        self.assertIn("今月貯蓄できるお金", text)
        self.assertIn("月額880円／年額8,800円（税込）・最初の1ヶ月無料", text)
        self.assertNotIn("お金の流れと余白を、心地よく整える場所。", text)
        labels = [b.label for b in at.button]
        self.assertIn("新規会員登録", labels)
        self.assertLess(
            labels.index("登録なしでまず体験する"), labels.index("ラウンジへ入る")
        )
        self.assertIn("パスワードを忘れた方", [e.label for e in at.expander])
        _open_un_signup(at)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("お金の流れと余白を、心地よく整える場所。", text)
        self.assertIn("ログインへ戻る", [b.label for b in at.button])
        self.assertNotIn("パスワードを忘れた方", [e.label for e in at.expander])

    def test_member_dashboard_and_quiet_contract_area(self):
        at = self._run(MEMBER_EMAIL)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        # 会員バッジと3つの判断カード
        self.assertIn("un-hero-score-value", text)
        # 新デザイン：主役の数字は「貯蓄できるお金」（前月の固定費を除いた見込み）
        self.assertIn("貯蓄できるお金", text)
        self.assertIn("前月の固定費を除いた見込み（使わなければ残る額）", text)
        self.assertIn("税金の取り置き目安", text)
        self.assertIn("安心の余白", text)
        self.assertNotIn("レシートを撮る", [b.label for b in at.button])
        self.assertIn("記録", [b.label for b in at.button])
        self.assertNotIn("流れ", [b.label for b in at.button])
        # 上部バーはメニュー（2本線）と招待だけ。旧・下タブは左ドロワーの行に置き換えた
        self.assertIn("メニュー", [b.label for b in at.button])
        self.assertIn("招待", [b.label for b in at.button])
        self.assertEqual(
            [],
            [t.label for t in at.tabs if t.label in ("流れ", "記録", "明細", "設定")],
        )
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertEqual([], list(at.exception))
        for label in ("メイン", "記録", "明細", "アカウント・設定"):
            self.assertIn(label, [b.label for b in at.button])
        # ドロワーが開いていてもメインは隠れない
        self.assertIn("貯蓄できるお金", _ui_text(at))
        # ドロワー内に「閉じる」行はなく、開いている間は招待も消える
        self.assertNotIn("✕ 閉じる", [b.label for b in at.button])
        self.assertNotIn("招待", [b.label for b in at.button])
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertNotIn("アカウント・設定", [b.label for b in at.button])
        # 閉じたら招待が戻る
        self.assertIn("招待", [b.label for b in at.button])

        # UN Score と 2つのRunway（今のまま / 会社を辞めたら）
        self.assertIn("UN SCORE", text)
        self.assertIn("2つの余白", text)
        self.assertIn("今のペースなら", text)
        self.assertIn("会社を辞めたら（固定収入ゼロ）", text)
        self.assertIn("黒字ペース", text)

        # 毎月の固定収支が読み込まれ、ダッシュボードに固定収入と固定支出が両方出る
        self.assertIn("毎月の固定収入 ¥250,000・固定費 ¥90,000", text)
        self.assertIn("毎月の支出 ¥165,000/月", text)

        # 「記録」＞「手入力」に固定収支の項目一覧と追加フォームがある
        _open_un_record(at, "手入力")
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("給与（手取り）", text)
        self.assertIn("事務所家賃", text)
        self.assertIn("固定収入（入金）", text)
        self.assertIn("固定費（家賃など金額が決まっている支出）", text)
        self.assertIn("合計 ¥250,000/月", text)
        self.assertIn("合計 ¥90,000/月", text)
        self.assertIn("種別", [select.label for select in at.selectbox])
        self.assertIn("項目名", [field.label for field in at.text_input])
        self.assertIn("月額・円", [field.label for field in at.number_input])
        self.assertIn("追加して保存", [button.label for button in at.button])
        self.assertEqual(2, len([b for b in at.button if b.label == "削除"]))

        # 月別の詳細テーブルは「明細」の折りたたみの中（旧・流れの下半分）
        _open_un_section(at, "明細")
        self.assertIn("今月の予算の残り（目安）", _ui_text(at))
        expander_labels = [expander.label for expander in at.expander]
        self.assertIn("月別の詳細データを見る", expander_labels)
        self.assertIn("支出属性の内訳を見る", expander_labels)
        self.assertNotIn("ご契約・お支払い情報の確認", expander_labels)

        # 契約管理はアカウント・設定セクションの中
        _open_un_section(at, "アカウント・設定")
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn(
            "ご契約・お支払い情報の確認", [e.label for e in at.expander]
        )

        # モニター特別枠（Stripe 契約なし）には請求管理リンクを出さない
        self.assertNotIn("契約管理・停止画面を開く", text)
        self.assertNotIn("契約管理・停止画面を開く", [b.label for b in at.link_button])
        self.assertNotIn("Stripe ご契約管理ページを開く", text)
        self.assertIn("モニター特別枠としてご利用中です（Stripe決済不要）", text)

        # メールアドレスは生のまま描画しない（mailto 自動リンク防止）
        self.assertNotIn(MEMBER_EMAIL, text)
        self.assertNotIn("mailto", text)

    def test_capture_cta_opens_the_capture_view(self):
        """下部メニューの「記録」は撮影から開く（メインの主ボタンは廃止）。"""
        at = self._run(MEMBER_EMAIL)
        self.assertNotIn("レシートを撮る", [b.label for b in at.button])
        next(b for b in at.button if b.label == "記録").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("記録", at.session_state["un_view"])
        self.assertEqual("撮影", at.session_state["un_record_mode"])
        self.assertIn("レシートを撮る（レシー撮る）", _ui_text(at))

    def test_add_fixed_expense_item_saves_and_lists(self):
        at = _open_un_record(self._run(MEMBER_EMAIL), "手入力")
        next(s for s in at.selectbox if s.label == "種別").set_value("固定費（家賃・通信費等）")
        next(f for f in at.text_input if f.label == "項目名").set_value("通信費")
        next(n for n in at.number_input if n.label == "月額・円").set_value(8000)
        next(b for b in at.button if b.label == "追加して保存").click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("「通信費」を追加しました。", _ui_text(at))
        names = [item["name"] for item in at.session_state["fixed_items"]]
        self.assertEqual(["給与（手取り）", "事務所家賃", "通信費"], names)
        # monthly_fixed_income は「入金」合計と同期したまま
        self.assertEqual(at.session_state["monthly_fixed_income"], 250000)
        text = _ui_text(at)
        self.assertIn("通信費", text)
        self.assertIn("合計 ¥98,000/月", text)

    def test_add_fixed_income_item_keeps_monthly_total_in_sync(self):
        at = _open_un_record(self._run(MEMBER_EMAIL), "手入力")
        next(s for s in at.selectbox if s.label == "種別").set_value("固定収入（手取り）")
        next(f for f in at.text_input if f.label == "項目名").set_value("家賃収入")
        next(n for n in at.number_input if n.label == "月額・円").set_value(120000)
        next(b for b in at.button if b.label == "追加して保存").click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("「家賃収入」を追加しました。", _ui_text(at))
        self.assertEqual(at.session_state["monthly_fixed_income"], 370000)
        _open_un_section(at, "メイン")
        self.assertIn("毎月の固定収入 ¥370,000・固定費 ¥90,000", _ui_text(at))

    def test_delete_fixed_item_updates_totals(self):
        at = _open_un_record(self._run(MEMBER_EMAIL), "手入力")
        delete_buttons = [b for b in at.button if b.label == "削除"]
        self.assertEqual(2, len(delete_buttons))
        # 2つ目＝固定支出（事務所家賃）を削除
        delete_buttons[1].click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("「事務所家賃」を削除しました。", _ui_text(at))
        self.assertEqual(
            ["給与（手取り）"], [item["name"] for item in at.session_state["fixed_items"]]
        )
        text = _ui_text(at)
        self.assertIn("まだ登録はありません。", text)
        self.assertIn("合計 ¥0/月", text)
        _open_un_section(at, "メイン")
        self.assertIn("毎月の固定収入 ¥250,000・固定費 ¥0", _ui_text(at))
        self.assertEqual(at.session_state["monthly_fixed_income"], 250000)

    def test_legacy_monthly_fixed_income_is_shown_as_item(self):
        at = self._run(MEMBER_EMAIL, user_row=LEGACY_USER_ROW)
        self.assertEqual([], list(at.exception))
        self.assertIn("毎月の固定収入 ¥250,000・固定費 ¥0", _ui_text(at))
        _open_un_record(at, "手入力")
        self.assertIn("固定収入（手取り）", _ui_text(at))
        self.assertEqual(
            ["legacy_income"], [item["id"] for item in at.session_state["fixed_items"]]
        )

    def test_free_preview_copy_and_muted_cards(self):
        at = self._run(FREE_EMAIL)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        self.assertIn("税金と生活費を混ぜない", text)
        # 新デザインで主役の数字は「今月つかっていいお金」から「貯蓄できるお金」に変わった
        self.assertIn("今月「貯蓄できるお金」が一目でわかる", text)
        self.assertIn("貯蓄できるお金", text)
        self.assertNotIn("UN Private Member", text)
        self.assertIn("無料プレビュー", text)
        # 無料ユーザーには契約管理欄を出さない
        self.assertNotIn("ご契約・お支払い情報の確認", [e.label for e in at.expander])
        # プレビューでもスコアと2つの余白の存在は見える（中身は沈める）
        self.assertIn("UN SCORE", text)
        self.assertIn("2つの余白", text)
        # メールは生のまま描画しない
        self.assertNotIn(FREE_EMAIL, text)
        self.assertNotIn("mailto", text)


class KakuteiProSmokeTest(_AppSmokeBase):
    def test_member_header_and_quiet_contract_link(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "un_sync_email": MEMBER_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_plan_label": "レシー撮る Standard有効中（月額プラン・月1,000件まで）",
                "pro_membership_kind": "stripe",
            },
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        # ログイン後のメインでは大きなヒーローカードは出さず、会員状態は
        # 1行のピルだけにする（撮影ブロックと「出力」ボタンを画面内に収めるため）
        self.assertNotIn("レシートを撮るだけ。確定申告の「あとでやる」をゼロに。", text)
        self.assertIn("◆ Standard", text)
        # バーはバッジ ◆Standard＋枠の種類だけ（重複表示防止）
        self.assertIn("（月額プラン・月1,000件まで）", text)
        self.assertNotIn("Standard有効中", text)
        self.assertNotIn("UNログイン", text)

        # 契約管理まわりはメインに出さず、アカウント・設定セクションに寄せる
        self.assertNotIn(
            "アカウント管理・プラン変更 / ログアウト", [e.label for e in at.expander]
        )
        # UN案内はレシー撮るを関係者へ先に配る間は出さない（2026-12-22 ONLEE、
        # SHOW_UN_IN_RESHITORU）。ドロワーにはお問い合わせだけが出る
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertNotIn(
            "UN | 金持ちのキャッシュフローを開く", [b.label for b in at.link_button]
        )
        self.assertIn("お問い合わせ", [b.label for b in at.link_button])
        next(b for b in at.button if b.label == "アカウント・設定").click().run()
        self.assertEqual([], list(at.exception))
        self.assertNotIn(
            "UN | 金持ちのキャッシュフローを開く", [b.label for b in at.link_button]
        )
        self.assertIn("アカウント管理・プラン変更 / ログアウト", [e.label for e in at.expander])
        self.assertNotIn("契約管理・停止画面を開く", [b.label for b in at.link_button])
        text = _ui_text(at)
        self.assertIn("Stripe ご契約管理ページを開く", text)

        self.assertNotIn(MEMBER_EMAIL, text)
        self.assertNotIn("mailto", text)

    def test_quiet_first_screen_and_spotlight(self):
        record = {
            "日付": "2026-12-01",
            "取引先・店名": "文具店",
            "勘定科目": "消耗品費",
            "税込金額": 1200,
            "税率(%)": "",
            "消費税額": "",
            "インボイス番号": "",
            "支払方法": "",
            "摘要・品目": "",
            "画像ファイル名": "",
        }
        at = self.run_app(
            "kakutei_pro.py",
            {"records": [record], **CONFIRMED_FREE_PRO_SESSION},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        # メール確認・ログイン済みの無料ユーザーのステータス
        self.assertIn("今月の使用 0/30 件（残り 30 件）", text)
        self.assertIn("レシー撮る", text)
        self.assertNotIn("撮るだけ確定申告 Pro", text)
        self.assertNotIn("UNログイン", text)
        # スポットライトとログイン導線はメインに出さない（アカウント・設定の先）
        self.assertNotIn("レシートを撮るだけで終わらせない", text)
        # 「画像もZIPに同梱する」は登録セクションの中（上部バーより前には置かない）
        order = _main_order(at)
        topbar_index = next(i for i, (_, label) in enumerate(order) if label == "メニュー")
        toggle_index = next(
            i
            for i, (kind, label) in enumerate(order)
            if kind == "toggle" and label == "画像もZIPに同梱する（撮影前にオン）"
        )
        self.assertGreater(toggle_index, topbar_index)

        # UN案内はレシー撮るを関係者へ先に配る間は出さない（2026-12-22 ONLEE、
        # SHOW_UN_IN_RESHITORU）。アカウント・設定セクションはすぐ設定内容が見える
        next(b for b in at.button if b.label == "メニュー").click().run()
        text = _ui_text(at)
        self.assertNotIn("撮った経費がそのまま手残り・納税リザーブ・資産スコア（UN）に変わります", text)
        self.assertNotIn("UN | 金持ちのキャッシュフローを開く", [b.label for b in at.link_button])
        next(b for b in at.button if b.label == "アカウント・設定").click().run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertNotIn("UN | 金持ちのキャッシュフローを開く", [b.label for b in at.link_button])
        self.assertIn(
            "アカウント管理・プラン変更 / ログアウト",
            [e.label for e in at.expander],
        )

    def test_passcode_member_status_is_shown_without_login(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "is_pro": True,
                "pro_plan_label": "Pro版有効中（パスコード認証）",
                "pro_membership_kind": "passcode",
            },
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("Pro版有効中（パスコード認証）", text)
        self.assertNotIn("無料お試し（10件まで・ログイン不要）", text)

    def test_monitor_member_does_not_see_stripe_portal(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "un_sync_email": MONITOR_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_plan_label": "Standard有効中（運営付与枠・決済不要）",
                "pro_membership_kind": "monitor",
            },
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        self.assertIn("◆ Standard", text)
        # 契約まわりはアカウント・設定セクションの先で確認する
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "アカウント・設定").click().run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertNotIn("Stripe ご契約管理ページを開く", text)
        # 「特別枠」はステータス行の1箇所だけ（プラン欄で繰り返さない）
        self.assertEqual(text.count("運営付与枠"), 1)
        self.assertIn("Stripe決済は不要です。", text)
        self.assertNotIn(MONITOR_EMAIL, text)
        self.assertNotIn("mailto", text)


SLOGAN = "友達の間と新しい出会いで「あなたの金銭フロー(金銭感覚）は何点（UN）ですか？」と質問されることが当たり前になること"


class ProZipCsvTest(_AppSmokeBase):
    """ZIP の中身も CSV に統一（明細CSV＋集計CSV＋画像、Excel は入れない）。"""

    RECORDS = [
        {
            "日付": "2026-12-01",
            "取引先・店名": "文具店",
            "勘定科目": "消耗品費",
            "税込金額": 1200,
            "税率(%)": "",
            "消費税額": "",
            "インボイス番号": "",
            "支払方法": "",
            "摘要・品目": "",
            "画像ファイル名": "20261201_001.jpg",
        },
        {
            "日付": "2026-12-02",
            "取引先・店名": "タクシー",
            "勘定科目": "交通費",
            "税込金額": 3000,
            "税率(%)": "",
            "消費税額": "",
            "インボイス番号": "",
            "支払方法": "",
            "摘要・品目": "",
            "画像ファイル名": "",
        },
    ]

    def test_zip_contains_csvs_and_images_not_xlsx(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "records": copy.deepcopy(self.RECORDS),
                **CONFIRMED_FREE_PRO_SESSION,
                "keep_images": True,
                "saved_images": {"20261201_001.jpg": b"fake-image"},
            },
        )
        self.assertEqual([], list(at.exception))

        # 書き出しは「出力」セクションを開いた時点で作られる（メイン画面の「出力」ボタンで移動）
        next(b for b in at.button if b.label == "出力").click().run()
        self.assertEqual([], list(at.exception))

        zip_bytes = at.session_state["zip_bytes"]
        self.assertTrue(zip_bytes)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = zf.namelist()
            # Excel は入らない
            self.assertFalse(any(n.endswith(".xlsx") for n in names), names)
            meisai = [n for n in names if n.startswith("kakutei_meisai_")]
            shuukei = [n for n in names if n.startswith("kakutei_shuukei_")]
            self.assertEqual(1, len(meisai), names)
            self.assertEqual(1, len(shuukei), names)
            self.assertIn("receipts/20261201_001.jpg", names)
            # 集計CSVは科目ごとの合計（金額の大きい順）
            rows = list(
                csv.reader(io.StringIO(zf.read(shuukei[0]).decode("utf-8-sig")))
            )
            self.assertEqual(rows[0], ["勘定科目", "税込金額"])
            self.assertEqual(
                rows[1:], [["交通費", "3000"], ["消耗品費", "1200"]]
            )
            # 明細CSVには2件とも入る
            detail_rows = list(
                csv.reader(io.StringIO(zf.read(meisai[0]).decode("utf-8-sig")))
            )
            self.assertEqual(3, len(detail_rows))


class ProMenuNavTest(_AppSmokeBase):
    """メニュー型ナビ：メニューは左からかぶさるドロワー（本文は押し下げない）。

    メインは撮影だけ、出力は下のボタン、その他はドロワーの先。
    """

    RECORD = {
        "日付": "2026-12-01",
        "取引先・店名": "文具店",
        "勘定科目": "消耗品費",
        "税込金額": 1200,
        "税率(%)": "",
        "消費税額": "",
        "インボイス番号": "",
        "支払方法": "",
        "摘要・品目": "",
        "画像ファイル名": "",
    }

    def _run(self):
        return self.run_app(
            "kakutei_pro.py",
            {
                "records": [copy.deepcopy(self.RECORD)],
                **CONFIRMED_FREE_PRO_SESSION,
            },
        )

    def test_main_shows_capture_and_export_button(self):
        at = self._run()
        self.assertEqual([], list(at.exception))
        # 既定は「登録（撮影）」セクション（アップローダが見え、明細表は出ない）
        self.assertTrue(len(at.file_uploader) > 0)
        self.assertEqual([], list(at.data_editor))
        # 上部バーにメニュー、撮影ブロックの下に「出力」ボタン（基本動線）
        labels = [b.label for b in at.button]
        self.assertIn("メニュー", labels)
        self.assertIn("出力", labels)
        # メニューボタンはCSSで描く2本線（少し大きく44px）。
        # CSSは画面テキストに含まれないためソースで確認する
        source = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
        # 2本線はSVG背景。疑似要素は content:none で消す（×事故防止）
        self.assertIn("background-image: url(\"data:image/svg+xml", source)
        self.assertIn("content: none !important", source)
        self.assertIn('[data-testid="stSidebarCollapsedControl"]', source)
        # 開閉どちらでも常に2本線だけ。×への切替CSSは置かない
        # （条件付き<style>や:hasでの回転は使わない）
        self.assertNotIn(
            "body:has(.st-key-pro_menu) .st-key-pro_menu_toggle", source
        )
        self.assertNotIn('".st-key-pro_menu_toggle button::before{', source)
        # UN案内はドロワー最下部に固定する（flexのautoは効かないため）
        self.assertIn(".st-key-pro_menu_un {", source)
        self.assertIn("bottom: calc(52px", source)
        # 2本線は細く（SVGの rect 高さ2）、回転CSSは置かない
        self.assertIn("height='2'", source)
        self.assertNotIn("rotate(", source)
        self.assertIn("min-height: 44px", source)
        # 状態ゾーンのカードに今月の件数・残りが集約されている
        self.assertIn("今月", _ui_text(at))
        # 項目ごとに1行ずつの縦並び（左ラベル・右値）で、
        # 「・」区切りの横並びにはなっていない
        ui = _ui_text(at)
        # プラン名は上のバッジで出すため状態カードでは繰り返さない
        self.assertIn("累計登録", ui)
        self.assertIn("pro-status-row", ui)
        self.assertNotIn("・ 今月", ui)
        # 副次要素（スポットライト等）はメインに出さない
        self.assertNotIn("レシートを撮るだけで終わらせない", _ui_text(at))

    def test_export_button_goes_to_export_and_back(self):
        at = self._run()
        next(b for b in at.button if b.label == "出力").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("export", at.session_state["pro_section"])
        self.assertEqual(1, len(at.data_editor))
        self.assertEqual([], list(at.file_uploader))

        # 出力セクションの「ホーム」でメインへ戻れる（表記統一）
        self.assertNotIn("撮影に戻る", [b.label for b in at.button])
        next(b for b in at.button if b.label == "ホーム").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertTrue(len(at.file_uploader) > 0)
        self.assertEqual([], list(at.data_editor))

    def test_menu_opens_and_section_switches(self):
        at = self._run()
        # メニューを開くと左ドロワーが出て、メイン画面はそのまま残る
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertEqual([], list(at.exception))
        self.assertTrue(at.session_state["pro_menu_open"])
        labels = [b.label for b in at.button]
        # ドロワー内に「閉じる」行は置かない（戻る導線を増やさない）
        self.assertNotIn("✕ 閉じる", labels)
        # ドロワーが開いている間は上部バーの招待が消える
        self.assertNotIn("招待", labels)
        self.assertIn("ホーム", labels)
        self.assertIn("アカウント・設定", labels)
        # 出力はドロワーの行に入れない（「出力」ボタンはメイン画面の
        # 基本動線の1つだけ）
        self.assertEqual(1, labels.count("出力"))
        # ログイン済みなので友達紹介の行も出る
        self.assertIn("友達紹介", labels)
        # ドロワーが開いていてもメイン（撮影）は隠れない
        self.assertTrue(len(at.file_uploader) > 0)
        self.assertIn("出力", labels)
        self.assertEqual([], list(at.data_editor))

        # メニューボタンの再押下で閉じて、メイン画面に戻る
        # （ログイン状態・セクションはそのまま）。招待も戻る
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertEqual([], list(at.exception))
        self.assertFalse(at.session_state["pro_menu_open"])
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertTrue(len(at.file_uploader) > 0)
        self.assertIn("招待", [b.label for b in at.button])

        # もう一度メニューボタンを押すとドロワーだけが閉じて、メイン画面に戻る
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertEqual([], list(at.exception))
        self.assertFalse(at.session_state["pro_menu_open"])
        labels = [b.label for b in at.button]
        self.assertNotIn("ホーム", labels)
        self.assertNotIn("アカウント・設定", labels)
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertTrue(len(at.file_uploader) > 0)

        # 「アカウント・設定」を選ぶとパネルが閉じ、そのセクションへ移動する
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "アカウント・設定").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("account", at.session_state["pro_section"])
        self.assertFalse(at.session_state["pro_menu_open"])
        # UN案内はアカウント画面にはなく、すぐ設定内容が見える
        self.assertNotIn(
            "UN | 金持ちのキャッシュフローを開く", [b.label for b in at.link_button]
        )
        self.assertEqual([], list(at.file_uploader))

        # アカウント画面の「ホーム」でもメインへ戻れる（表記統一）
        self.assertNotIn("メインに戻る", [b.label for b in at.button])
        next(b for b in at.button if b.label == "ホーム").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertTrue(len(at.file_uploader) > 0)

        # メニューから「ホーム」へも戻れる
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "ホーム").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertTrue(len(at.file_uploader) > 0)


class UnIntegratedProTest(_AppSmokeBase):
    """UN の中に一体型で入った「撮影（レシー撮る）」セクション。"""

    def _run(self, email=MEMBER_EMAIL, user_row=None, extra=None):
        state = {
            "user_email": email,
            "access_token": "test-access-token",
            "un_view": "撮影",
        }
        state.update(extra or {})
        return self.run_app("un_cashflow.py", state, user_row=user_row)

    def test_member_can_capture_inside_un(self):
        at = self._run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        # 別アプリへ移動しないことが伝わる
        self.assertIn("レシートを撮る（レシー撮る）", text)
        self.assertIn("別のアプリへ移動する必要はありません", text)
        # Pro と同じ「撮影（背面カメラ）＋画像・PDFを選ぶ」で、st.camera_input は使わない
        self.assertFalse(at.camera_input)
        uploader_labels = [u.label for u in at.file_uploader]
        self.assertIn("撮影", uploader_labels)
        self.assertIn("画像・PDFを選択", uploader_labels)
        self.assertIn("画像もZIPに同梱する", [t.label for t in at.toggle])
        # Pro と同じ「登録 / 出力」の2ビュー
        tab_labels = [t.label for t in at.tabs]
        self.assertIn("登録", tab_labels)
        self.assertIn("出力", tab_labels)
        # レシートなしの経費入力と、確定申告用の書き出し
        self.assertIn("勘定科目", [s.label for s in at.selectbox])
        # 保存は「共有・保存」ボタンだけ（ダウンロードボタンは置かない）
        self.assertEqual([], [b.label for b in at.download_button])
        # UN メンバーは件数の上限を設けない（10件・50件の制限を出さない）
        self.assertIn("登録できる件数に上限がありません", text)
        self.assertNotIn("無料お試し枠", text)
        self.assertNotIn("50 件", text)

    def test_zip_toggle_is_remembered_in_session(self):
        at = self._run()
        toggle = next(t for t in at.toggle if t.label == "画像もZIPに同梱する")
        # レシー撮ると初期値をそろえ、画像同梱はオンが既定
        self.assertTrue(toggle.value)
        self.assertTrue(at.session_state["un_keep_images"])

        toggle.set_value(False).run()
        self.assertEqual([], list(at.exception))
        self.assertFalse(at.session_state["un_keep_images"])
        next(
            t for t in at.toggle if t.label == "画像もZIPに同梱する"
        ).set_value(True).run()
        self.assertEqual([], list(at.exception))
        self.assertTrue(at.session_state["un_keep_images"])

    def test_turning_zip_toggle_off_clears_kept_images(self):
        at = self._run(
            extra={
                "un_keep_images": True,
                "un_saved_images": {"20261201_001.jpg": b"fake-image"},
            }
        )
        self.assertEqual([], list(at.exception))
        self.assertTrue(at.session_state["un_saved_images"])

        next(t for t in at.toggle if t.label == "画像もZIPに同梱する").set_value(False).run()
        self.assertEqual([], list(at.exception))
        self.assertEqual({}, at.session_state["un_saved_images"])
        self.assertNotIn(
            "ZIP一括ダウンロード（Excel＋レシート画像）",
            [b.label for b in at.download_button],
        )

    def test_zip_download_appears_when_images_are_kept(self):
        at = self._run(
            extra={
                "un_keep_images": True,
                "un_saved_images": {"20261201_001.jpg": b"fake-image"},
                "un_image_index": [
                    {
                        "日付": "2026-12-01",
                        "取引先・内容": "文具店",
                        "金額": 30000,
                        "画像ファイル名": "20261201_001.jpg",
                    }
                ],
            }
        )
        self.assertEqual([], list(at.exception))
        # ダウンロードボタンは無く、保存は「共有・保存」（components）のみ
        self.assertEqual([], [b.label for b in at.download_button])
        self.assertIn("レシート画像 1 枚", _ui_text(at))

    def test_free_user_sees_gate_and_free_pro_link(self):
        at = self._run(FREE_EMAIL)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("UN メンバーシップ限定機能：レシート撮影・経費入力", text)
        self.assertIn("月30件まで無料で使えます", text)
        self.assertIn("reshitoru.onrender.com", text)
        self.assertFalse(at.camera_input)
        self.assertNotIn("撮影", [u.label for u in at.file_uploader])
        self.assertNotIn("画像もZIPに同梱する", [t.label for t in at.toggle])


class UnVisionTest(_AppSmokeBase):
    """社内のビジョン文（UN VISION）はアプリの画面に出さない。

    スローガンは私たちの間で共有するもので、アプリにそのまま載せる
    コピーではない（ユーザー確認済み）。将来うっかり戻さないための回帰テスト。
    """

    def test_internal_slogan_is_not_shown_on_dashboard(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertNotIn("UN VISION", text)
        self.assertNotIn(SLOGAN, text)
        # 社内の接続診断（プロジェクトID・テーブル名）も出さない
        self.assertNotIn("接続診断", [e.label for e in at.expander])
        self.assertNotIn("un_transactions", text)

    def test_internal_slogan_is_not_shown_on_login_landing(self):
        at = self.run_app("un_cashflow.py", {})
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertNotIn("UN VISION", text)
        self.assertNotIn(SLOGAN, text)
        self.assertIn("ラウンジへ入る", [b.label for b in at.button])


class UnVariableCostRemovalTest(_AppSmokeBase):
    """変動必須費は画面から廃止（毎月変わる生活費は「撮影」「記録」で実額を入れる）。"""

    def _run(self, user_row=None):
        return self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
            user_row=user_row,
        )

    def test_stored_essential_items_are_ignored(self):
        text = _ui_text(self._run(ESSENTIAL_USER_ROW))
        # DB に残っていても読みません（48,000 は引かない）。
        # 今日使っていいお金は残高基準（旧 ¥855,000）ではなく月予算基準。
        self.assertNotIn("¥855,000", text)
        self.assertIn("毎月の支出 ¥165,000/月", text)
        self.assertNotIn("変動必須費", text)

    def test_fixed_item_form_has_only_income_and_expense(self):
        at = _open_un_record(self._run(), "手入力")
        options = next(s for s in at.selectbox if s.label == "種別").options
        self.assertEqual(["固定収入（手取り）", "固定費（家賃・通信費等）"], options)
        self.assertNotIn("変動必須費", _ui_text(at))
        self.assertEqual(2, len([b for b in at.button if b.label == "削除"]))
        # 電気・ガス・食費は「撮影」「記録」で入れることを案内する
        self.assertIn("電気・ガス・食費のように毎月変わる生活費は、「撮影」または「手入力」で実額を入れると", _ui_text(at))


class UnDetailEditTest(_AppSmokeBase):
    def _run(self, extra=None):
        state = {
            "user_email": MEMBER_EMAIL,
            "access_token": "test-access-token",
            "un_view": "明細",
        }
        state.update(extra or {})
        return self.run_app("un_cashflow.py", state)

    def test_detail_table_is_editable(self):
        at = self._run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(1, len(at.data_editor))
        # 変更が無いときは保存ボタンを出さない（誤操作で何も起きない）
        self.assertNotIn("変更を保存（クラウドへ反映）", [b.label for b in at.button])
        self.assertIn("変更はありません。", _ui_text(at))

    def test_edited_amount_is_patched_and_explained(self):
        at = self._run()
        at.session_state["un_detail_editor"] = {
            "edited_rows": {1: {"金額": 150000}},
            "added_rows": [],
            "deleted_rows": [],
        }
        at.run()
        text = _ui_text(at)
        self.assertIn("保存前の確認：更新 1件", text)
        self.assertIn("更新：2026-11-08 / 事務所家賃 / ¥120,000（金額）", text)

        next(b for b in at.button if b.label.startswith("変更を保存")).click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("明細を保存しました（1 件を更新）", _ui_text(at))
        self.assertTrue(any(w.startswith("PATCH") for w in _STATE.get("writes", [])))

    def test_deleted_row_is_deleted_in_cloud(self):
        at = self._run()
        at.session_state["un_detail_editor"] = {
            "edited_rows": {},
            "added_rows": [],
            "deleted_rows": [2],
        }
        at.run()
        self.assertIn("保存前の確認：削除 1件", _ui_text(at))
        next(b for b in at.button if b.label.startswith("変更を保存")).click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("1 件を削除", _ui_text(at))
        self.assertTrue(any(w.startswith("DELETE") for w in _STATE.get("writes", [])))


class UnTabStateTest(_AppSmokeBase):
    def test_section_choice_is_remembered_after_action(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
        )
        self.assertEqual("メイン", at.session_state["un_view"])

        # 旧セッションの「記録・取込」は「記録」＞「手入力」に寄せる
        at.session_state["un_view"] = "記録・取込"
        at.run()
        self.assertEqual("記録", at.session_state["un_view"])
        self.assertEqual("手入力", at.session_state["un_record_mode"])

        next(s for s in at.selectbox if s.label == "種別").set_value("固定費（家賃・通信費等）")
        next(f for f in at.text_input if f.label == "項目名").set_value("通信費")
        next(n for n in at.number_input if n.label == "月額・円").set_value(8000)
        next(b for b in at.button if b.label == "追加して保存").click().run()

        self.assertEqual([], list(at.exception))
        # st.rerun() の後も「記録」＞「手入力」のまま（メインに戻らない）
        self.assertEqual("記録", at.session_state["un_view"])
        self.assertEqual("手入力", at.session_state["un_record_mode"])
        self.assertIn("「通信費」を追加しました。", _ui_text(at))

    def test_detail_section_can_be_selected_from_drawer(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
        )
        _open_un_section(at, "明細")
        self.assertEqual([], list(at.exception))
        self.assertEqual("明細", at.session_state["un_view"])
        self.assertFalse(at.session_state.get("un_menu_open"))
        self.assertIn("入出金の記録一覧（その場で修正・削除できます）", _ui_text(at))
        # メニューボタンの再押下でもドロワーは閉じ、今いるセクションに戻る
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertTrue(at.session_state.get("un_menu_open"))
        next(b for b in at.button if b.label == "メニュー").click().run()
        self.assertFalse(at.session_state.get("un_menu_open"))
        self.assertEqual("明細", at.session_state["un_view"])


class KakuteiProLoginTest(_AppSmokeBase):
    def test_guest_trial_opens_the_trial_screen(self):
        # 登録なし体験は components/pro_trial の画面で、撮影・サンプル・出力まで
        # 同じ画面の中で試す（2026-12-18）。読み取りと書き出しの中身は
        # tests/test_pro_guest_trial_20261217.py で確かめる。
        at = self.run_app("kakutei_pro.py", {})
        next(b for b in at.button if b.label == "登録なしでまず体験する").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("guest", at.session_state["_pro_entry_view"])
        self.assertEqual([], at.session_state["_pro_trial_rows"])
        # 旧体験のボタンは出ない
        labels = [b.label for b in at.button]
        self.assertNotIn("このサンプルを読み取る", labels)

    def test_free_trial_copy_and_no_internal_diagnostics(self):
        at = self.run_app("kakutei_pro.py", {})
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # はじめての人には説明（3ステップ・料金）と体験を先に出す
        # （2026-12-17 ONLEE 指示）。写真ヒーローは登録画面の中のまま。
        self.assertIn("レシートを撮るだけで経費データに。", text)
        self.assertIn("カメラを向けるだけ", text)
        self.assertIn("月額 550円／年額 5,500円・税込", text)
        self.assertNotIn("FREE ・ 月30件まで", text)
        self.assertNotIn("確定申告の準備がぐっとラクになります", text)
        self.assertNotIn("撮るだけ確定申告 Pro", text)
        self.assertNotIn("KAKUTEI PRO", text)
        labels = [b.label for b in at.button]
        self.assertIn("登録なしでまず体験する", labels)
        # ログインも同じ画面の下にある
        self.assertIn("メンバーログイン", labels)
        self.assertIn("FREE 月30件まで 新規会員登録", [b.label for b in at.button])
        self.assertNotIn("確認メールを送る", [b.label for b in at.button])
        # ヒーローの生 HTML タグが画面に出ていないこと
        # 空行のあとのインデントで Markdown コードブロック化しないよう、
        # ヒーロー HTML は行頭から書く（生タグ表示の再発防止）
        from pathlib import Path

        pro_source = (Path(__file__).resolve().parent.parent / "kakutei_pro.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('\n<div class="pro-photo-sub">', pro_source)
        self.assertNotIn('\n            <div class="pro-photo-sub">', pro_source)
        # 接続診断（Supabase プロジェクトID・テーブル名）は画面に出さない
        self.assertNotIn("接続診断（アカウント・接続先の確認）", [e.label for e in at.expander])
        self.assertNotIn("接続診断", text)
        self.assertNotIn("un_transactions", text)
        self.assertNotIn("Supabase", text)

    def test_login_failure_is_explained_in_japanese(self):
        at = self.run_app("kakutei_pro.py", {})
        # 入口はログイン主役なので、そのままログイン欄が出る
        at.text_input(key="pro_gate_login_form_mail").set_value("member@example.com")
        at.text_input(key="pro_gate_login_form_pw").set_value("wrong-password")
        next(b for b in at.button if b.label == "メンバーログイン").click().run()

        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("ログインできませんでした：メールアドレスかパスワードが違います", text)
        # 英語の生エラーは出さず、日本語の案内だけにする
        self.assertNotIn("Invalid login credentials", text)


class ProFreeEmailEntryTest(_AppSmokeBase):
    """無料でもメール登録をしてから月30件を使う入口。

    - 初めての人は、いきなり撮影画面ではなくメール登録の画面から始まる
    - 登録したメールは un_leads（RPC）と Cookie に残る
    - メール確認が完了するまではメイン画面へ進ませない
    - 有料メンバー・ログイン済みの人は、今まで通りそのまま進む
    """

    def test_first_visit_is_the_free_entry(self):
        at = self.run_app("kakutei_pro.py", {})
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # はじめての人：体験→FREE登録→ログインの順（2026-12-17）。
        # 写真ヒーローと詳しい注記は登録画面へ
        self.assertNotIn("FREE ・ 月30件まで", text)
        self.assertNotIn("確認メールのリンクを開くと使い始められます", text)
        self.assertEqual(
            ["登録なしでまず体験する", "FREE 月30件まで 新規会員登録", "メンバーログイン"],
            [b.label for b in at.button],
        )
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        # ボタンを押すと新規会員登録画面が開く
        _open_pro_signup(at)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("新規会員登録", text)
        # 説明（ヒーロー・3ステップ・注記）は登録画面の中にある
        self.assertIn("FREE ・ 月30件まで", text)
        self.assertIn("確定申告の準備がぐっとラクになります", text)
        self.assertIn("カメラを向けるだけ", text)
        self.assertIn("確認メールのリンクを開くと使い始められます", text)
        _cb = {c.key: c for c in at.checkbox}
        self.assertIn("利用規約とプライバシーポリシーに同意します（必須）", _cb["pro_free_terms_agreed"].label)
        self.assertFalse(_cb["pro_free_terms_agreed"].value)
        self.assertIn("使い方や新機能のご案内メールを受け取る（任意）", _cb["pro_free_marketing_opt_in"].label)
        self.assertFalse(_cb["pro_free_marketing_opt_in"].value)
        self.assertIn("ご案内メールは、チェックした方にのみお送りします", text)
        self.assertIn("確認メールを送る", [b.label for b in at.button])
        self.assertIn("ログインへ戻る", [b.label for b in at.button])
        # まだ撮影画面（タブ）は出さない
        self.assertEqual([], [t.label for t in at.tabs if t.label in ("登録", "出力")])
        self.assertNotIn("un_transactions", text)
        self.assertNotIn("Supabase", text)

    def test_entry_toggle_switches_between_signup_and_login(self):
        at = self.run_app("kakutei_pro.py", {})
        # 最初の画面に登録フォームは出ない（体験・登録はボタンから）
        self.assertEqual([], list(at.exception))
        self.assertEqual(
            ["登録なしでまず体験する", "FREE 月30件まで 新規会員登録", "メンバーログイン"],
            [b.label for b in at.button],
        )
        input_keys = [ti.key for ti in at.text_input]
        self.assertIn("pro_gate_login_form_mail", input_keys)
        self.assertIn("pro_gate_login_form_pw", input_keys)
        self.assertNotIn("pro_free_mail", input_keys)
        # 新規会員登録ボタンを押すと、登録画面だけが出る
        _open_pro_signup(at)
        self.assertEqual([], list(at.exception))
        self.assertEqual(
            ["確認メールを送る", "ログインへ戻る"], [b.label for b in at.button]
        )
        input_keys = [ti.key for ti in at.text_input]
        self.assertIn("pro_free_mail", input_keys)
        self.assertNotIn("pro_gate_login_form_mail", input_keys)
        # 「ログインへ戻る」でログイン画面に戻る
        next(b for b in at.button if b.label == "ログインへ戻る").click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])

    def test_signup_waits_for_email_confirmation_before_main(self):
        at = self.run_app("kakutei_pro.py", {"_un_test_cookies": {}})
        _open_pro_signup(at)
        at.text_input(key="pro_free_mail").set_value("NewFree@Example.com")
        at.text_input(key="pro_free_pw").set_value("secret123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        at.checkbox(key="pro_free_marketing_opt_in").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()

        self.assertEqual([], list(at.exception))
        # 案内メールに同意した方だけ DB（un_leads）に残る
        self.assertEqual(
            [{"p_email": "newfree@example.com", "p_source": "pro_free"}],
            _STATE["leads"],
        )
        # 画面と Cookie が覚えている（次に開いても登録を繰り返さない）
        self.assertEqual("newfree@example.com", at.session_state["pro_free_email"])
        from un_session import read_text_cookie

        self.assertEqual(
            "newfree@example.com", read_text_cookie(at.session_state["_un_test_cookies"], "pro_free")
        )
        text = _ui_text(at)
        # 確認前はメイン画面へ進ませず、確認待ち画面だけを出す
        self.assertIn("確認メールを送信しました", text)
        self.assertIn("既に登録済みの場合はメールは届きません", text)
        self.assertIn("ログインをお試しください", text)
        self.assertIn("確認メールを再送する", [b.label for b in at.button])
        self.assertNotIn("メニュー", [b.label for b in at.button])
        self.assertNotIn("出力", [b.label for b in at.button])
        self.assertEqual([], list(at.file_uploader))
        # 確認メールのリンクは Pro に戻る（?verified=1）
        self.assertEqual(1, len(_STATE["signups"]))
        self.assertIn(
            "redirect_to=https%3A%2F%2Freshitoru.onrender.com%2F%3Fverified%3D1",
            _STATE["signups"][0],
        )
    def test_signup_after_verified_link_still_waits_for_confirmation(self):
        # ?verified=1 がアドレスバーに残ったまま新規登録しても、
        # 確認待ち画面へ移る（「送信中…」で固まらない）。
        at = self.run_app(
            "kakutei_pro.py",
            {"_un_test_cookies": {}},
            query_params={"verified": "1"},
        )
        _open_pro_signup(at)
        at.text_input(key="pro_free_mail").set_value("again@example.com")
        at.text_input(key="pro_free_pw").set_value("secret123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("確認メールを送信しました", _ui_text(at))
        self.assertIn("確認メールを再送する", [b.label for b in at.button])
        self.assertNotIn("送信中…", [b.label for b in at.button])
        self.assertEqual(
            "again@example.com",
            at.session_state["pro_pending_email_confirmation"],
        )
        self.assertNotIn("_pro_signup_submitting_at", at.session_state)
        # 遅らせた Cookie 書き込みも次回描画で実行されている
        from un_session import read_text_cookie

        self.assertEqual(
            "again@example.com",
            read_text_cookie(at.session_state["_un_test_cookies"], "pro_free"),
        )

    def test_registered_email_signup_explains_no_mail_and_login(self):
        at = self.run_app("kakutei_pro.py", {})
        _open_pro_signup(at)
        at.text_input(key="pro_free_mail").set_value(MEMBER_EMAIL)
        at.text_input(key="pro_free_pw").set_value("secret123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()

        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("確認メールを送信しました", text)
        self.assertIn("既に登録済みの場合はメールは届きません", text)
        self.assertIn("ログインをお試しください", text)
        self.assertNotIn("今月の使用 0/30 件（残り 30 件）", text)
        self.assertEqual([], list(at.file_uploader))

    def test_short_password_is_rejected_and_nothing_is_stored(self):
        at = self.run_app("kakutei_pro.py", {})
        _open_pro_signup(at)
        at.text_input(key="pro_free_mail").set_value("someone@example.com")
        at.text_input(key="pro_free_pw").set_value("123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("パスワードは8文字以上で設定してください。", _ui_text(at))
        self.assertEqual([], _STATE["leads"])
        self.assertFalse(at.session_state["pro_free_email"])

    def test_free_cookie_only_prefills_login_without_granting_access(self):
        from un_session import encode_text

        at = self.run_app(
            "kakutei_pro.py",
            {"_un_test_cookies": {"pro_free": encode_text(FREE_EMAIL)}},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # メールを覚えているだけでは使用権を渡さない。ログイン入口へ戻す。
        self.assertNotIn("今月の使用 0/30 件（残り 30 件）", text)
        self.assertEqual([], list(at.file_uploader))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        self.assertEqual(
            FREE_EMAIL, at.text_input(key="pro_gate_login_form_mail").value
        )
        self.assertEqual(
            ["メンバーログイン", "登録なしでまず体験する", "FREE 月30件まで 新規会員登録"],
            [b.label for b in at.button],
        )
    def test_member_and_logged_in_users_skip_the_entry(self):
        member = self.run_app(
            "kakutei_pro.py",
            {
                "un_sync_email": MEMBER_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_membership_kind": "stripe",
                "pro_plan_label": "レシー撮る Standard有効中（月額プラン・月1,000件まで）",
            },
        )
        self.assertEqual([], list(member.exception))
        self.assertNotIn("確認メールを送る", [b.label for b in member.button])
        self.assertIn("◆ Standard", _ui_text(member))

        # 無料アカウントでログイン済みの人も、そのまま撮影できる
        logged_in_free = self.run_app(
            "kakutei_pro.py",
            {"un_sync_email": FREE_EMAIL, "un_access_token": "test-access-token"},
        )
        self.assertEqual([], list(logged_in_free.exception))
        self.assertNotIn("確認メールを送る", [b.label for b in logged_in_free.button])
        self.assertIn("クラウド同期中", _ui_text(logged_in_free))


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class ProSignupPlanChoiceTest(_AppSmokeBase):
    """新規登録時の FREE / Standard 選択（既定 FREE、確認後に最終確認へ）。"""

    def test_entry_defaults_to_free_and_shows_comparison(self):
        at = self.run_app("kakutei_pro.py", {})
        _open_pro_signup(at)
        self.assertEqual([], list(at.exception))
        self.assertEqual("FREE", at.segmented_control(key="pro_signup_plan").value)
        text = _ui_text(at)
        self.assertIn("月30件まで", text)
        self.assertIn("無料・カード登録不要", text)
        self.assertIn("月1,000件まで", text)
        self.assertIn("月額550円（税込）", text)
        self.assertNotIn("最低3か月課金", text)
        self.assertIn("FREEで始めて、あとからいつでもStandardへ変更できます", text)

        at.segmented_control(key="pro_signup_plan").set_value("Standard")
        at.run()
        self.assertEqual([], list(at.exception))
        self.assertIn(
            "メール確認とログインのあとにお申し込み前の最終確認へ進みます",
            _ui_text(at),
        )

    def test_standard_signup_waits_for_confirmation_without_checkout(self):
        at = self.run_app("kakutei_pro.py", {"_un_test_cookies": {}})
        _open_pro_signup(at)
        at.segmented_control(key="pro_signup_plan").set_value("Standard")
        at.run()
        at.text_input(key="pro_free_mail").set_value("standard-hope@example.com")
        at.text_input(key="pro_free_pw").set_value("secret123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()

        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # 確認前は決済へ進ませず、確認待ち画面だけ（希望は覚えている）
        self.assertIn("メール確認をお願いします", text)
        self.assertIn("Standardのお申し込み（最終確認）へ進めます", text)
        self.assertNotIn("お申し込み前の最終確認", text)
        self.assertEqual([], list(at.file_uploader))
        self.assertEqual("standard", at.session_state["pro_signup_plan_choice"])
        self.assertEqual(
            "standard-hope@example.com", at.session_state["pro_signup_plan_email"]
        )
        from un_session import read_text_cookie

        self.assertEqual(
            "standard-hope@example.com|standard",
            read_text_cookie(at.session_state["_un_test_cookies"], "pro_signup_plan"),
        )

    def test_confirmed_login_routes_standard_hope_to_final_confirmation(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                **CONFIRMED_FREE_PRO_SESSION,
                "pro_signup_plan_choice": "standard",
                "pro_signup_plan_email": FREE_EMAIL,
            },
        )
        self.assertEqual([], list(at.exception))
        self.assertEqual("account", at.session_state["pro_section"])
        self.assertTrue(at.session_state["pro_signup_standard_pending"])
        text = _ui_text(at)
        self.assertIn("新規登録時にStandardを選択いただきました", text)
        self.assertIn("お申し込み前の最終確認", text)
        self.assertTrue(
            any("解約条件（期間末まで利用可）を確認しました" in c.label for c in at.checkbox),
            [c.label for c in at.checkbox],
        )

        # 「あとで検討する」で希望を取り下げるとメインへ戻り、二度と案内しない
        next(
            b for b in at.button if b.label == "あとで検討する（FREEで使う）"
        ).click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertFalse(at.session_state["pro_signup_standard_pending"])
        self.assertEqual("free", at.session_state["pro_signup_plan_choice"])
        self.assertNotIn("新規登録時にStandardを選択いただきました", _ui_text(at))

    def test_cookie_intent_routes_after_fresh_login(self):
        from un_session import encode_text

        at = self.run_app(
            "kakutei_pro.py",
            {
                "_un_test_cookies": {
                    "pro_free": encode_text(FREE_EMAIL),
                    "pro_signup_plan": encode_text(f"{FREE_EMAIL}|standard"),
                }
            },
        )
        self.assertEqual([], list(at.exception))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        at.text_input(key="pro_gate_login_form_pw").set_value(GOOD_PASSWORD)
        next(b for b in at.button if b.label == "メンバーログイン").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual("account", at.session_state["pro_section"])
        self.assertIn("お申し込み前の最終確認", _ui_text(at))

    def test_other_accounts_intent_does_not_route(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                **CONFIRMED_FREE_PRO_SESSION,
                "pro_signup_plan_choice": "standard",
                "pro_signup_plan_email": "someone-else@example.com",
            },
        )
        self.assertEqual([], list(at.exception))
        self.assertEqual("input", at.session_state["pro_section"])
        self.assertFalse(at.session_state["pro_signup_standard_pending"])
        self.assertNotIn("新規登録時にStandardを選択いただきました", _ui_text(at))


class UploaderLabelCleanupTest(unittest.TestCase):
    """アップローダの「同じ言葉の見出し＋英語ボタン」を戻さないための確認。

    ボタン自体に日本語を出すので、上のラベル（同じ言葉）と英語の説明文
    （Upload / 200MB per file ...）は出さない。ラベルは label_visibility で隠し、
    ボタンの種類は key で見分ける（カメラ起動も同じ key で束ねる）。
    """

    APPS = ("kakutei_pro.py", "un_cashflow.py")

    def _source(self, name):
        return (REPO / name).read_text(encoding="utf-8")

    def test_every_file_uploader_hides_its_label(self):
        for name in self.APPS:
            src = self._source(name)
            calls = src.split("st.file_uploader(")[1:]
            self.assertTrue(calls, name)
            for call in calls:
                body = call.split("\n        )")[0]
                self.assertIn('label_visibility="collapsed"', body, f"{name}: {body[:80]}")

    def test_buttons_show_japanese_actions_not_english(self):
        for name in self.APPS:
            src = self._source(name)
            # 英語の説明文（Upload / 200MB per file）は出さない
            self.assertIn("stFileUploaderDropzoneInstructions", src, name)
            # ボタンの文言は CSS の content で日本語にする
            for word in ("撮影", "画像・PDFを選択"):
                self.assertIn(f'content: "{word}";', src, name)
        un_src = self._source("un_cashflow.py")
        for word in ("スクショを選択", "Excel・CSVを選択"):
            self.assertIn(f'content: "{word}";', un_src)
        self.assertNotIn('content: "ファイル選択";', un_src)
        # ボタンの見た目は JS の属性付けに頼らず、ウィジェット key の
        # st-key- クラスで CSS から直接当てる（JS が遅れると英語の
        # 小さい Upload ボタンが露出するため。2026-12-11 実機指摘）。
        pro_src = self._source("kakutei_pro.py")
        for key in ("st-key-cam_up_", "st-key-up_"):
            self.assertIn(key, pro_src, key)
        for key in (
            "st-key-un_cam_up_",
            "st-key-un_receipt_upload_",
            "st-key-shot_up_",
            "st-key-excel_up_",
        ):
            self.assertIn(key, un_src, key)

    def test_share_buttons_are_labelled_by_what_they_save(self):
        # 出力ページに「共有・保存」が2つ並ぶため、何が保存されるか
        # ラベルで区別する（2026-12-11 Kim 指摘）。
        pro_src = self._source("kakutei_pro.py")
        for label in (
            "明細（ZIP）を共有・保存",
            "明細CSVを共有・保存",
        ):
            self.assertIn(f'label="{label}"', pro_src, label)
        # 会計ソフト用は画像同梱に合わせて CSV／ZIP を出し分ける（2026-12-22 ONLEE）
        for label in (
            "会計ソフト用CSVを共有・保存",
            "会計ソフト用CSV（ZIP）を共有・保存",
        ):
            self.assertIn(f'"label": "{label}"', pro_src, label)
        un_src = self._source("un_cashflow.py")
        for label in (
            "経費Excelを共有・保存",
            "画像ZIPを共有・保存",
            "キャッシュフローExcelを共有・保存",
        ):
            self.assertIn(f'label="{label}"', un_src, label)

    def test_help_expanders_are_quiet(self):
        # 「…について」は主要ボタンより目立たせない（Kim 2026-12-11）。
        for name in self.APPS:
            src = self._source(name)
            self.assertIn('[class*="st-key-help_"]', src, name)
            self.assertIn('key = "help_" + hashlib.md5', src, name)

    def test_capture_binding_does_not_depend_on_visible_label_text(self):
        for name in self.APPS:
            src = self._source(name)
            self.assertIn('key.indexOf("cam_up_")', src, name)
            self.assertIn('getAttribute("aria-label")', src, name)
            self.assertNotIn('txt.includes("撮影")', src, name)


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class LoginPersistenceTest(_AppSmokeBase):
    """ブラウザの再読み込み（更新）でもログインが続くこと。

    ブラウザの JS（Cookie コンポーネント）は AppTest では動かないため、
    session_state の `_un_test_cookies` を Cookie の代わりに使う。
    実際のブラウザでは un_session が同じ内容を Cookie に読み書きする。
    """

    @staticmethod
    def _cookie(name: str, email: str, refresh_token: str) -> dict:
        from un_session import encode_session

        return {name: encode_session(email, refresh_token)}

    def test_un_reload_restores_login_without_showing_form(self):
        at = self.run_app(
            "un_cashflow.py",
            {"_un_test_cookies": self._cookie("un_login", MEMBER_EMAIL, VALID_REFRESH_TOKEN)},
        )
        self.assertEqual([], list(at.exception))
        self.assertIn("un-hero-score-value", _ui_text(at))
        self.assertNotIn("ラウンジへ入る", [b.label for b in at.button])

    def test_un_expired_cookie_falls_back_to_login_with_reason(self):
        cookies = self._cookie("un_login", MEMBER_EMAIL, "stale-refresh-token")
        at = self.run_app("un_cashflow.py", {"_un_test_cookies": cookies})
        self.assertEqual([], list(at.exception))
        self.assertIn("ラウンジへ入る", [b.label for b in at.button])
        self.assertIn("前回のログインの有効期限が切れました", _ui_text(at))
        # 使えない Cookie は消して、次回も無駄な待ちをしない
        self.assertNotIn("un_login", at.session_state["_un_test_cookies"])

    def test_un_login_is_remembered_for_next_visit(self):
        from un_session import decode_session

        at = self.run_app("un_cashflow.py", {"_un_test_cookies": {}})
        next(t for t in at.text_input if t.label == "メールアドレス").set_value(MEMBER_EMAIL)
        next(t for t in at.text_input if t.label == "パスワード").set_value(GOOD_PASSWORD)
        next(b for b in at.button if b.label == "ラウンジへ入る").click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("un-hero-score-value", _ui_text(at))
        saved = decode_session(at.session_state["_un_test_cookies"].get("un_login"))
        self.assertIsNotNone(saved)
        self.assertEqual(MEMBER_EMAIL, saved["email"])
        self.assertEqual(VALID_REFRESH_TOKEN, saved["refresh_token"])

        # その Cookie で「翌日の再読み込み」を再現する（ログイン画面を経ずに入れる）
        at2 = self.run_app(
            "un_cashflow.py",
            {"_un_test_cookies": dict(at.session_state["_un_test_cookies"])},
        )
        self.assertEqual([], list(at2.exception))
        self.assertIn("un-hero-score-value", _ui_text(at2))
        self.assertNotIn("ラウンジへ入る", [b.label for b in at2.button])

    def test_un_logout_forgets_the_cookie(self):
        at = self.run_app(
            "un_cashflow.py",
            {"_un_test_cookies": self._cookie("un_login", MEMBER_EMAIL, VALID_REFRESH_TOKEN)},
        )
        _open_un_section(at, "アカウント・設定")
        next(b for b in at.button if b.label == "ログアウト").click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("ラウンジへ入る", [b.label for b in at.button])
        self.assertNotIn("un_login", at.session_state["_un_test_cookies"])

    def test_un_relogin_after_logout_lands_on_main(self):
        # アカウント・設定からログアウト→再ログインすると、ログアウト前の
        # セクションが session_state に残って設定画面に着地していた。
        # ログイン成功時は必ずメイン画面に着地すること。
        at = self.run_app(
            "un_cashflow.py",
            {"_un_test_cookies": self._cookie("un_login", MEMBER_EMAIL, VALID_REFRESH_TOKEN)},
        )
        _open_un_section(at, "アカウント・設定")
        self.assertEqual("アカウント・設定", at.session_state["un_view"])
        next(b for b in at.button if b.label == "ログアウト").click().run()
        self.assertEqual([], list(at.exception))
        self.assertIn("ラウンジへ入る", [b.label for b in at.button])

        next(t for t in at.text_input if t.label == "メールアドレス").set_value(MEMBER_EMAIL)
        next(t for t in at.text_input if t.label == "パスワード").set_value(GOOD_PASSWORD)
        next(b for b in at.button if b.label == "ラウンジへ入る").click().run()

        self.assertEqual([], list(at.exception))
        self.assertEqual("メイン", at.session_state["un_view"])
        self.assertIn("un-hero-score-value", _ui_text(at))

    def test_pro_reload_restores_member_login(self):
        at = self.run_app(
            "kakutei_pro.py",
            {"_un_test_cookies": self._cookie("pro_login", MEMBER_EMAIL, VALID_REFRESH_TOKEN)},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("◆ Standard", text)
        self.assertIn("（運営付与枠・決済不要）", text)

    def test_pro_expired_cookie_defaults_entry_to_login(self):
        # ログイン Cookie はあるが失効していた人＝登録済みの人。
        # 入口は「ログイン」が既定で、登録フォームは出ない。
        cookies = self._cookie("pro_login", MEMBER_EMAIL, "stale-refresh-token")
        at = self.run_app("kakutei_pro.py", {"_un_test_cookies": cookies})
        self.assertEqual([], list(at.exception))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        self.assertEqual(
            ["メンバーログイン", "登録なしでまず体験する", "FREE 月30件まで 新規会員登録"],
            [b.label for b in at.button],
        )

    def test_pro_free_cookie_email_defaults_to_login_and_prefills(self):
        # 無料登録の記憶（FREE_COOKIE）が残っているブラウザでは、
        # 入口は「ログイン」が既定で、メールアドレスが最初から入っている。
        # （通常は pro_free_email の判定で入口自体を飛ばすが、入口が出る場合の既定）
        at = self.run_app("kakutei_pro.py", {"_pro_free_cookie_email": FREE_EMAIL})
        self.assertEqual([], list(at.exception))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        self.assertEqual(
            FREE_EMAIL, at.text_input(key="pro_gate_login_form_mail").value
        )

    def test_pro_free_email_alone_does_not_open_main(self):
        at = self.run_app("kakutei_pro.py", {"pro_free_email": FREE_EMAIL})
        self.assertEqual([], list(at.exception))
        self.assertEqual([], list(at.file_uploader))
        self.assertIn("pro_gate_login_form_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("pro_free_mail", [ti.key for ti in at.text_input])
        self.assertNotIn("ブラウザを更新・終了すると消えます", _ui_text(at))

def _jst_day(offset_days: int = 0) -> str:
    """日本時間の今日（offset 日ずらす）を YYYY-MM-DD で。"""
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=offset_days)).strftime(
        "%Y-%m-%d"
    )


def _jst_month(offset_months: int = 0) -> str:
    """日本時間の今月（offset ヶ月ずらす）を YYYY-MM で。"""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone(timedelta(hours=9)))
    month_index = now.year * 12 + (now.month - 1) + offset_months
    return f"{month_index // 12:04d}-{month_index % 12 + 1:02d}"


def _iso_in_days(days: float) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


PRO_URL = "https://reshitoru.onrender.com"


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class ProMonthlyFreeLimitTest(_AppSmokeBase):
    """無料お試しは「月（日本時間）30件」まで（2026-12-17 に 150件から変更）。月が変わればまた30件使える。

    以前の「1日10件」では月末にまとめて撮る人が初日に止まったため、
    同じ月間総量を月単位に変えた（2026-12-10 決定）。
    """

    def _free_state(self, count: int, month: str) -> dict:
        return {
            **CONFIRMED_FREE_PRO_SESSION,
            "pro_monthly_usage": {FREE_EMAIL: {"month": month, "count": count}},
        }

    def test_30_records_this_month_stops_upload(self):
        at = self.run_app("kakutei_pro.py", self._free_state(30, _jst_month()))
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("今月の使用 30/30 件（残り 0 件）", text)
        self.assertIn("今月のFREE（月30件）に達しました", text)
        # 上限に達した月は、撮影・選択の口を出さない
        self.assertEqual([], list(at.file_uploader))

    def test_ten_records_in_one_day_no_longer_stops_upload(self):
        # 1日に10件使っても、その日の上限では止まらない（月30件の枠で数える）
        at = self.run_app("kakutei_pro.py", self._free_state(10, _jst_month()))
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("今月の使用 10/30 件（残り 20 件）", text)
        self.assertNotIn("今月のFREE（月30件）に達しました", text)
        self.assertTrue(len(at.file_uploader) > 0)

    def test_previous_month_usage_resets_to_30(self):
        at = self.run_app("kakutei_pro.py", self._free_state(30, _jst_month(-1)))
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("今月の使用 0/30 件（残り 30 件）", text)
        self.assertNotIn("今月のFREE（月30件）に達しました", text)
        self.assertTrue(len(at.file_uploader) > 0)

    def test_members_are_not_limited(self):
        state = self._free_state(30, _jst_month())
        state.update(
            {
                "un_sync_email": FREE_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_membership_kind": "stripe",
                "pro_plan_label": "レシー撮る Standard有効中（月額プラン・月1,000件まで）",
            }
        )
        at = self.run_app("kakutei_pro.py", state)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("（月額プラン・月1,000件まで）", text)
        self.assertNotIn("今月のFREE（月30件）に達しました", text)
        self.assertTrue(len(at.file_uploader) > 0)


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class ProStatusZoneTest(_AppSmokeBase):
    """メイン画面の3段フロー: 撮影ブロック → 状態ゾーン → 出力ボタン。

    テスト環境には GEMINI_API_KEY が無いので読み取りは必ず失敗する。
    その失敗が赤いエラーボックスや例外原文ではなく、状態ゾーンの
    状態として出て、再試行ボタンつきで残ることを見る。
    """

    FREE_USER = dict(CONFIRMED_FREE_PRO_SESSION)

    def test_failed_upload_lands_in_status_zone_with_retry(self):
        at = self.run_app("kakutei_pro.py", dict(self.FREE_USER))
        self.assertEqual([], list(at.exception))
        # 1段目: 「撮影」と「画像・PDFを選択」の両方の入口がある
        labels = [u.label for u in at.file_uploader]
        self.assertIn("撮影", labels)
        self.assertIn("画像・PDFを選択", labels)
        # 3段目: 出力ボタンがある
        self.assertIn("出力", [b.label for b in at.button])

        picker = next(u for u in at.file_uploader if u.label == "画像・PDFを選択")
        picker.set_value(
            [("receipt.jpg", b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg")]
        ).run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # 2段目: 状態ゾーンに失敗が残り、ここから再試行できる
        self.assertIn("読み取れなかったものがあります", text)
        self.assertIn("対象：receipt.jpg", text)
        self.assertIn("もう一度読み取る", [b.label for b in at.button])
        self.assertEqual(1, len(at.session_state["ocr_failed"]))
        # 例外原文は画面に出ないし、赤いエラーボックスも使わない
        self.assertNotIn("GEMINI_API_KEY", text)
        self.assertEqual([], list(at.error))

    def test_step_badges_and_usage_bar(self):
        # 段階番号は円形バッジ（数字はボタンの外）、無料枠は使用量バーつき
        at = self.run_app("kakutei_pro.py", dict(self.FREE_USER))
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertEqual(3, text.count('class="pro-step-num"'))
        self.assertIn('class="pro-usage-bar"', text)
        self.assertNotIn("3 出力", [b.label for b in at.button])
        # 状態カードは下部の余白を吸収するよう、画面高さに応じた
        # 最小高さを持ち、内容を上下へ分散させる（固定高さにはしない）。
        # CSS は画面テキストに含まれないのでソースで確認する。
        source = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
        self.assertIn("--pro-status-min-h: clamp(208px, 27dvh, 248px)", source)
        self.assertIn("justify-content: space-between", source)
        # メイン画面上部：ロゴ〜STANDARD バー〜①撮影の間隔を少し空ける
        self.assertIn('class="pro-status pro-status-main"', text)
        self.assertIn("pro-step-label-first", text)
        self.assertIn(".pro-status-main {\n        margin-top: 14px;", source)
        self.assertIn(".pro-step-label-first {\n        margin-top: 1.4rem;", source)

        # 有料会員も月1,000件上限の使用量バーを出す（n/1,000）
        state = dict(self.FREE_USER)
        state.update(
            {
                "un_sync_email": FREE_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_membership_kind": "stripe",
                "pro_plan_label": "レシー撮る Standard有効中（月額プラン・月1,000件まで）",
            }
        )
        at = self.run_app("kakutei_pro.py", state)
        self.assertEqual([], list(at.exception))
        member_text = _ui_text(at)
        self.assertIn('class="pro-usage-bar"', member_text)
        self.assertIn("/ 1,000 件", member_text)
        self.assertNotIn("枚数無制限", member_text)


class ProReferralTest(_AppSmokeBase):
    """友達紹介（レシー撮る）：招待リンクの共有と、最初のレシート登録での確定。"""

    LOGGED_IN = {
        "pro_free_email": FREE_EMAIL,
        "un_sync_email": FREE_EMAIL,
        "un_access_token": "test-access-token",
    }

    def test_invite_link_and_share_buttons_are_shown(self):
        at = self.run_app(
            "kakutei_pro.py",
            dict(self.LOGGED_IN),
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
            },
        )
        self.assertEqual([], list(at.exception))
        # 紹介はメインに出さず、メニューの「友達紹介」セクションで見る
        self.assertNotIn(
            "友達紹介で 互いに1ヶ月無料", [e.label for e in at.expander]
        )
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "友達紹介").click().run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("友達紹介で 互いに1ヶ月無料", [e.label for e in at.expander])
        self.assertIn(f"{PRO_URL}/?ref=K7QM2345", text)
        self.assertIn("LINE", [b.label for b in at.link_button])
        self.assertIn("メール", [b.label for b in at.link_button])
        self.assertIn("招待1人ごとに1ヶ月ずつ延びて、最大3ヶ月（90日）まで", text)
        self.assertIn("まだ特典は始まっていません", text)
        self.assertIn("最初のレシートを登録すると", text)

    def test_top_invite_button_toggles_panel(self):
        """画面上部の「招待」ボタンで、紹介パネルがその場で開閉する。"""
        at = self.run_app(
            "kakutei_pro.py",
            dict(self.LOGGED_IN),
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
            },
        )
        self.assertEqual([], list(at.exception))
        invite = [b for b in at.button if b.label == "招待"]
        self.assertEqual(1, len(invite))
        link = f"{PRO_URL}/?ref=K7QM2345"
        # 閉じている間はメインに紹介を出さない（リンクは0）
        self.assertEqual(0, _ui_text(at).count(link))
        invite[0].click().run()
        self.assertEqual([], list(at.exception))
        # 開くと上部に紹介セクションが出る（リンクが1つになる）
        self.assertEqual(1, _ui_text(at).count(link))
        self.assertIn("友達紹介で 互いに1ヶ月無料", [e.label for e in at.expander])
        # もう一度押すと閉じる
        [b for b in at.button if b.label == "招待"][0].click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(0, _ui_text(at).count(link))

    def test_ref_link_pending_until_first_receipt_then_confirms(self):
        """受付だけでは特典は付かず、最初のレシート登録で両方に Standard 1ヶ月。"""
        trial_end = _iso_in_days(30)
        record = {
            "日付": "2026-12-01",
            "取引先・店名": "文具店",
            "勘定科目": "消耗品費",
            "税込金額": 1200,
            "税率(%)": "",
            "消費税額": "",
            "インボイス番号": "",
            "支払方法": "",
            "摘要・品目": "",
            "画像ファイル名": "",
        }
        at = self.run_app(
            "kakutei_pro.py",
            {**self.LOGGED_IN, "records": [record]},
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "pending",
            },
            referral_claim={
                "ok": True,
                "reason": "pending",
                "inviter_email": "inviter@example.com",
            },
            referral_confirm={
                "ok": True,
                "reason": "confirmed",
                "inviter_email": "inviter@example.com",
                "trial_ends_at": trial_end,
                "inviter_trial_ends_at": trial_end,
                "invite_count": 1,
                "pending_rewards": [],
            },
            referral_status_after_confirm={
                "code": "K7QM2345",
                "trial_ends_at": trial_end,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "confirmed",
            },
            query_params={"ref": "K7QM2345"},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        # 招待コードはアプリ指定つきで1回だけ受け付ける
        self.assertEqual(
            [{"p_code": "K7QM2345", "p_app": "reshitoru"}], _STATE["claims"]
        )
        # 最初のレシート登録済みなので、その場で確定する
        self.assertEqual(1, len(_STATE["confirms"]))
        self.assertEqual("reshitoru", _STATE["confirms"][0]["p_app"])
        self.assertIn("友達紹介の特典が確定しました", text)
        # 特典期間中は Standard 扱い（月1,000件まで・バッジも Standard）
        self.assertTrue(at.session_state["is_pro"])
        self.assertIn("◆ Standard", text)
        self.assertIn("無料期間（友達紹介）残り", text)
        self.assertNotIn("UN Member", text)

    def test_ref_link_stays_pending_without_receipt(self):
        """レシート未登録なら受付のまま。特典も Standard 扱いも付かない。"""
        at = self.run_app(
            "kakutei_pro.py",
            dict(self.LOGGED_IN),
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "pending",
            },
            referral_claim={
                "ok": True,
                "reason": "pending",
                "inviter_email": "inviter@example.com",
            },
            query_params={"ref": "K7QM2345"},
            tx_rows=[],
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertEqual([], _STATE["confirms"])
        self.assertFalse(at.session_state["is_pro"])
        self.assertIn("最初のレシートを登録すると", text)
        self.assertIn("◆ FREE", text)

    def test_self_referral_is_rejected(self):
        at = self.run_app(
            "kakutei_pro.py",
            dict(self.LOGGED_IN),
            referral_status={"code": "K7QM2345", "trial_ends_at": None, "invite_count": 0},
            referral_claim={"ok": False, "reason": "self_referral"},
            query_params={"ref": "K7QM2345"},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("自分の招待リンクは使えません", text)
        self.assertFalse(at.session_state["is_pro"])

    def test_invite_is_remembered_across_email_confirmation(self):
        """確認メールをはさんで翌日にログインしても、Cookie の招待コードを受け付ける。"""
        from un_session import encode_session, encode_text

        at = self.run_app(
            "kakutei_pro.py",
            {
                "_un_test_cookies": {
                    "pro_login": encode_session(FREE_EMAIL, VALID_REFRESH_TOKEN),
                    "pro_ref": encode_text("K7QM2345"),
                }
            },
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "pending",
            },
            referral_claim={
                "ok": True,
                "reason": "pending",
                "inviter_email": "inviter@example.com",
            },
            tx_rows=[],
        )
        self.assertEqual([], list(at.exception))
        self.assertEqual(
            [{"p_code": "K7QM2345", "p_app": "reshitoru"}], _STATE["claims"]
        )
        # レシート未登録なので、まだ特典は付かない
        self.assertEqual([], _STATE["confirms"])
        self.assertFalse(at.session_state["is_pro"])
        self.assertIn("最初のレシートを登録すると", _ui_text(at))

    def test_missing_sql_falls_back_to_preparing_note(self):
        at = self.run_app("kakutei_pro.py", dict(self.LOGGED_IN))
        self.assertEqual([], list(at.exception))
        # 準備中の注記も「友達紹介」セクションの中で見る
        next(b for b in at.button if b.label == "メニュー").click().run()
        next(b for b in at.button if b.label == "友達紹介").click().run()
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("友達紹介で 互いに1ヶ月無料", [e.label for e in at.expander])
        self.assertIn("友達紹介の特典は、ただいま準備中です", text)
        self.assertFalse(at.session_state["is_pro"])


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class UnReferralTrialTest(_AppSmokeBase):
    """友達紹介（UN）：特典期間中は会員と同じ機能が使え、リンクは UN の URL。"""

    def test_trial_member_gets_full_access_and_invite_card(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": FREE_EMAIL, "access_token": "test-access-token"},
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": _iso_in_days(30),
                "invite_count": 1,
            },
        )
        self.assertEqual([], list(at.exception))
        self.assertIn("un-hero-score-value", _ui_text(at))
        # 友達紹介はドロワーの独立行から「アカウント・設定」の中へ移った（#45）
        _open_un_section(at, "アカウント・設定")
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("無料体験中：残り", text)
        self.assertIn("友達紹介で 互いに1ヶ月無料", text)
        self.assertIn("https://un-cashflow.onrender.com/?ref=K7QM2345", text)
        self.assertIn("お支払い方法の登録", text)
        # 無料プレビューの案内は出さない（会員と同じ画面）
        self.assertNotIn("UN メンバーシップ限定機能", text)

    def test_top_invite_button_toggles_panel(self):
        """画面上部の「招待」ボタンで、紹介パネルがその場で開閉する。"""
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
            },
        )
        self.assertEqual([], list(at.exception))
        invite = [b for b in at.button if b.label == "招待"]
        self.assertEqual(1, len(invite))
        link = "https://un-cashflow.onrender.com/?ref=K7QM2345"
        # 閉じている間はメインに紹介カードは出ない（友達紹介セクションの中だけ）
        self.assertEqual(0, _ui_text(at).count(link))
        invite[0].click().run()
        self.assertEqual([], list(at.exception))
        # 開くと上部バーの下に紹介カードが出る
        self.assertEqual(1, _ui_text(at).count(link))
        self.assertIn("友達紹介で 互いに1ヶ月無料", _ui_text(at))
        # もう一度押すと閉じる
        [b for b in at.button if b.label == "招待"][0].click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(0, _ui_text(at).count(link))

    def test_pending_until_payment_registered(self):
        """お支払い方法の登録が済むまでは受付のまま。特典は確定しない。"""
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": FREE_EMAIL, "access_token": "test-access-token"},
            referral_status={
                "code": "K7QM2345",
                "trial_ends_at": None,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "pending",
            },
            referral_claim={
                "ok": True,
                "reason": "pending",
                "inviter_email": "inviter@example.com",
            },
            query_params={"ref": "K7QM2345"},
        )
        self.assertEqual([], list(at.exception))
        self.assertEqual(
            [{"p_code": "K7QM2345", "p_app": "un"}], _STATE["claims"]
        )
        self.assertEqual([], _STATE["confirms"])
        # 友達紹介はドロワーの独立行から「アカウント・設定」の中へ移った（#45）
        _open_un_section(at, "アカウント・設定")
        self.assertIn("お支払い方法の登録で", _ui_text(at))


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class UnBStageSmokeTest(_AppSmokeBase):
    """B段階: 日次の目安カードと、新規ユーザーだけに出る数字オンボーディング。"""

    FRESH_ROW = {
        "opening_balance": 500000,
        "tax_reserve_rate": 20,
        "un_balance": 0,
        "current_stage": "Stage 1：整頓のはじまり",
        "monthly_fixed_income": 0,
        "fixed_items": [],
    }

    def test_daily_card_shows_for_member(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": MEMBER_EMAIL, "access_token": "test-access-token"},
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("今日使っていいお金", text)
        self.assertIn("月末までの残り", text)
        # 既存ユーザー（固定収支あり）には初期設定は出ない
        self.assertNotIn("はじめの設定（3つだけ）", text)

    def test_fresh_user_sees_onboarding_step1(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": "fresh@example.com", "access_token": "test-access-token"},
            user_row=dict(self.FRESH_ROW),
            tx_rows=[],
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("はじめの設定（3つだけ）", text)
        self.assertIn("ステップ 1/3：毎月の固定収入", text)
        self.assertIn("あとで設定する", [b.label for b in at.button])

    def test_fresh_user_can_skip_onboarding(self):
        at = self.run_app(
            "un_cashflow.py",
            {"user_email": "fresh@example.com", "access_token": "test-access-token"},
            user_row=dict(self.FRESH_ROW),
            tx_rows=[],
        )
        self.assertEqual([], list(at.exception))
        skip = [b for b in at.button if b.label == "あとで設定する"][0]
        skip.click().run()
        self.assertEqual([], list(at.exception))
        self.assertTrue(at.session_state["_un_onboarding_done"])
        self.assertNotIn("はじめの設定（3つだけ）", _ui_text(at))


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class EmailConfirmationGateTest(_AppSmokeBase):
    """メール確認前は、両アプリともメインUI・紹介受付へ進ませない。"""

    def assert_pending_screen(self, at):
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("メール確認をお願いします", text)
        self.assertIn("確認メールを再送する", [b.label for b in at.button])
        self.assertEqual([], list(at.file_uploader))
        return text

    def test_pro_already_registered_success_response_explains_no_mail(self):
        at = self.run_app("kakutei_pro.py", {})
        _STATE["signup_mode"] = "already_registered_success"
        _open_pro_signup(at)
        at.text_input(key="pro_free_mail").set_value("existing@example.com")
        at.text_input(key="pro_free_pw").set_value("secret123")
        at.checkbox(key="pro_free_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("確認メールを送信しました", text)
        self.assertIn("既に登録済みの場合はメールは届きません", text)
        self.assertIn("ログインをお試しください", text)
        self.assertNotIn("出力", [b.label for b in at.button])

    def test_pro_unconfirmed_login_shows_guidance_and_resend(self):
        at = self.run_app("kakutei_pro.py", {})
        _STATE["login_error"] = "Email not confirmed"
        at.text_input(key="pro_gate_login_form_mail").set_value("new@example.com")
        at.text_input(key="pro_gate_login_form_pw").set_value("secret123")
        next(b for b in at.button if b.label == "メンバーログイン").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("メール確認が完了していません", text)
        self.assertNotIn("Email not confirmed", text)
        next(b for b in at.button if b.label == "確認メールを再送する").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(1, len(_STATE["resends"]))
        self.assertEqual("new@example.com", _STATE["resends"][0]["payload"]["email"])

    def test_pro_unconfirmed_session_is_blocked_before_referral(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "un_sync_email": FREE_EMAIL,
                "un_access_token": "test-access-token",
                "pro_email_confirmed": False,
                "_pro_email_confirmation_checked_token": "test-access-token",
            },
            referral_claim={"ok": True, "reason": "pending"},
            query_params={"ref": "K7QM2345"},
        )
        text = self.assert_pending_screen(at)
        self.assertIn("メール確認が完了していません", text)
        self.assertEqual([], _STATE["claims"])
        self.assertEqual([], _STATE["confirms"])

    def test_un_signup_waits_for_confirmation(self):
        at = self.run_app("un_cashflow.py", {})
        _open_un_signup(at)
        at.text_input(key="su_email").set_value("new-un@example.com")
        at.text_input(key="su_pw").set_value("secret123")
        at.text_input(key="su_pw2").set_value("secret123")
        at.checkbox(key="su_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("確認メールを送信しました", text)
        self.assertIn("既に登録済みの場合はメールは届きません", text)
        self.assertNotIn("ラウンジへ入る", [b.label for b in at.button])
        self.assertNotIn("仮登録", text)

    def test_un_signup_after_verified_link_still_waits_for_confirmation(self):
        at = self.run_app(
            "un_cashflow.py", {}, query_params={"verified": "1"}
        )
        _open_un_signup(at)
        at.text_input(key="su_email").set_value("again-un@example.com")
        at.text_input(key="su_pw").set_value("secret123")
        at.text_input(key="su_pw2").set_value("secret123")
        at.checkbox(key="su_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("確認メールを送信しました", text)
        self.assertNotIn("送信中…", [b.label for b in at.button])
        self.assertNotIn("_un_signup_submitting_at", at.session_state)

    def test_un_already_registered_success_response_explains_no_mail(self):
        at = self.run_app("un_cashflow.py", {})
        _STATE["signup_mode"] = "already_registered_success"
        _open_un_signup(at)
        at.text_input(key="su_email").set_value("existing@example.com")
        at.text_input(key="su_pw").set_value("secret123")
        at.text_input(key="su_pw2").set_value("secret123")
        at.checkbox(key="su_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("既に登録済みの場合はメールは届きません", text)
        self.assertIn("ログインをお試しください", text)

    def test_un_unconfirmed_login_shows_guidance_and_resend(self):
        at = self.run_app("un_cashflow.py", {})
        _STATE["login_error"] = "Email not confirmed"
        at.text_input(key="un_login_email").set_value("new@example.com")
        at.text_input(key="un_login_pw").set_value("secret123")
        next(b for b in at.button if b.label == "ラウンジへ入る").click().run()
        text = self.assert_pending_screen(at)
        self.assertIn("メール確認が完了していません", text)
        self.assertNotIn("Email not confirmed", text)
        next(b for b in at.button if b.label == "確認メールを再送する").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(1, len(_STATE["resends"]))

    def test_un_unconfirmed_session_is_blocked_before_referral(self):
        at = self.run_app(
            "un_cashflow.py",
            {
                "user_email": FREE_EMAIL,
                "access_token": "test-access-token",
                "un_email_confirmed": False,
                "_un_email_confirmation_checked_token": "test-access-token",
            },
            referral_claim={"ok": True, "reason": "pending"},
            query_params={"ref": "K7QM2345"},
        )
        text = self.assert_pending_screen(at)
        self.assertIn("メール確認が完了していません", text)
        self.assertEqual([], _STATE["claims"])
        self.assertEqual([], _STATE["confirms"])

    def test_un_referral_code_survives_signup_confirmation(self):
        at = self.run_app(
            "un_cashflow.py",
            {},
            referral_status={
                "code": "ABCD2345",
                "trial_ends_at": None,
                "invite_count": 0,
                "invited_by": "inviter@example.com",
                "claim_status": "pending",
            },
            referral_claim={
                "ok": True,
                "reason": "pending",
                "inviter_email": "inviter@example.com",
            },
            query_params={"ref": "K7QM2345"},
        )
        _open_un_signup(at)
        at.text_input(key="su_email").set_value("invited@example.com")
        at.text_input(key="su_pw").set_value("secret123")
        at.text_input(key="su_pw2").set_value("secret123")
        at.checkbox(key="su_terms_agreed").set_value(True)
        next(b for b in at.button if b.label == "確認メールを送る").click().run()
        self.assert_pending_screen(at)
        self.assertEqual([], _STATE["claims"])
        self.assertEqual("K7QM2345", at.session_state["referral_code"])

        # 確認リンクを開いたあとのログインで、招待を受け付ける
        next(b for b in at.button if b.label == "ログイン画面へ戻る").click().run()
        at.text_input(key="un_login_email").set_value("invited@example.com")
        at.text_input(key="un_login_pw").set_value(GOOD_PASSWORD)
        next(b for b in at.button if b.label == "ラウンジへ入る").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(
            [{"p_code": "K7QM2345", "p_app": "un"}], _STATE["claims"]
        )
        # 支払い方法の登録前なので、特典はまだ確定しない
        self.assertEqual([], _STATE["confirms"])


if __name__ == "__main__":
    unittest.main()


class ProJournalZipTest(_AppSmokeBase):
    """会計ソフト用CSVも「画像同梱」に従う（2026-12-22 ONLEE）。

    オン：会計ソフト用CSV＋receipts/ の画像を1つの ZIP。オフ：CSV 1つ。
    freee・マネーフォワード・弥生、画像あり・なし、0件・1件・複数件で
    実際の出力画面を動かし、出来たファイルを開いて中身を確かめる。
    """

    FORMATS = ("freee", "mf", "yayoi")

    @staticmethod
    def _rec(day, store, amount, image=""):
        return {
            "日付": f"2026-12-{day:02d}", "取引先・店名": store, "勘定科目": "消耗品費",
            "税込金額": amount, "税率(%)": "10", "消費税額": "", "インボイス番号": "",
            "支払方法": "現金", "摘要・品目": "", "画像ファイル名": image,
        }

    def _export(self, records, keep_images, saved_images, fmt):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "records": copy.deepcopy(records),
                **CONFIRMED_FREE_PRO_SESSION,
                "keep_images": keep_images,
                "saved_images": dict(saved_images),
            },
        )
        self.assertEqual([], list(at.exception))
        next(b for b in at.button if b.label == "出力").click().run()
        self.assertEqual([], list(at.exception))
        if fmt != at.session_state["journal_csv_format"]:
            at.radio(key="journal_csv_format").set_value(fmt).run()
            self.assertEqual([], list(at.exception))
        return at, at.session_state["_journal_export_cache"]

    def _check(self, records, keep_images, saved_images, fmt, want_zip, want_images):
        from un_receipt import build_journal_csv, JOURNAL_CSV_FORMATS
        at, exp = self._export(records, keep_images, saved_images, fmt)
        suffix = JOURNAL_CSV_FORMATS[fmt][1]
        expected_csv = build_journal_csv(copy.deepcopy(records), fmt)
        self.assertEqual(want_zip, exp["is_zip"])
        if want_zip:
            self.assertEqual("application/zip", exp["mime"])
            self.assertTrue(exp["name"].startswith(f"shiwake_{suffix}_") and exp["name"].endswith(".zip"))
            self.assertEqual("会計ソフト用CSV（ZIP）を共有・保存", exp["label"])
            with zipfile.ZipFile(io.BytesIO(exp["bytes"])) as zf:
                names = zf.namelist()
                csvs = [n for n in names if n.endswith(".csv")]
                self.assertEqual(1, len(csvs), names)
                self.assertTrue(csvs[0].startswith(f"shiwake_{suffix}_"))
                self.assertEqual(expected_csv, zf.read(csvs[0]))
                imgs = sorted(n[len("receipts/"):] for n in names if n.startswith("receipts/"))
                self.assertEqual(sorted(want_images), imgs)
                for n in imgs:
                    self.assertEqual(saved_images[n], zf.read("receipts/" + n))
                self.assertEqual(1 + len(want_images), len(names))
        else:
            self.assertEqual("text/csv", exp["mime"])
            self.assertTrue(exp["name"].startswith(f"shiwake_{suffix}_") and exp["name"].endswith(".csv"))
            self.assertEqual("会計ソフト用CSVを共有・保存", exp["label"])
            self.assertEqual(expected_csv, exp["bytes"])
        # 行の数と列の数（freee・MF は見出し1行、弥生は見出しなし25項目）
        text = expected_csv.decode("cp932")
        rows = [r for r in csv.reader(io.StringIO(text)) if r]
        n = len(records)
        if fmt == "yayoi":
            self.assertEqual(n, len(rows))
            self.assertTrue(all(len(r) == 25 for r in rows))
        else:
            self.assertEqual(n + 1, len(rows))
            self.assertTrue(all(len(r) == len(rows[0]) for r in rows))
        if fmt == "freee":
            self.assertEqual("[表題行]", rows[0][0])
            self.assertTrue(all(r[0] == "[明細行]" for r in rows[1:]))
        # 明細の ZIP（上のボタン）は今までどおり
        if want_zip:
            self.assertTrue(at.session_state["zip_bytes"])
        return exp

    # --- PDF は画像同梱の対象外（2026-12-22 ONLEE） ---------------------

    @staticmethod
    def _load_pro_functions(*names):
        """kakutei_pro.py から関数だけを取り出して、偽の画面状態で動かす。"""
        import ast
        import types
        import un_common
        import un_receipt
        src = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        assert len(nodes) == len(names), [n.name for n in nodes]
        ns = {}
        ns.update(vars(un_common))
        ns.update(vars(un_receipt))
        state = {}
        calls = {"monthly": 0}
        ns.update({
            "st": types.SimpleNamespace(session_state=state),
            "datetime": __import__("datetime").datetime,
            "timezone": __import__("datetime").timezone,
            "remember_monthly_use": lambda n: calls.__setitem__("monthly", calls["monthly"] + n),
            "maybe_confirm_referral": lambda: None,
        })
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "kakutei_pro.py", "exec"), ns)
        return ns, state, calls

    def _register(self, keep_images, preps):
        ns, state, calls = self._load_pro_functions("_register_prepared", "_is_pdf_name")
        state.update({
            "records": [], "processed_hashes": set(), "saved_images": {},
            "keep_images": keep_images, "export_dirty": False,
        })
        rows = []
        for i, (ext, payload) in enumerate(preps, start=1):
            parsed = {"date": f"2026-12-{i:02d}", "store": f"店{i}", "amount": 100 * i}
            prep = {"ext": ext, "payload_bytes": payload, "digest": f"d{i}"}
            rows.append(ns["_register_prepared"](prep, parsed))
        return state, rows, calls

    def test_pdf_receipt_is_registered_but_not_bundled(self):
        state, rows, calls = self._register(True, [("pdf", b"%PDF-1.4 a"), ("jpg", b"\xff\xd8jpg")])
        self.assertEqual(2, len(state["records"]))
        self.assertEqual(2, calls["monthly"])
        self.assertEqual("", state["records"][0]["画像ファイル名"])
        self.assertTrue(state["records"][1]["画像ファイル名"].endswith("_002.jpg"))
        self.assertEqual([state["records"][1]["画像ファイル名"]], list(state["saved_images"]))
        self.assertFalse(any(n.endswith(".pdf") for n in state["saved_images"]))

    def test_pdf_only_with_bundle_on_saves_no_image(self):
        state, rows, _calls = self._register(True, [("pdf", b"%PDF a"), ("pdf", b"%PDF b")])
        self.assertEqual(2, len(state["records"]))
        self.assertEqual({}, state["saved_images"])
        self.assertTrue(all(r["画像ファイル名"] == "" for r in state["records"]))

    def test_photos_still_bundled_heic_png_jpg(self):
        state, _rows, _calls = self._register(
            True, [("jpg", b"j"), ("png", b"p"), ("heic", b"h")]
        )
        self.assertEqual(3, len(state["saved_images"]))
        self.assertEqual(
            ["jpg", "png", "heic"],
            [r["画像ファイル名"].rsplit(".", 1)[1] for r in state["records"]],
        )

    def test_bundle_off_saves_nothing_for_pdf_or_photo(self):
        state, _rows, _calls = self._register(False, [("pdf", b"%PDF"), ("jpg", b"j")])
        self.assertEqual({}, state["saved_images"])
        self.assertTrue(all(r["画像ファイル名"] == "" for r in state["records"]))

    def test_old_pdf_entry_is_left_out_of_both_zips(self):
        # 以前の画面状態に PDF が残っていても、どちらの ZIP にも入れない
        recs = [self._rec(1, "PDF店", "1000", "20261201_001.pdf"),
                self._rec(2, "写真店", "2000", "20261202_002.jpg")]
        imgs = {"20261201_001.pdf": b"%PDF-1.4", "20261202_002.jpg": b"\xff\xd8jpg"}
        for fmt in self.FORMATS:
            with self.subTest(fmt=fmt):
                at = self._check(recs, True, imgs, fmt, True, ["20261202_002.jpg"])
        at, _exp = self._export(recs, True, imgs, "freee")
        with zipfile.ZipFile(io.BytesIO(at.session_state["zip_bytes"])) as zf:
            names = zf.namelist()
        self.assertIn("receipts/20261202_002.jpg", names)
        self.assertFalse(any(n.endswith(".pdf") for n in names), names)

    def test_old_pdf_only_gives_plain_csv(self):
        recs = [self._rec(1, "PDF店", "1000", "20261201_001.pdf")]
        imgs = {"20261201_001.pdf": b"%PDF-1.4"}
        for fmt in self.FORMATS:
            with self.subTest(fmt=fmt):
                self._check(recs, True, imgs, fmt, False, [])
        at, _exp = self._export(recs, True, imgs, "mf")
        self.assertFalse(at.session_state["zip_bytes"])

    def test_pdf_note_is_shown_next_to_bundle_toggle(self):
        at = self.run_app("kakutei_pro.py", {**CONFIRMED_FREE_PRO_SESSION})
        self.assertEqual([], list(at.exception))
        toggles = [t for t in at.toggle if t.label.startswith("画像もZIPに同梱する")]
        if not toggles:
            self.skipTest("画像同梱の切り替えはこの画面に出ていない")
        self.assertIn("PDFで選んだレシートはZIPに入りません", toggles[0].help)
        self.assertTrue(any("PDFで選んだレシートは画像同梱の対象外です" in c.value for c in at.caption))

    def test_trial_zip_leaves_out_pdf(self):
        ns, _state, _calls = self._load_pro_functions(
            "_guest_trial_exports", "_guest_trial_file", "_guest_image_name"
        )
        ns.update({"io": io, "csv": csv, "zipfile": zipfile, "base64": __import__("base64"),
                   "_file_stamp": lambda: "20261222_1934"})
        rec = self._rec(3, "体験店", "500")
        pdf_row = {"record": dict(rec), "image": {"bytes": b"%PDF", "ext": "pdf", "mime": "application/pdf"}}
        jpg_row = {"record": dict(rec), "image": {"bytes": b"\xff\xd8", "ext": "jpg", "mime": "image/jpeg"}}
        only_pdf = ns["_guest_trial_exports"]([pdf_row])
        self.assertNotIn("zip", only_pdf)
        mixed = ns["_guest_trial_exports"]([pdf_row, jpg_row])
        data = __import__("base64").b64decode(mixed["zip"]["b64"])
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            imgs = [n for n in zf.namelist() if n.startswith("receipts/")]
        self.assertEqual(["receipts/20261203_002.jpg"], imgs)

    def test_on_one_receipt_with_photo_each_format(self):
        recs = [self._rec(1, "文具店", 1200, "20261201_001.jpg")]
        imgs = {"20261201_001.jpg": b"img-1"}
        for fmt in self.FORMATS:  # 3回
            with self.subTest(fmt=fmt):
                self._check(recs, True, imgs, fmt, True, ["20261201_001.jpg"])

    def test_off_gives_single_csv_each_format(self):
        recs = [self._rec(1, "文具店", 1200, "")]
        for fmt in self.FORMATS:  # 3回
            with self.subTest(fmt=fmt):
                self._check(recs, False, {}, fmt, False, [])

    def test_on_many_receipts_mixed_photos(self):
        recs = [
            self._rec(1, "文具店", 1200, "20261201_001.jpg"),
            self._rec(2, "タクシー", 3000, ""),
            self._rec(3, "カフェ", 680, "20261203_003.png"),
            self._rec(4, "書店", 2420, "20261204_004.jpg"),
            self._rec(5, "駐車場", 500, ""),
        ]
        imgs = {
            "20261201_001.jpg": b"img-1",
            "20261203_003.png": b"img-3",
            "20261204_004.jpg": b"img-4",
        }
        for fmt in self.FORMATS:  # 3回
            with self.subTest(fmt=fmt):
                self._check(recs, True, imgs, fmt, True,
                            ["20261201_001.jpg", "20261203_003.png", "20261204_004.jpg"])

    def test_on_but_no_photos_gives_csv(self):
        recs = [self._rec(1, "文具店", 1200, ""), self._rec(2, "タクシー", 3000, "")]
        self._check(recs, True, {}, "freee", False, [])

    def test_photo_of_deleted_row_is_left_out(self):
        recs = [self._rec(1, "文具店", 1200, "20261201_001.jpg")]
        imgs = {"20261201_001.jpg": b"img-1", "20261202_002.jpg": b"old"}
        self._check(recs, True, imgs, "mf", True, ["20261201_001.jpg"])

    def test_off_many_receipts_yayoi(self):
        recs = [self._rec(d, f"店{d}", 100 * d) for d in range(1, 8)]
        self._check(recs, False, {}, "yayoi", False, [])

    def test_switching_format_rebuilds(self):
        recs = [self._rec(1, "文具店", 1200, "20261201_001.jpg")]
        imgs = {"20261201_001.jpg": b"img-1"}
        at, exp = self._export(recs, True, imgs, "freee")
        self.assertTrue(exp["name"].startswith("shiwake_freee_"))
        at.radio(key="journal_csv_format").set_value("yayoi").run()
        self.assertEqual([], list(at.exception))
        exp2 = at.session_state["_journal_export_cache"]
        self.assertTrue(exp2["name"].startswith("shiwake_yayoi_") and exp2["is_zip"])

    def test_zero_receipts(self):
        at = self.run_app(
            "kakutei_pro.py",
            {"records": [], **CONFIRMED_FREE_PRO_SESSION, "keep_images": True,
             "saved_images": {"20261202_002.jpg": b"old"}},
        )
        self.assertEqual([], list(at.exception))
        export = [b for b in at.button if b.label == "出力"]
        if export:
            export[0].click().run()
            self.assertEqual([], list(at.exception))
        exp = at.session_state["_journal_export_cache"] if "_journal_export_cache" in at.session_state else None
        if exp is not None:
            # 明細が0件なら、残っていた画像は入れず CSV 1つ
            self.assertFalse(exp["is_zip"])


class ProRowPickerTest(_AppSmokeBase):
    """勘定科目・支払方法・税率は、行の鉛筆で開く欄のボタンで選ぶ（2026-12-28）。"""

    ROWS = [
        {
            "日付": "2026-12-01", "取引先・店名": "コンビニ", "勘定科目": "消耗品費",
            "税込金額": amount, "税率(%)": rate, "消費税額": tax,
            "インボイス番号": "", "支払方法": "", "摘要・品目": memo,
            "画像ファイル名": "", "_row_hash": row_hash,
        }
        for amount, rate, tax, memo, row_hash in (
            (813, 8, 60, "8%対象", "hash-a"),
            (3, 10, 0, "10%対象", "hash-b"),
        )
    ]

    def _run(self, extra=None):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "records": copy.deepcopy(self.ROWS),
                "pro_section": "export",
                **CONFIRMED_FREE_PRO_SESSION,
                **(extra or {}),
            },
        )
        self.assertEqual([], list(at.exception))
        return at

    def _pick(self, at, key, value):
        at.button_group(key=key).set_value(value).run()
        self.assertEqual([], list(at.exception))

    def _done_buttons(self, at):
        return [b for b in at.button if b.label == "完了"]

    def test_box_is_hidden_until_a_row_is_opened(self):
        at = self._run()
        self.assertEqual([], list(at.button_group))
        self.assertEqual([], self._done_buttons(at))

    def test_done_closes_the_box(self):
        at = self._run({"pick_open": True, "pick_row": 1})
        self.assertIn("pick_recent", [g.key for g in at.button_group])
        self.assertIn("2行目の勘定科目・支払方法・税率", _ui_text(at))
        self._done_buttons(at)[0].click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual([], list(at.button_group))
        self.assertFalse(at.session_state["pick_open"])

    def test_picks_change_only_the_opened_row_and_sync(self):
        at = self._run({"pick_open": True, "pick_row": 1})
        self._pick(at, "pick_group_2", "会議費")
        self._pick(at, "pick_payment", "現金")
        self._pick(at, "pick_tax", "8%（軽減）")
        first, second = at.session_state["records"]
        self.assertEqual(
            ("消耗品費", "", 8), (first["勘定科目"], first["支払方法"], first["税率(%)"])
        )
        self.assertEqual(
            ("会議費", "現金", 8),
            (second["勘定科目"], second["支払方法"], second["税率(%)"]),
        )
        self.assertEqual(["hash-a", "hash-b"], [r["_row_hash"] for r in (first, second)])
        self.assertNotIn("編集", second)
        self.assertIn("1 件を更新", _ui_text(at))

    def test_pressing_the_selected_button_keeps_the_value(self):
        at = self._run({"pick_open": True, "pick_row": 0})
        self._pick(at, "pick_recent", None)
        self.assertEqual("消耗品費", at.session_state["records"][0]["勘定科目"])

    def test_leaving_the_output_page_closes_the_box(self):
        at = self._run({"pick_open": True, "pick_row": 0})
        next(b for b in at.button if b.label == "ホーム").click().run()
        next(b for b in at.button if b.label == "出力").click().run()
        self.assertEqual([], list(at.exception))
        self.assertEqual([], list(at.button_group))

    def test_deleting_a_row_closes_the_box(self):
        at = self._run({"pick_open": True, "pick_row": 1})
        at.session_state["detail_editor"] = {
            "edited_rows": {}, "added_rows": [], "deleted_rows": [0],
        }
        at.run()
        self.assertEqual([], list(at.exception))
        self.assertEqual(1, len(at.session_state["records"]))
        self.assertNotIn("編集", at.session_state["records"][0])
        self.assertEqual([], list(at.button_group))

    def test_recent_categories_come_from_the_users_rows_newest_first(self):
        rows = copy.deepcopy(self.ROWS)
        rows[0].update({"勘定科目": "会議費", "_created_at": "2026-12-02T00:00:00"})
        rows[1].update({"勘定科目": "通信費", "_created_at": "2026-12-01T00:00:00"})
        at = self._run({"records": rows, "pick_open": True, "pick_row": 1})
        recent = at.button_group(key="pick_recent")
        self.assertEqual(["会議費", "通信費"], list(recent.options))
        self._pick(at, "pick_recent", "会議費")
        self.assertEqual("会議費", at.session_state["records"][1]["勘定科目"])

    def test_groups_hold_every_category_once_and_start_folded(self):
        at = self._run({"pick_open": True, "pick_row": 0})
        groups = [g for g in at.button_group if g.key.startswith("pick_group_")]
        from un_common import ACCOUNT_CATEGORIES

        names = [o for g in groups for o in g.options]
        self.assertEqual(sorted(ACCOUNT_CATEGORIES), sorted(names))
        folds = [e for e in at.expander if e.label.startswith("**")]
        self.assertEqual(5, len(folds))
