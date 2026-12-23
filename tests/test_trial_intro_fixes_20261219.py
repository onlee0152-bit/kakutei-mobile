"""2026-12-19 ONLEE 検収：体験の使い方（レシー撮る・UN）と最初の読み込み画面。

- 使い方の1枚目で体験のきまり（回数・何が1回か・保存されるか・終わったら）を先に出す
- 補助のボタンは押せる形にし、2枚目からは「戻る」、最後は「戻る」と「はじめる」
- レシー撮る：撮る・選ぶ（カメラの許可）、読み取り後に確かめて直す、閉じる
- UN：回数の意味、サンプルの数字の表示、配分の割合は合計100%、最初の図は配分の画面
- 最初に開いたとき、アプリ名と「読み込み中」を出す（起動時に Streamlit の HTML へ入れる）
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRO = (ROOT / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
UN = (ROOT / "components" / "un_trial" / "index.html").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "deploy"))
import patch_index_html as p  # noqa: E402


def test_pro_rules_come_last():
    # 2026-12-21 ONLEE：1枚目は写真、体験のきまりは短くして最後に
    first = PRO.index('<div class="slide">')
    assert PRO.index('src="img/intro1.jpg"', first) < PRO.index('<div class="rules">')
    rules = PRO.index('<div class="rules">')
    assert PRO.index('src="img/intro3.jpg"') < rules
    for words in ("回まで", "読み取れなかったときも1回", "サンプルは何度でも", "保存されません", "CSVは書き出せます", "無料の会員登録"):
        assert words in PRO
    assert "$('rLimit').textContent = $('rLimit2').textContent = a.limit || 3;" in PRO


def test_pro_intro_photos():
    for i in (1, 2, 3):
        assert (ROOT / "components" / "pro_trial" / "img" / f"intro{i}.jpg").is_file()
        assert f'<img class="photo" src="img/intro{i}.jpg"' in PRO
    assert ".slide img.photo{aspect-ratio:1082/917}" in PRO


def test_pro_steps_match_the_screen():
    assert "<h3>撮る・選ぶ</h3>" in PRO and "写真・PDFを選びます" in PRO and "カメラの使用の許可" in PRO
    assert "<h3>読み取って、確かめる</h3>" in PRO and "消費税・勘定科目" in PRO and "確かめて直してください" in PRO
    assert PRO.count('<div class="slide">') == 4 and "<i class=\"on\"></i><i></i><i></i><i></i>" in PRO


def test_pro_back_and_close():
    assert "$('skip').textContent = i === 0 ? 'スキップ' : '戻る';" in PRO
    assert "car.scrollTo({left: (i - 1) * car.clientWidth" in PRO
    assert 'aria-label="使い方を閉じる"' in PRO
    assert ".skip{min-height:48px;min-width:88px" in PRO


def test_un_rules_and_order():
    assert "const RULES=" in UN and "写真1枚で1回" in UN and "このブラウザの中だけ" in UN
    assert "サンプル・手入力・給料日の配分は何度でも" in UN
    assert UN.index("'intro-envelopes.svg','まず給料日に分ける'") < UN.index("'intro-receipt.svg','レシートを記録する'")
    assert "「はじめる」を押すと、この配分から始まります" in UN
    assert (ROOT / "components" / "un_trial" / "img" / "intro-envelopes.svg").exists()
    assert ".slide .pic.fit img{object-fit:contain" in UN


def test_un_payday_sample_and_count():
    assert UN.count('class="stag"') == 3
    assert "u[t.dataset.sk]!==DEF.setup[t.dataset.sk]" in UN
    assert 'id="payNote"' in UN and "自分のレシートを撮った回数です" in UN


def test_un_split_adds_up_and_tip_does_not_cover_menu():
    assert "function pcts(vals)" in UN and "pct[i]>=5" in UN
    assert "const showTip=()=>{$('#cntMsg').textContent=" in UN
    assert 'id="cntBar"' in UN and UN.index('<nav class="bottom"') < UN.index('id="cntBar"') < UN.index("<main>")
    assert "$('#tip').classList.add('on')" not in UN


def test_un_back_button():
    assert "$('#carSkip').textContent=cur===0?'スキップ':'戻る'" in UN


FIXTURE = '<!doctype html><html lang="en"><head><title>Streamlit</title></head><body><noscript>x</noscript><div id="root"></div></body></html>'


def test_boot_splash_is_added_once_per_app():
    un = p.patch_html(FIXTURE, p.meta_for("un_cashflow.py"))
    assert un.count('id="onlee-boot"') == 1 and "読み込み中" in un and "金持ちのキャッシュフロー" in un
    assert un.index('id="onlee-boot"') < un.index('<div id="root">')
    again = p.patch_html(un, p.meta_for("kakutei_pro.py"))
    assert again.count('id="onlee-boot"') == 1 and "金持ちのキャッシュフロー" not in again.split("<body>")[1]
    assert "pointer-events:none" in un
    # 最初の中身が出たら消える
    assert re.search(r"stMainBlockContainer.*stElementContainer", un)


def test_boot_splash_ignores_streamlit_skeleton():
    # 本番で、Streamlit の骨組み（stAppSkeleton）が出た時点で消えていた（2026-12-19）
    un = p.patch_html(FIXTURE, p.meta_for("un_cashflow.py"))
    assert 'stAppSkeleton' in un and 'stSkeleton' in un
    assert "!c[i].querySelector(sk)&&!c[i].closest(sk)" in un


def test_boot_splash_waits_for_trial_screen():
    # 2026-12-21 ONLEE：UN で読み込み中のあと、文字もボタンもない暗い画面が一度はさまった。
    # 体験の画面より先に下の「利用規約」が出た時点で消えていたため、体験の画面に高さが付くまで待つ。
    un = p.patch_html(FIXTURE, p.meta_for("un_cashflow.py"))
    assert 'iframe[src*=\\"un_trial\\"]' in un or 'iframe[src*="un_trial"]' in un
    assert "tr.offsetHeight>160" in un  # iframe の既定の高さ（150px）では消さない
    assert "readyState==='complete'" in un
    # 2026-12-22 検収：20秒で消すと、体験の画面が出ないまま「利用規約」だけの空白になった。
    # 消さずに「再接続しています」と「再試行」を出す（tests/test_reshitoru_beta_20261222.py）。
    assert "Date.now()-t0>20000" not in un
    assert 'stSpinner' in un


def test_un_remaining_count_shows_every_open():
    # 2026-12-21 ONLEE：体験を開くたびに残りの回数を約3秒出す（使い方が出るときは閉じたあと）
    assert "else setTimeout(showTip,1200);" in UN
    assert "function introDone(){ if(!introShown){introShown=true; ss.set(); setTimeout(showTip,400)} }" in UN
    # 2026-12-23：帯の場所は取ったまま、見せる・隠すだけ（本文が上下しないように）
    assert "cbT=setTimeout(()=>{$('#cntBar').classList.remove('on')},3200)" in UN


def test_un_count_bar_keeps_its_space():
    # 2026-12-23 ONLEE：帯が出て消えるたびに本文が約45px上下していた
    assert '<div class="cntBar" id="cntBar" role="status" aria-live="polite"><div id="cntMsg">' in UN
    assert 'id="cntBar" role="status" aria-live="polite" hidden' not in UN
    assert "$('#cntBar').hidden" not in UN
    assert ".cntBar.on div{visibility:visible;opacity:1" in UN
    assert "visibility:hidden;opacity:0" in UN
