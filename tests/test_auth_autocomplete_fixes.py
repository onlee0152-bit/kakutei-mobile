"""ログイン欄の autocomplete 付け分けの回帰テスト。

2026-12-09 の実画面で、登録済みのユーザーが UN にログインしようとすると
Chrome のパスワードマネージャが「安全なパスワード」を生成する
ポップアップを出した。ログインと新規登録が同じ画面のタブに並ぶため、
Chrome がログイン側のパスワード欄まで new-password と誤認していた。

対策は、ウィジェットの key が DOM に出る st-key-<key> クラスで欄を
見分ける JS 注入（撮影タブの apply_camera_capture_preference と同じ流儀）:
ログイン欄には autocomplete="current-password" / "username"、
新規登録欄とパスワード変更欄には "new-password" / "username" を付ける。
UN のログイン欄には key が無かったので、見分けられるよう key を足した。
"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _source(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


class UnAuthAutocompleteTest(unittest.TestCase):
    def test_login_inputs_have_keys_for_dom_lookup(self):
        src = _source("un_cashflow.py")
        self.assertIn('key="un_login_email"', src)
        self.assertIn('key="un_login_pw"', src)

    def test_fix_function_defined_and_called(self):
        src = _source("un_cashflow.py")
        self.assertIn("def fix_auth_autocomplete():", src)
        # 定義のほかに、モジュール直下の呼び出しがあること
        self.assertGreaterEqual(src.count("fix_auth_autocomplete()"), 2)

    def test_login_fields_get_current_password_and_username(self):
        src = _source("un_cashflow.py")
        self.assertIn('"un_login_pw": "current-password"', src)
        self.assertIn('"un_login_email": "username"', src)

    def test_signup_fields_get_new_password(self):
        src = _source("un_cashflow.py")
        self.assertIn('"su_pw": "new-password"', src)
        self.assertIn('"su_pw2": "new-password"', src)
        self.assertIn('"su_email": "username"', src)
        # 新規登録フォーム側の key は従来どおり
        self.assertIn('key="su_pw"', src)
        self.assertIn('key="su_pw2"', src)

    def test_password_change_fields_get_new_password(self):
        src = _source("un_cashflow.py")
        self.assertIn('"un_new_pw": "new-password"', src)
        self.assertIn('"un_new_pw2": "new-password"', src)

    def test_js_uses_st_key_classes_and_sets_autocomplete(self):
        src = _source("un_cashflow.py")
        self.assertIn('cls.indexOf("st-key-") === 0', src)
        self.assertIn('el.setAttribute("autocomplete", ac)', src)
        self.assertIn("_unAuthAutocompleteObserver", src)

    def test_relax_autofill_still_present(self):
        # 認証フォームを触らない既存の relax と併存すること
        src = _source("un_cashflow.py")
        self.assertIn("def relax_text_input_autofill():", src)


class ProAuthAutocompleteTest(unittest.TestCase):
    def test_fix_function_defined(self):
        src = _source("kakutei_pro.py")
        self.assertIn("def fix_auth_autocomplete() -> None:", src)

    def test_login_fields_get_current_password_and_username(self):
        src = _source("kakutei_pro.py")
        # ログイン欄は render_member_login_form が form_key から key を作る
        self.assertIn('"pro_gate_login_form_pw": "current-password"', src)
        self.assertIn('"pro_un_login_form_pw": "current-password"', src)
        self.assertIn('"pro_gate_login_form_mail": "username"', src)
        self.assertIn('"pro_un_login_form_mail": "username"', src)

    def test_signup_fields_get_new_password(self):
        src = _source("kakutei_pro.py")
        self.assertIn('"pro_su_pw": "new-password"', src)
        self.assertIn('"pro_su_pw2": "new-password"', src)
        self.assertIn('"pro_su_mail": "username"', src)
        # 無料入口フォームも新規登録なので new-password
        self.assertIn('"pro_free_pw": "new-password"', src)
        self.assertIn('"pro_free_mail": "username"', src)

    def test_password_change_fields_get_new_password(self):
        src = _source("kakutei_pro.py")
        self.assertIn('"pro_new_pw": "new-password"', src)
        self.assertIn('"pro_new_pw2": "new-password"', src)

    def test_js_uses_st_key_classes_and_sets_autocomplete(self):
        src = _source("kakutei_pro.py")
        self.assertIn('cls.indexOf("st-key-") === 0', src)
        self.assertIn('el.setAttribute("autocomplete", ac)', src)
        self.assertIn("_proAuthAutocompleteObserver", src)

    def test_injected_at_each_auth_render_site(self):
        src = _source("kakutei_pro.py")
        # 定義1 + 呼び出し4（ログイン部品・無料入口・メンバー用タブ・パスワード変更）
        self.assertGreaterEqual(src.count("fix_auth_autocomplete()"), 5)


if __name__ == "__main__":
    unittest.main()
