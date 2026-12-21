"""UN の体験の使い方：1枚目・2枚目の絵を落ち着いたものに替え、3枚目の夜景は残す。2026-12-22"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UN = (ROOT / "components" / "un_trial" / "index.html").read_text(encoding="utf-8")
IMG = ROOT / "components" / "un_trial" / "img"


def test_cards_one_and_two_use_calm_pictures():
    assert "['intro-envelopes.svg','まず給料日に分ける'" in UN
    assert "['intro-receipt.svg','レシートを記録する'" in UN
    env = (IMG / "intro-envelopes.svg").read_text(encoding="utf-8")
    rec = (IMG / "intro-receipt.svg").read_text(encoding="utf-8")
    assert "¥240,000" in env and "固定費" in env and "貯蓄・税金" in env
    assert "まちかどマート" in rec and "¥876" in rec


def test_card_three_keeps_night_view():
    assert "['intro3.jpg','今日の分だけ使う'" in UN
    assert (IMG / "intro3.jpg").exists()


def test_sample_scan_receipt_unchanged():
    assert "setShot('img/receipt.svg')" in UN
    assert (IMG / "receipt.svg").exists()
