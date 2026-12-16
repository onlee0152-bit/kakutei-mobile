"""レシー撮る「メール確認をお願いします」画面の重複（検収34, 2026-12-16）。

送信直後は青い案内（EMAIL_CONFIRMATION_SENT_MESSAGE）に迷惑メール・
登録済み・ログインの案内が入っているので、その下の灰色の文で同じことを
繰り返さない。アプリ紹介の行も1行にまとめる。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")
COMMON = (ROOT / "un_common.py").read_text(encoding="utf-8")


def _confirmation_screen_src() -> str:
    start = PRO.index("メール確認が終わるまで、撮影・記録などのメインUIを出さない画面")
    end = PRO.index("def handle_signup_response")
    return PRO[start:end]


def test_sent_message_already_covers_spam_and_login():
    m = re.search(r"EMAIL_CONFIRMATION_SENT_MESSAGE = \((.*?)\)", COMMON, re.S)
    msg = m.group(1)
    assert "迷惑メールフォルダ" in msg
    assert "ログイン" in msg


def test_spam_caption_only_when_not_plain_sent_notice():
    src = _confirmation_screen_src()
    i = src.index("迷惑メールフォルダと送信先アドレスをご確認ください")
    before = src[:i]
    assert 'if notice != "signup":' in before[-400:]


def test_intro_line_appears_once():
    src = _confirmation_screen_src()
    assert src.count("レシートを撮るだけで経費データに") == 1
    assert 'class="pro-entry-lead"' in src
