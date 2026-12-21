"""UN の登録なし体験を新しい体験画面（components/un_trial）に置き換えた件（2026-12-18）。

ONLEE 指示：アプリの体験を新しい体験画面に置き換える。UN の体験は
AI の読み取りなし（サンプルと手入力だけ）。サンプル・手入力・写真を
見ながらの入力は、同じ画面の中で進める（別ページへ移らない）。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UN = (ROOT / "un_cashflow.py").read_text(encoding="utf-8")
COMP = ROOT / "components" / "un_trial"
HTML = (COMP / "index.html").read_text(encoding="utf-8")
PAGES = (ROOT / "docs" / "trial" / "un" / "index.html").read_text(encoding="utf-8")
PAGES_PRO = (ROOT / "docs" / "trial" / "reshitoru" / "index.html").read_text(encoding="utf-8")
PRO = (ROOT / "kakutei_pro.py").read_text(encoding="utf-8")


def _fn(name, next_name):
    i = UN.index(f"def {name}(")
    j = UN.index(f"def {next_name}(", i)
    return UN[i:j]


def _script(html):
    return re.search(r'<script type="module">(.*)</script>', html, re.S).group(1)


def test_guest_view_uses_the_trial_component():
    i = UN.index("def _render_un_guest_demo(")
    fn = UN[i:UN.index("remember_referral_code()", i)]
    assert 'component(key="un_trial", default=None)' in fn
    assert "_un_guest_trial_handle(event)" in fn
    # 以前の説明カード（4枚の手順）は使わない
    assert "un_guest_salary" not in UN and "_un_guest_step" not in UN
    assert "un-guest-card" not in UN
    assert 'declare_component("un_trial"' in UN


def test_component_files_exist():
    for name in ("index.html", "img/icon-192.png", "img/icon-512.png",
                 "img/intro1.jpg", "img/intro3.jpg", "img/receipt.svg"):
        assert (COMP / name).is_file(), name
    # 部品の中から外のページ・別のサイトへは移らない
    assert "../../" not in HTML
    assert "onrender.com" not in HTML
    assert "<a " not in HTML


def test_no_ai_reading_in_un_trial():
    # 自動の読み取りはサンプルだけ。自分の写真は見ながら手で入れる。
    s = _script(HTML)
    assert "fetch(" not in s and "XMLHttpRequest" not in s
    assert "サンプルで試す" in HTML and "手で入力する" in HTML
    assert "写真を見ながら入力" in s
    assert "サンプルです。回数は使っていません" in s


def test_same_flow_inside_the_component():
    # 計算・記録・給料日・ごほうびは、もとの体験ページの中身のまま
    s = _script(HTML)
    for part in ("function calc()", "const GOALS=", "const CATS=", "/* ---------- payday ---------- */",
                 "/* ---------- record ---------- */", "const KEY='un.trial.v1';"):
        assert part in s, part
    for view in ('id="v-home"', 'id="v-record"', 'id="v-payday"', 'id="mLimit"', 'id="mIntro"'):
        assert view in HTML


def test_public_trial_pages_send_people_to_the_in_app_trial():
    # 2026-12-18：体験はアプリの中に一本化。公開ページはアプリの体験へ送るだけ。
    for page, url in ((PAGES, "https://un-cashflow.onrender.com/?trial=1"),
                      (PAGES_PRO, "https://reshitoru.onrender.com/?trial=1")):
        assert f'content="0; url={url}"' in page
        assert f'location.replace("{url}")' in page
        assert f'href="{url}"' in page
        assert "<input" not in page
    assert not (ROOT / "docs" / "trial" / "un" / "img").exists()
    assert not (ROOT / "docs" / "trial" / "reshitoru" / "img").exists()


def test_trial_link_opens_guest_view_once():
    for src, done, view in ((UN, "_un_trial_link_done", "_un_entry_view"),
                            (PRO, "_pro_trial_link_done", "_pro_entry_view")):
        i = src.index('st.query_params.get("trial") == "1"')
        block = src[i:i + 300]
        assert f'not st.session_state.get("{done}")' in block
        assert f'st.session_state["{done}"] = True' in block
        assert f'st.session_state["{view}"] = "guest"' in block


def test_app_only_receives_login_or_signup():
    s = _script(HTML)
    assert s.count("streamlit:setComponentValue") == 1
    assert "data-act=\"login\"" in HTML and "data-act=\"signup\"" in HTML
    fn = _fn("_un_guest_trial_handle", "_render_un_guest_demo")
    assert 'kind in ("login", "signup")' in fn
    assert '_un_trial_done' in fn
    # 記録・クラウドには触れない
    for bad in ("sb_", "insert", "upsert", "records"):
        assert bad not in fn, bad


def test_limit_sheet_offers_login_and_signup():
    i = HTML.index('id="mLimit"')
    j = HTML.index("</div>\n</div>", i)
    sheet = HTML[i:j]
    assert 'data-act="login"' in sheet and 'data-act="signup"' in sheet


def test_frame_layout_inside_app():
    # アプリの中では画面に固定できないため、重ねる画面とトーストは見えている位置に出す
    s = _script(HTML)
    assert "streamlit:componentReady" in s and "streamlit:setFrameHeight" in s
    assert "visibleTop()+12" in s
    assert "toastTop()" in s
    assert ".ov{position:absolute" in HTML
    # 下のメニューはヘッダーのすぐ下
    assert HTML.index('<nav class="bottom"') < HTML.index("<main>")


def test_entry_buttons_unchanged():
    fn = _fn("_un_newcomer_buttons", "_un_trial_component")
    assert 'key="un_entry_open_guest"' in fn
    assert 'st.session_state["_un_entry_view"] = "guest"' in fn


def test_hajimeru_goes_to_the_first_screen():
    # 2026-12-18 ONLEE：使い方の最後の「はじめる」で体験の最初の画面へ
    assert "close($('#mIntro')); go(S.saved?'home':'payday');" in HTML
    pro = (ROOT / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
    assert "if (i >= LAST) { closeIntro(); if (!S.pending) show('home'); return; }" in pro
    # 1枚目のスキップは閉じるだけ（2枚目からは「戻る」。2026-12-19）
    assert "if(cur===0) close($('#mIntro')); else slideTo(cur-1);" in HTML
    assert "if (i === 0) return closeIntro();" in pro


def test_intro_card_is_centered_and_no_band_above_trial():
    # 2026-12-18 ONLEE：使い方のカードを画面の縦の真ん中へ、体験画面の上の空白をなくす
    pro = (ROOT / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
    assert "function center(o)" in HTML and "if(id==='mIntro') center(o);" in HTML
    assert "function center(o)" in pro and "if (id === 'oIntro') center(o);" in pro
    # ほかのシートは今までどおり（見えている位置の上から12px）
    assert "visibleTop()+12" in HTML
    for app, comp in (("un_cashflow.py", "un_trial"), ("kakutei_pro.py", "pro_trial")):
        src = (ROOT / app).read_text(encoding="utf-8")
        assert f'[data-testid="stVerticalBlock"]:has(iframe[title$="{comp}"])' in src
        assert f'[data-testid="stMainBlockContainer"]:has(iframe[title$="{comp}"])' in src


def test_intro_hides_trial_behind_and_has_a_title():
    # 2026-12-18 ONLEE：使い方の下に体験の画面が透けないように、上にタイトルを置く
    pro = (ROOT / "components" / "pro_trial" / "index.html").read_text(encoding="utf-8")
    assert "body.intro #app{display:none}" in pro and "#oIntro{background:var(--bg)}" in pro
    assert '<div class="ititle"><img src="img/icon-192.png" alt=""><span>レシー撮る</span>' in pro
    assert "if (id === 'oIntro') document.body.classList.add('intro');" in pro
    assert "if (id === 'oIntro') document.body.classList.remove('intro');" in pro
    assert "body.intro>header,body.intro>nav,body.intro>main,body.intro>.cntBar{display:none}" in HTML
    assert '<div class="ititle"><b>UN</b><span>金持ちのキャッシュフロー</span></div>' in HTML
    assert "document.body.classList.toggle('intro',id==='mIntro')" in HTML
    assert "if(o.id==='mIntro') document.body.classList.remove('intro');" in HTML
