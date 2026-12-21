"""レシー撮るの上部バー左のメニューが白い空のボタンになる問題（2026-12-21 ONLEE 実機）。

ボタン共通の `.stButton > button[kind="secondary"]` の `background` 一括指定
（!important）が、同じ詳細度でメニューの 2本線（background-image）より後に
書かれていて、2本線を消していた。メニュー側の詳細度が上回ることを確かめる。
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _specificity(selector: str) -> tuple:
    sel = selector.strip()
    ids = len(re.findall(r"#[\w-]+", sel))
    classes = len(re.findall(r"\.[\w-]+", sel)) + len(re.findall(r"\[[^\]]+\]", sel))
    elements = len(re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", sel))
    return (ids, classes, elements)


class ProMenuIconTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "kakutei_pro.py"), encoding="utf-8") as f:
            src = f.read()
        self.css = src.split('_PRO_THEME_CSS = """', 1)[1].split('"""', 1)[0]

    def _rule_selectors(self, needle: str) -> list:
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", self.css):
            if needle in m.group(2):
                selectors = re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S)
                return [s.strip() for s in selectors.split(",") if s.strip()]
        self.fail(needle)

    def test_menu_lines_beat_secondary_button_background(self):
        menu = self._rule_selectors("width='24' height='14'")
        theme = self._rule_selectors("background: #FFFFFF !important;\n        border: 1px solid var(--pro-line)")
        self.assertIn('.stButton > button[kind="secondary"]', theme)
        best_menu = max(_specificity(s) for s in menu if "pro_menu_toggle" in s)
        self.assertGreater(best_menu, _specificity('.stButton > button[kind="secondary"]'))
        self.assertIn(".st-key-pro_topbar .st-key-pro_menu_toggle button[kind]", menu)


if __name__ == "__main__":
    unittest.main()
