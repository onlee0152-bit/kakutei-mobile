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
import json
import os
import sys
import tempfile
import threading
import unittest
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

    def do_GET(self):
        if "un_users" in self.path:
            self._send_json([_STATE.get("user_row", dict(USER_ROW))])
        elif "un_transactions" in self.path:
            self._send_json(TX_ROWS)
        else:
            self._send_json([])

    def do_POST(self):
        self._read_body()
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


def _ui_text(at) -> str:
    parts = []
    for collection in (at.markdown, at.caption, at.info, at.warning, at.success, at.error):
        for element in collection:
            parts.append(str(getattr(element, "value", "")))
    return "\n".join(parts)


def _main_order(at):
    return [
        (str(getattr(element, "type", type(element).__name__)), getattr(element, "label", None))
        for element in at.main
    ]


@unittest.skipIf(AppTest is None, "streamlit AppTest is not available")
class _AppSmokeBase(unittest.TestCase):
    def run_app(self, filename: str, session_state: dict, user_row: dict | None = None):
        # 各アプリ実行のたびに DB のユーザー行を初期値に戻す（テスト間の独立性）
        _STATE["user_row"] = copy.deepcopy(user_row or USER_ROW)
        at = AppTest.from_file(str(REPO / filename), default_timeout=90)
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

    def test_member_dashboard_and_quiet_contract_area(self):
        at = self._run(MEMBER_EMAIL)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        # 会員バッジと3つの判断カード
        self.assertIn("UN Private Member", text)
        self.assertIn("今月使っていいお金（目安）", text)
        self.assertIn("納税リザーブ目安", text)
        self.assertIn("安心の余白（Runway）", text)

        # UN Score と 2つのRunway（今のまま / 会社を辞めたら）
        self.assertIn("UN SCORE", text)
        self.assertIn("2つのRunway", text)
        self.assertIn("今のペースなら", text)
        self.assertIn("会社を辞めたら（固定収入ゼロ）", text)
        self.assertIn("黒字ペース", text)

        # 毎月の固定収支が読み込まれ、ダッシュボードに固定収入と固定支出が両方出る
        self.assertIn("毎月の固定収入 ¥250,000・固定支出 ¥90,000", text)
        self.assertIn("毎月の支出 ¥165,000/月", text)

        # 「記録・取込」に固定収支の項目一覧と追加フォームがある
        self.assertIn("給与（手取り）", text)
        self.assertIn("事務所家賃", text)
        self.assertIn("固定収入（入金）", text)
        self.assertIn("固定支出（出金）", text)
        self.assertIn("合計 ¥250,000/月", text)
        self.assertIn("合計 ¥90,000/月", text)
        self.assertNotIn("まだ登録はありません。", text)
        self.assertIn("種別", [select.label for select in at.selectbox])
        self.assertIn("項目名", [field.label for field in at.text_input])
        self.assertIn("月額・円", [field.label for field in at.number_input])
        self.assertIn("追加して保存", [button.label for button in at.button])
        self.assertEqual(2, len([b for b in at.button if b.label == "削除"]))

        # 詳細テーブルは折りたたみの中
        expander_labels = [expander.label for expander in at.expander]
        self.assertIn("月別の詳細データを見る", expander_labels)
        self.assertIn("支出属性の内訳を見る", expander_labels)
        self.assertIn("ご契約・お支払い情報の確認", expander_labels)

        # 契約管理はタブより下（ページ下部のアカウント欄）
        order = _main_order(at)
        tab_index = next(i for i, (kind, _) in enumerate(order) if kind == "tab_container")
        contract_index = next(
            i
            for i, (kind, label) in enumerate(order)
            if kind == "expander" and label == "ご契約・お支払い情報の確認"
        )
        self.assertGreater(contract_index, tab_index)

        # モニター特別枠（Stripe 契約なし）には請求管理リンクを出さない
        self.assertNotIn("契約管理・停止画面を開く", text)
        self.assertNotIn("契約管理・停止画面を開く", [b.label for b in at.link_button])
        self.assertNotIn("Stripe ご契約管理ページを開く", text)
        self.assertIn("モニター特別枠としてご利用中です（Stripe決済不要）", text)

        # メールアドレスは生のまま描画しない（mailto 自動リンク防止）
        self.assertNotIn(MEMBER_EMAIL, text)
        self.assertNotIn("mailto", text)

    def test_add_fixed_expense_item_saves_and_lists(self):
        at = self._run(MEMBER_EMAIL)
        next(s for s in at.selectbox if s.label == "種別").set_value("固定支出（家賃・通信費等）")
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
        at = self._run(MEMBER_EMAIL)
        next(s for s in at.selectbox if s.label == "種別").set_value("固定収入（手取り）")
        next(f for f in at.text_input if f.label == "項目名").set_value("家賃収入")
        next(n for n in at.number_input if n.label == "月額・円").set_value(120000)
        next(b for b in at.button if b.label == "追加して保存").click().run()

        self.assertEqual([], list(at.exception))
        self.assertIn("「家賃収入」を追加しました。", _ui_text(at))
        self.assertEqual(at.session_state["monthly_fixed_income"], 370000)
        self.assertIn("毎月の固定収入 ¥370,000・固定支出 ¥90,000", _ui_text(at))

    def test_delete_fixed_item_updates_totals(self):
        at = self._run(MEMBER_EMAIL)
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
        self.assertIn("毎月の固定収入 ¥250,000・固定支出 ¥0", text)
        self.assertEqual(at.session_state["monthly_fixed_income"], 250000)

    def test_legacy_monthly_fixed_income_is_shown_as_item(self):
        at = self._run(MEMBER_EMAIL, user_row=LEGACY_USER_ROW)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)
        self.assertIn("固定収入（手取り）", text)
        self.assertIn("毎月の固定収入 ¥250,000・固定支出 ¥0", text)
        self.assertEqual(
            ["legacy_income"], [item["id"] for item in at.session_state["fixed_items"]]
        )

    def test_free_preview_copy_and_muted_cards(self):
        at = self._run(FREE_EMAIL)
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        self.assertIn("税金と生活費を混ぜない", text)
        self.assertIn("今月「使っていいお金」が一目でわかる", text)
        self.assertNotIn("UN Private Member", text)
        self.assertIn("無料プレビュー", text)
        # 無料ユーザーには契約管理欄を出さない
        self.assertNotIn("ご契約・お支払い情報の確認", [e.label for e in at.expander])
        # プレビューでもスコアと2つのRunwayの存在は見える（中身は沈める）
        self.assertIn("UN SCORE", text)
        self.assertIn("2つのRunway", text)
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
                "pro_plan_label": "UN メンバーシップ有効中（月額プラン）",
                "pro_membership_kind": "stripe",
            },
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        self.assertIn("レシートを撮るだけ。確定申告の『あとでやる』をゼロに", text)
        self.assertIn("UN Member", text)
        self.assertNotIn("契約管理・停止画面を開く", [b.label for b in at.link_button])
        self.assertIn("Stripe ご契約管理ページを開く", text)

        self.assertNotIn(MEMBER_EMAIL, text)
        self.assertNotIn("mailto", text)

    def test_monitor_member_does_not_see_stripe_portal(self):
        at = self.run_app(
            "kakutei_pro.py",
            {
                "un_sync_email": MONITOR_EMAIL,
                "un_access_token": "test-access-token",
                "is_pro": True,
                "pro_plan_label": "UN メンバーシップ有効中（特別枠）",
                "pro_membership_kind": "monitor",
            },
        )
        self.assertEqual([], list(at.exception))
        text = _ui_text(at)

        self.assertIn("UN Member", text)
        self.assertNotIn("Stripe ご契約管理ページを開く", text)
        self.assertIn("モニター特別枠としてご利用中です（Stripe決済不要）", text)
        self.assertNotIn(MONITOR_EMAIL, text)
        self.assertNotIn("mailto", text)


if __name__ == "__main__":
    unittest.main()
