"""UN（夜テーマ）の見出しバー／チェックボックスラベルの色の回帰テスト。

2026-12-08 の実画面で、UN ログイン画面の折りたたみ見出し
（「パスワードを忘れた方」「利用規約・プライバシー・解約条件」）が
「クリーム色のバーに白系の文字」で読めなかった。

原因: UN の CSS は expander の summary に文字色だけを指定し、バー自体の
面色を指定していなかった。Streamlit 標準の summary はテーマ色の面を持ち、
共通 .streamlit/config.toml は生成りのライトテーマ（Pro 用）のため、
バーがクリーム色になっていた。チェックボックス／トグルのラベルも
base_css が文字サイズだけで色は未指定だった。

修正は UN 専用 CSS（un_cashflow.py の _UN_THEME_CSS）の中だけに閉じ、
共通 base_css と Pro（昼テーマ）には触れていないことをここで固定する。
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _source(name: str) -> str:
    return (REPO / name).read_text(encoding="utf-8")


def _rule_block(css: str, selector: str) -> str:
    """selector { ... } の中身を返す（無ければ空文字）。"""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return match.group(1) if match else ""


class UnExpanderHeaderColorTest(unittest.TestCase):
    def test_summary_bar_has_dark_background(self):
        block = _rule_block(_source("un_cashflow.py"), '[data-testid="stExpander"] summary')
        self.assertIn("background-color: var(--bg-card)", block)
        self.assertIn("color: var(--text-main)", block)

    def test_summary_hover_keeps_dark_background(self):
        src = _source("un_cashflow.py")
        self.assertIn('[data-testid="stExpander"] summary:hover', src)
        block = _rule_block(src, '[data-testid="stExpander"] summary:hover,\n    [data-testid="stExpander"] summary:focus-visible')
        self.assertIn("background-color: var(--bg-soft)", block)


class UnCheckboxLabelColorTest(unittest.TestCase):
    def test_checkbox_and_toggle_labels_use_light_text(self):
        src = _source("un_cashflow.py")
        self.assertIn('[data-testid="stCheckbox"] label', src)
        self.assertIn('[data-testid="stToggle"] label', src)
        # ラベル規則の塊に明るい文字色が入っていること
        start = src.index('[data-testid="stCheckbox"] label,')
        block = src[start : src.index("}", start)]
        self.assertIn("color: var(--text-main)", block)
        self.assertIn("-webkit-text-fill-color: var(--text-main)", block)


class ProThemeUnaffectedTest(unittest.TestCase):
    def test_pro_does_not_use_un_theme_variables(self):
        # Pro は昼テーマ専用 CSS（16進数カラー）で、UN の変数は使わない。
        # 今回の修正が共通 CSS に漏れていないことの確認も兼ねる。
        self.assertNotIn("--text-main", _source("kakutei_pro.py"))
        self.assertNotIn("--bg-card", _source("kakutei_pro.py"))

    def test_base_css_still_only_sets_checkbox_label_font_size(self):
        block = _rule_block(
            _source("un_common.py"), '[data-testid="stCheckbox"] label p,\n[data-testid="stToggle"] label p'
        )
        self.assertIn("font-size", block)
        self.assertNotIn("color", block)


if __name__ == "__main__":
    unittest.main()
