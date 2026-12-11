"""文字サイズの基準（un_common.TYPE_SCALE / base_css）が崩れていないかを見るテスト。

基準は「本文 16px 以上・補足 13px 以上・主役の数字 40px・タップ 44px」。
誰かが CSS に 11px / 0.7rem のような小さい指定を足したら、ここで気づけるようにする。
"""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import un_common  # noqa: E402

APP_FILES = ("un_cashflow.py", "kakutei_pro.py")

# font-size: 12px / font-size: 0.7rem のような指定を拾う（var(...) は対象外）
FONT_SIZE_RE = re.compile(r"font-size:\s*([0-9]*\.?[0-9]+)(px|rem|em)\b")
ROOT_PX = 16.0
MIN_PX = 13.0


def _font_sizes(path: Path):
    """(行番号, 元の指定, px換算) を返す。0 は「文字を隠す」用途なので除外する。"""
    sizes = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        for match in FONT_SIZE_RE.finditer(line):
            value = float(match.group(1))
            unit = match.group(2)
            px = value if unit == "px" else value * ROOT_PX
            if px == 0:
                continue
            sizes.append((number, match.group(0), px))
    return sizes


class TypographyScaleTest(unittest.TestCase):
    def test_scale_values(self):
        scale = un_common.TYPE_SCALE
        self.assertGreaterEqual(float(scale["body"].removesuffix("px")), 16)
        self.assertGreaterEqual(float(scale["caption"].removesuffix("px")), 13)
        self.assertGreaterEqual(float(scale["label"].removesuffix("px")), 13)
        self.assertGreaterEqual(float(scale["note"].removesuffix("px")), 13)
        self.assertGreaterEqual(float(scale["section"].removesuffix("px")), 18)
        self.assertGreaterEqual(float(scale["heading"].removesuffix("px")), 20)
        self.assertGreaterEqual(float(scale["number"].removesuffix("px")), 40)
        self.assertGreaterEqual(float(scale["tap"].removesuffix("px")), 44)
        self.assertGreaterEqual(float(scale["lh_body"]), 1.6)
        self.assertGreaterEqual(float(scale["lh_small"]), 1.6)

    def test_base_css_exposes_variables(self):
        css = un_common.base_css()
        for name, value in un_common.TYPE_SCALE.items():
            plain = ("tap", "lh_body", "lh_small")
            variable = f"--un-{name.replace('_', '-')}" if name in plain else f"--un-fs-{name}"
            self.assertIn(variable, css)
            self.assertIn(value, css)
        self.assertIn("<style>", css)
        self.assertIn("</style>", css)

    def test_metric_value_not_truncated_on_mobile(self):
        """390px 幅の2列でも「合計 ¥1,234,567」が「…」で切れない（折り返す）ようにする。"""
        css = un_common.base_css()
        block = css.split('[data-testid="stMetricValue"] > div')[1]
        self.assertIn("font-size: var(--un-fs-number)", block)
        size = float(un_common.TYPE_SCALE["number"].removesuffix("px"))
        self.assertGreaterEqual(size, 40)
        self.assertIn("white-space: normal", block)
        self.assertIn("text-overflow: clip", block)

    def test_apps_load_shared_base_css(self):
        for name in APP_FILES:
            source = (REPO / name).read_text(encoding="utf-8")
            self.assertIn("base_css", source, f"{name} が un_common.base_css を読み込んでいない")
            self.assertIn("st.markdown(base_css(), unsafe_allow_html=True)", source)

    def test_apps_use_one_step_calmer_scale_without_input_zoom(self):
        """ログイン直後の拡大感を抑えつつ、入力欄だけはiOS自動拡大を防ぐ。"""
        for name in APP_FILES:
            source = (REPO / name).read_text(encoding="utf-8")
            self.assertIn("--un-fs-body: 15px", source, name)
            self.assertIn("--un-fs-caption: 14px", source, name)
            self.assertIn("--un-fs-note: 13px", source, name)
            self.assertIn("--un-fs-number: 36px", source, name)
            self.assertIn("max-width: 680px", source, name)
            self.assertIn("1.25rem", source, name)
            self.assertIn("font-size: 16px !important", source, name)

    def test_auth_selection_is_visually_explicit(self):
        pro = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
        self.assertIn('.st-key-pro_signup_plan [data-testid="stButtonGroup"]', pro)
        self.assertIn(".pro-entry-divider", pro)
        self.assertIn('button[data-variant="segmented_control"][data-selected]', pro)
        self.assertIn('button[data-variant="segmented_control"][aria-pressed="true"]', pro)
        self.assertIn("background: #211D19 !important", pro)

        un = (REPO / "un_cashflow.py").read_text(encoding="utf-8")
        self.assertIn('key="un_entry_open_signup"', un)
        self.assertIn(".un-entry-divider", un)
        self.assertIn('.stTabs [data-testid="stTab"][aria-selected="true"]', un)
        self.assertIn("background: linear-gradient(180deg, #EBD5A6 0%, #C8A96B 100%)", un)

    def test_no_font_below_minimum(self):
        offenders = []
        for name in APP_FILES + ("un_common.py",):
            for line, raw, px in _font_sizes(REPO / name):
                if px < MIN_PX:
                    offenders.append(f"{name}:{line} {raw} ({px:g}px)")
        self.assertEqual(offenders, [], "13px 未満の文字サイズが残っています: " + ", ".join(offenders))

    def test_app_css_uses_scale_variables(self):
        """画面固有 CSS は px を直書きせず、共通の変数を参照する。"""
        for name in APP_FILES:
            source = (REPO / name).read_text(encoding="utf-8")
            self.assertIn("var(--un-fs-body)", source)
            self.assertNotIn("font-size: 0.7", source)
        un_source = (REPO / "un_cashflow.py").read_text(encoding="utf-8")
        self.assertIn("var(--un-fs-number)", un_source)


if __name__ == "__main__":
    unittest.main()
