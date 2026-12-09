"""UN（夜テーマ）の見出しバー／チェックボックス／セレクトボックスの色の回帰テスト。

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


class UnSelectboxClosedStateColorTest(unittest.TestCase):
    """閉じたセレクトボックスの面と文字（2026-12-08 ライブで再発確認）。

    Streamlit 1.68 でセレクトボックスは BaseWeb から独自実装
    （data-testid="stSelectbox"）に変わり、A段階の [data-baseweb="select"]
    指定は DOM のどこにも一致しなくなっていた。枠の面はテーマ色
    secondaryBg（共通 config.toml の生成り）のまま、一般 input 向けの
    指定だけが文字を明るくして「クリーム色の面に白系の文字」になった。
    1.68 では選択中の値は input に描かれ、面はその直接の親 div が塗る。
    """

    CONTROL = '[data-testid="stAppViewContainer"] [data-testid="stSelectbox"] div:has(> input)'

    def test_control_box_has_dark_background(self):
        block = _rule_block(_source("un_cashflow.py"), self.CONTROL)
        self.assertIn("background-color: var(--bg-card)", block)
        self.assertIn("border-color:", block)

    def test_selected_value_text_is_light(self):
        block = _rule_block(
            _source("un_cashflow.py"),
            '[data-testid="stAppViewContainer"] [data-testid="stSelectbox"] input',
        )
        self.assertIn("color: var(--text-main)", block)
        self.assertIn("-webkit-text-fill-color: var(--text-main)", block)

    def test_open_button_icon_is_light(self):
        block = _rule_block(_source("un_cashflow.py"), self.CONTROL + " button")
        self.assertIn("color: var(--text-main)", block)

    def test_dead_baseweb_select_rules_are_gone(self):
        src = _source("un_cashflow.py")
        self.assertNotIn('[data-baseweb="select"] > div', src)
        self.assertNotIn('[data-baseweb="select"] span', src)
        self.assertNotIn('[data-baseweb="popover"]', src)

    def test_open_dropdown_is_not_restyled(self):
        # 開いたドロップダウン（薄い面＋濃い文字で正常）には触らない。
        src = _source("un_cashflow.py")
        self.assertIsNone(
            re.search(r'\[data-testid="stSelectboxVirtualDropdown"\][^{]*\{', src)
        )


class UnBottomNavBadgeClearanceTest(unittest.TestCase):
    """下タブと Streamlit Cloud 浮動バッジの重なり（2026-12-08 実画面）。

    Cloud は画面右下に浮動バッジ（アバターと赤いボタン）を重ねる。バッジは
    ホスト側の要素でアプリの DOM の外にあるため、アプリ CSS では消せない
    （Streamlit 1.68 の .stAppDeployButton はヘッダー内のボタンで別物。
    それは非表示グループに入れてある）。そこで下タブそのものを
    --cloud-badge-clearance 分持ち上げ、本体の下余白も同じ分を足して、
    最下部のコンテンツが持ち上がったバーの裏に隠れないようにする。
    """

    NAV = '.st-key-un_nav [data-testid="stTabs"].st-key-un_view > div > [role="tablist"]'

    def test_clearance_variable_is_badge_sized(self):
        block = _rule_block(_source("un_cashflow.py"), ":root")
        match = re.search(r"--cloud-badge-clearance:\s*(\d+)px", block)
        self.assertIsNotNone(match)
        # バッジ実測は約 49px（iPhone 実画面）。少し余裕を見て 48px 以上。
        self.assertGreaterEqual(int(match.group(1)), 48)

    def test_nav_bar_is_raised_by_clearance(self):
        block = _rule_block(_source("un_cashflow.py"), self.NAV)
        self.assertIn("bottom: var(--cloud-badge-clearance)", block)
        self.assertNotIn("bottom: 0;", block)

    def test_content_padding_includes_clearance(self):
        block = _rule_block(_source("un_cashflow.py"), ".block-container")
        self.assertIn(
            "padding-bottom: calc(6.4rem + var(--cloud-badge-clearance))", block
        )

    def test_bottom_band_is_covered_by_opaque_strip(self):
        # バーの下の帯が透明だと、スクロールする本文が透けて見え、その上に
        # 浮く Cloud バッジ（赤・緑）が悪目立ちした（2026-12-08 実画面）。
        # 画面最下部に --bg-main の不透明な固定帯を敷いて本文を透かさない。
        block = _rule_block(_source("un_cashflow.py"), "body::after")
        self.assertIn("position: fixed", block)
        self.assertIn("bottom: 0", block)
        self.assertIn("left: 0", block)
        self.assertIn("right: 0", block)
        # 帯の高さはバーの浮き量と連動させる。
        self.assertIn("height: var(--cloud-badge-clearance)", block)
        self.assertIn("background-color: var(--bg-main)", block)
        # 帯はクリックを塞がない。
        self.assertIn("pointer-events: none", block)

    def test_bottom_strip_sits_below_nav_bar(self):
        src = _source("un_cashflow.py")
        strip = _rule_block(src, "body::after")
        strip_z = re.search(r"z-index:\s*(\d+)", strip)
        self.assertIsNotNone(strip_z)
        nav_z = re.search(r"z-index:\s*(\d+)", _rule_block(src, self.NAV))
        self.assertIsNotNone(nav_z)
        # 帯はバーの下、本文（z-index 指定なし＝自動）の上。
        self.assertLess(int(strip_z.group(1)), int(nav_z.group(1)))
        self.assertGreater(int(strip_z.group(1)), 0)

    def test_pro_has_no_bottom_strip(self):
        # Pro に下固定タブは無く、最下部の帯も入れない。
        self.assertNotIn("body::after", _source("kakutei_pro.py"))

    def test_deploy_button_stays_hidden(self):
        src = _source("un_cashflow.py")
        self.assertIn('[data-testid="stAppDeployButton"],\n    #MainMenu,', src)

    def test_pro_has_no_fixed_bottom_nav(self):
        # Pro には下固定タブ自体が無いので、持ち上げ対象も変数も入らない。
        src = _source("kakutei_pro.py")
        self.assertNotIn("st-key-un_nav", src)
        self.assertNotIn("--cloud-badge-clearance", src)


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


class UnDailyCardFullWidthTest(unittest.TestCase):
    """流れタブの「今日使っていいお金」カードが左の細い列に潰れた件
    （2026-12-08 21:52 実画面）。

    原因は Streamlit の columns ではなく自前 CSS。.decision-grid の
    既定が repeat(3, 1fr) で、TODAY カードは1枚だけで入るため
    1列目（約1/3幅）に押し込まれ、文字が縦に折り返していた。
    1枚だけの行は .single で全幅にし、狭い画面では2枚行も1列に積む。
    デスクトップの3列／2列はそのまま残す。
    """

    def test_single_grid_is_full_width(self):
        block = _rule_block(_source("un_cashflow.py"), ".decision-grid.single")
        self.assertIn("grid-template-columns: minmax(0, 1fr)", block)

    def test_today_card_uses_single_grid(self):
        src = _source("un_cashflow.py")
        self.assertIn('class="decision-grid single{preview_class}"', src)
        self.assertIn("TODAY / DAILY", src)

    def test_preview_note_card_uses_single_grid(self):
        self.assertIn(
            '<div class="decision-grid single preview">', _source("un_cashflow.py")
        )

    def test_narrow_screens_stack_decision_cards(self):
        src = _source("un_cashflow.py")
        start = src.index("@media (max-width: 520px)")
        block = src[start : src.index("@media (max-width: 370px)", start)]
        self.assertIn(".decision-grid, .decision-grid.two", block)
        self.assertIn("grid-template-columns: minmax(0, 1fr)", block)

    def test_desktop_grids_unchanged(self):
        src = _source("un_cashflow.py")
        self.assertIn("grid-template-columns: repeat(3, 1fr)", _rule_block(src, ".decision-grid"))
        self.assertIn(
            "grid-template-columns: repeat(2, 1fr)", _rule_block(src, ".decision-grid.two")
        )


class UnFileChipDarkThemeTest(unittest.TestCase):
    """撮影タブのアップロード済みチップがクリーム色＋黒アイコンだった件
    （2026-12-08 21:51 実画面）。

    Streamlit 1.68 のファイルチップ（stFileChip）は面色がテーマ色
    bgColor、アイコン箱とファイル名が bodyText で決まる。共通
    config.toml は生成りの昼テーマ（Pro 用）なので、UN（夜）では
    クリーム色の箱になる。あわせて、撮影タブの JS が
    querySelector('button') で先頭ボタンを金ピル化しており、ファイルが
    あると先頭はチップの削除ボタンになるため、1枚目のチップの × が
    「画像・PDFを選択」の金ピルに化けていた。CSS は UN 専用に閉じ、
    共通 base_css と Pro には入れない。
    """

    CHIP = '[data-testid="stFileUploader"] [data-testid="stFileChip"]'

    def test_chip_has_dark_card_background(self):
        block = _rule_block(_source("un_cashflow.py"), self.CHIP)
        self.assertIn("background-color: var(--bg-card)", block)
        self.assertIn("color: var(--text-main)", block)
        self.assertIn("max-width: 100%", block)

    def test_chip_name_and_size_colors(self):
        src = _source("un_cashflow.py")
        name = _rule_block(
            src, '[data-testid="stFileUploader"] [data-testid="stFileChipName"]'
        )
        self.assertIn("color: var(--text-main)", name)
        size = _rule_block(
            src, '[data-testid="stFileUploader"] [data-testid="stFileChipName"] + div'
        )
        self.assertIn("color: var(--text-muted)", size)

    def test_chip_icon_box_is_not_black(self):
        block = _rule_block(_source("un_cashflow.py"), self.CHIP + " > div:first-child")
        self.assertIn("background-color: rgba(200, 169, 107", block)
        self.assertIn("color: var(--gold-bright)", block)

    def test_chip_name_column_can_shrink(self):
        block = _rule_block(
            _source("un_cashflow.py"),
            self.CHIP + " > div:has(> [data-testid=\"stFileChipName\"])",
        )
        self.assertIn("min-width: 0", block)

    def test_dropzone_goes_full_width_with_chips(self):
        block = _rule_block(
            _source("un_cashflow.py"),
            '[data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"]:has([data-testid="stFileChips"])',
        )
        self.assertIn("width: 100%", block)

    def test_delete_button_reset_against_gold_pill(self):
        src = _source("un_cashflow.py")
        self.assertIn('[data-testid="stFileChipDeleteBtn"] button', src)
        block = _rule_block(src, self.CHIP + " button[data-pro-btn]::after")
        self.assertIn("content: none", block)

    def test_js_tags_only_the_upload_button(self):
        src = _source("un_cashflow.py")
        # 先頭ボタンを無条件に金ピル化する旧コードが残っていないこと
        self.assertNotIn("const btn = box.querySelector('button');", src)
        # チップ内ボタンは対象外にし、誤った属性は外す
        self.assertIn("closest('[data-testid=\"stFileChips\"]')", src)
        self.assertIn("removeAttribute('data-pro-btn')", src)

    def test_pro_and_common_css_have_no_chip_rules(self):
        self.assertNotIn("stFileChip", _source("kakutei_pro.py"))
        self.assertNotIn("stFileChip", _source("un_common.py"))
        self.assertNotIn("decision-grid", _source("kakutei_pro.py"))


if __name__ == "__main__":
    unittest.main()
