"""UN の体験の使い方：絵の3枚を先に、体験のきまりは3行にして最後に。2026-12-22"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UN = (ROOT / "components" / "un_trial" / "index.html").read_text(encoding="utf-8")


def _steps():
    m = re.search(r"const STEPS=(\[.*?\]\]);", UN)
    assert m
    return m.group(1)


def test_pictures_first_rules_last():
    steps = _steps()
    assert steps.startswith("[['intro-envelopes.svg'")
    assert steps.endswith("[null,'','']]")
    assert steps.index("intro-envelopes.svg") < steps.index("intro-receipt.svg") < steps.index("intro3.jpg") < steps.index("null")
    assert "img===null?" in UN
    assert ".slide.sr{align-content:start}" in UN


def test_rules_are_three_short_lines():
    rules = UN[UN.index("const RULES="):UN.index("const STEPS=")]
    assert "<h3>体験について</h3>" in rules
    assert rules.count("<li>") == 3
    assert "写真1枚で1回" in rules and "このブラウザの中だけ" in rules and "写真は残りません" in rules
    assert "ログインか新規会員登録" in rules


def test_fonts_for_hidden_screen_load_while_guide_is_open():
    boot = UN[UN.index("/* ---------- boot ---------- */"):]
    load = boot.index("document.fonts.load(")
    assert load < boot.index("if(!introShown){open('mIntro')")
    assert "document.body.textContent" in boot
    assert "['300','400','500']" in boot and '"Noto Sans JP"' in boot


def test_readability_brighter_text_and_less_gold():
    assert "--mute:#ddd3bd;" in UN and "#b9ae94" not in UN
    assert ".small{font-size:14px}" in UN
    assert ".sheet h3{font-size:19px;color:var(--ink);" in UN
    assert ".slide .stp{font-family:Inter;font-size:13px;color:var(--mute)}" in UN
    assert ".rule h2{font-size:16px;color:var(--ink)}" in UN
    assert ".btn{" in UN and "linear-gradient(180deg,#f2dba3,#c79e4e)" in UN  # 押すボタンは金のまま
    env = (ROOT / "components" / "un_trial" / "img" / "intro-envelopes.svg").read_text(encoding="utf-8")
    assert 'font-size="13" fill="#d9cfb8">サンプルの数字です' in env
