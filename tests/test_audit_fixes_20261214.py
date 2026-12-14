"""2026-12-14 監修（修正なし監修の指摘）への対応の回帰テスト。"""
import unittest
from datetime import datetime
from pathlib import Path

from un_billing import APP_RESHITORU, APP_UN, JST, confirmation_lines, get_plan
from un_common import MONITOR_PORTAL_NOTE, STREAMLIT_UI_JA_JS

ROOT = Path(__file__).resolve().parent.parent


def src(name):
    return (ROOT / name).read_text(encoding="utf-8")


class ConfirmationLinesTest(unittest.TestCase):
    def test_reshitoru_next_charge_procedure_and_stripe(self):
        lines = confirmation_lines(
            get_plan(APP_RESHITORU, "month"),
            start_at=datetime(2026, 12, 14, tzinfo=JST),
        )
        joined = "\n".join(lines)
        self.assertIn("次回課金日は 2027年01月14日", joined)
        self.assertIn("解約手続き：ログイン後「アカウント・設定」内", joined)
        self.assertIn("決済事業者：Stripe", joined)

    def test_un_next_charge_procedure_and_stripe(self):
        lines = confirmation_lines(
            get_plan(APP_UN, "year"),
            start_at=datetime(2026, 12, 14, tzinfo=JST),
        )
        joined = "\n".join(lines)
        self.assertIn("次回課金日（2回目の課金）は 2028年02月12日", joined)
        self.assertIn("解約手続き", joined)
        self.assertIn("決済事業者：Stripe", joined)

    def test_month_end_next_charge_is_clamped(self):
        lines = confirmation_lines(
            get_plan(APP_RESHITORU, "month"),
            start_at=datetime(2027, 1, 31, tzinfo=JST),
        )
        self.assertIn("次回課金日は 2027年02月28日", "\n".join(lines))


class SpecialFrameNoteTest(unittest.TestCase):
    def test_no_auto_paid_transition(self):
        self.assertIn("期限は設定されておらず", MONITOR_PORTAL_NOTE)
        self.assertIn("自動で有料プランへ移行", MONITOR_PORTAL_NOTE)
        self.assertIn("課金されたりすることはありません", MONITOR_PORTAL_NOTE)


class LocalizationTest(unittest.TestCase):
    def test_english_streamlit_parts_are_mapped(self):
        for english, japanese in [
            ("Drag and drop files here", "ドラッグ＆ドロップ"),
            ("Browse files", "ファイルを選択"),
            ("Show password", "パスワードを表示"),
        ]:
            self.assertIn(english, STREAMLIT_UI_JA_JS)
            self.assertIn(japanese, STREAMLIT_UI_JA_JS)

    def test_both_apps_inject_localization(self):
        self.assertIn("components.html(page_language_script()", src("kakutei_pro.py"))
        self.assertIn("components.html(page_language_script()", src("un_cashflow.py"))


class SourceFixesTest(unittest.TestCase):
    def test_free_status_not_duplicated_with_badge(self):
        pro = src("kakutei_pro.py")
        self.assertIn('.removeprefix("FREE ")', pro)
        self.assertIn("今月の使用量", pro)
        self.assertIn("残り {remaining:,} 件", pro)

    def test_settings_buttons_disabled_when_empty(self):
        pro = src("kakutei_pro.py")
        self.assertIn("disabled=not _pro_pw_ready", pro)
        self.assertIn('disabled="@" not in str(_pro_new_email or "")', pro)
        un = src("un_cashflow.py")
        self.assertIn("disabled=not _pw_ready", un)

    def test_marketing_saved_state_is_shown(self):
        self.assertIn("現在の設定：受け取る（保存済み）", src("kakutei_pro.py"))

    def test_un_keep_images_default_on(self):
        un = src("un_cashflow.py")
        self.assertIn('st.session_state["un_keep_images"] = True', un)
        self.assertNotIn('st.session_state["un_keep_images"] = False', un)

    def test_record_save_disabled_on_zero_or_empty(self):
        un = src("un_cashflow.py")
        self.assertIn(
            "disabled=int(expense_amount or 0) <= 0 or not expense_partner.strip()",
            un,
        )
        self.assertIn(
            "disabled=int(in_amt or 0) <= 0 or not in_partner.strip()", un
        )

    def test_detail_total_period_and_life_category(self):
        un = src("un_cashflow.py")
        self.assertIn("合計は全期間", un)
        self.assertIn("当月だけの合計ではありません", un)
        self.assertIn("生活分類（表示のみ・編集不可）", un)
        self.assertIn('disabled=["ID", "出所", "生活分類"]', un)


if __name__ == "__main__":
    unittest.main()
