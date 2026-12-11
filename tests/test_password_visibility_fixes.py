"""パスワード表示切替（目のアイコン）の回帰テスト。

2026-12-11 の iPhone 実画面で、新規登録画面の自動生成パスワードを
目のアイコンで表示しようとしても反応しなかった。Streamlit 標準の
切替は mousedown の preventDefault と click の組み合わせで、
ホーム画面シェルの iframe 経由では click が届かないことがある。

対策は fix_auth_autocomplete() の注入 JS に、目アイコンの
touchend / click をキャプチャで受けて入力欄の type を自前で
切り替える処理を足すこと（標準ハンドラへは渡さず二重切替を防ぐ）。
あわせて un_common.base_css() で目アイコンのタップ領域を
44px 以上にし、クリックを遮られないようにする。
"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _source(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


class PasswordVisibilityToggleTest(unittest.TestCase):
    def test_both_apps_install_toggle_fix(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            src = _source(name)
            self.assertIn("function installPasswordToggleFix()", src, name)
            self.assertIn("installPasswordToggleFix();", src, name)
            # 二重インストール防止
            self.assertIn("_pwVisibilityToggleFix", src, name)

    def test_toggle_targets_eye_button_and_input(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            src = _source(name)
            self.assertIn(
                'button[aria-label="Show password"], '
                'button[aria-label="Hide password"]',
                src,
                name,
            )
            self.assertIn("button.closest('[data-testid=\"stTextInput\"]')", src, name)
            self.assertIn('input.type = show ? "text" : "password"', src, name)

    def test_toggle_handles_touch_and_click_without_double_fire(self):
        for name in ("kakutei_pro.py", "un_cashflow.py"):
            src = _source(name)
            self.assertIn('doc.addEventListener("touchend", onToggle, true)', src, name)
            self.assertIn('doc.addEventListener("click", onToggle, true)', src, name)
            # touchend と click の二重発火を時間で抑える
            self.assertIn("button._pwToggleAt", src, name)
            # 標準ハンドラへ渡さない
            self.assertIn("event.stopPropagation()", src, name)

    def test_eye_button_tap_target_in_common_css(self):
        src = _source("un_common.py")
        self.assertIn('button[aria-label="Show password"]', src)
        self.assertIn('button[aria-label="Hide password"]', src)
        self.assertIn("min-width: 44px !important;", src)
        self.assertIn("pointer-events: auto !important;", src)


if __name__ == "__main__":
    unittest.main()
