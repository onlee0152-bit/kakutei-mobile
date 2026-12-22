"""レシー撮る ベータ先行公開前の修正（2026-12-22 夜の検収）。

1. 同じタブで再読み込みすると空白のまま戻らない
2. CSV を保存できたか分からない
3. 体験の回数制限が使い方の最後にしか出ない
4. 残り回数が見えない
5. ベータ版・先行公開・正式版の時期がどこにも書かれていない
（後回しでよい項目のうち、保存ファイル名の日時を日本時間にした）
動きの確認は jsdom（ブラウザの代わり）で別に行った。ここでは仕組みが残っていることを確かめる。
"""
import ast
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "deploy"))
import patch_index_html as p  # noqa: E402

TRIAL = (REPO / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
PRO = (REPO / "kakutei_pro.py").read_text(encoding="utf-8")
FIXTURE = "<html><head><title>Streamlit</title></head><body><div id=\"root\"></div></body></html>"


# --- 1. 再読み込み ---------------------------------------------------------

def test_trial_retries_handshake_until_first_render():
    assert "function hello()" in TRIAL
    assert "send('streamlit:componentReady', {apiVersion: 1});" in TRIAL
    assert "if (gotRender || helloTries >= 40) return;" in TRIAL
    # 準備の知らせは hello() の中だけ（1回きりの送信は残さない）
    assert TRIAL.count("streamlit:componentReady") == 1


def test_trial_resends_height_on_every_render():
    body = TRIAL[TRIAL.index("function onRender(args) {"):]
    head = body[: body.index("S.args = args;")]
    assert "gotRender = true;" in head and "lastH = -1;" in head


def test_splash_keeps_covering_and_offers_retry_instead_of_blank():
    pro = p.patch_html(FIXTURE, p.meta_for("kakutei_pro.py"))
    assert "Date.now()-t0>20000" not in pro
    assert "return tr.offsetHeight>160&&ok}return any}" in pro
    assert "再接続しています…" in pro
    assert 'class="ob-retry" hidden>再試行</button>' in pro
    assert "pointer-events:auto" in pro  # 画面全体は押せないまま、ボタンだけ押せる
    assert "location.reload()" in pro


def test_splash_reloads_when_coming_back_from_page_cache():
    pro = p.patch_html(FIXTURE, p.meta_for("kakutei_pro.py"))
    assert "window.addEventListener('pageshow',function(e){if(e.persisted)location.reload()})" in pro


# --- 2. 保存 ---------------------------------------------------------------

def test_save_uses_download_on_computers_and_share_on_phones():
    assert "var MOBILE = IOS || /Android/i.test(navigator.userAgent || '');" in TRIAL
    assert "if (MOBILE && navigator.canShare && navigator.canShare({files: [file]}))" in TRIAL
    assert "if (file && MOBILE && navigator.canShare)" in TRIAL


def test_save_shows_progress_done_and_failure():
    assert 'id="saveMsg" role="status" aria-live="polite"' in TRIAL
    for text in ("保存しています…", "をダウンロードしました。ダウンロードフォルダを確かめてください。",
                 "を共有しました。", "保存をやめました。", "保存できませんでした。「CSVをコピー」をお使いください。"):
        assert text in TRIAL, text


# --- 3・4. 回数 -------------------------------------------------------------

def test_limit_is_on_first_intro_card_and_rules_card_stays_last():
    slides = re.findall(r'<div class="slide">(.*?)</div></div>\n', TRIAL)
    assert "撮る・選ぶ" in slides[0] and 'id="rLimit0"' in slides[0]
    assert "体験について" in TRIAL.split('<div class="slide">')[4]


def test_remaining_count_lives_in_one_bar():
    assert '<span class="cl" id="cntLeft">' in TRIAL
    assert "'体験の読み取り あと<span class=\"n\">' + left + '</span>回'" in TRIAL
    # 最初の画面は「3回まで」（上限）だけで、残り回数は出さない
    assert "（あと<span class=\"n\">" not in TRIAL
    assert "回まで読み取れます" in TRIAL


# --- 5. ベータ ---------------------------------------------------------------

def test_beta_label_in_trial_entry_and_terms():
    assert "<b>ベータ版（先行公開）</b>・正式版は2027年1月" in TRIAL
    assert 'PRO_BETA_NOTE = "ベータ版（先行公開）です。正式版は2027年1月に公開予定です。"' in PRO
    assert 'st.caption(f"「レシー撮る」は{PRO_BETA_NOTE}")' in PRO
    entry = PRO[PRO.index("def render_free_entry"):]
    assert 'if st.session_state.get("_pro_entry_view") != "guest":\n        render_pro_beta_note()' in entry


# --- 後回し項目：ファイル名は日本時間 -----------------------------------------

def test_file_names_use_japan_time():
    assert 'datetime.now().strftime("%Y%m%d_%H%M")' not in PRO
    tree = ast.parse(PRO)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_file_stamp")
    ns = {"datetime": datetime, "_JST": timezone(timedelta(hours=9))}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "k", "exec"), ns)
    want = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d_%H")
    assert ns["_file_stamp"]().startswith(want)


# --- 再検収（2026-12-22 20:03）：同じタブの再読み込みで戻らない、の本当の原因 ---------
# Streamlit は部品の高さが届くまで iframe を height="0" で置く。アプリの CSS が
# 「高さ 0 の iframe を含む枠」を隠していたため、体験の画面の中身が 0 と測られ、
# 0 は送られず（前回と同じ値）、隠れたまま戻らなかった。新しいタブでは使い方の
# カード（+24px）が先に高さを送るので出ていた。実際の Chrome で、隠すと中身が 0、
# 外すと 900 と測れることを確かめた。

def test_zero_height_hide_rule_skips_trial_frame():
    assert '[data-testid="stElementContainer"]:has(iframe[height="0"]),' not in PRO
    assert ':has(iframe[height="0"]:not([title$="pro_trial"]):not([src*="pro_trial"]))' in PRO


def test_trial_never_reports_zero_height():
    assert "var h = Math.max($('app').offsetHeight, 120);" in TRIAL
    assert "var lastH = -1;" in TRIAL
    assert "lastH = 0;" not in TRIAL
