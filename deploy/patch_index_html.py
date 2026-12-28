"""Render の URL を直接共有したときのリンクプレビューを整える。

Streamlit がサーバーから最初に返す HTML（streamlit/static/index.html）は
lang="en"・タイトル「Streamlit」で、description や OGP タグがない。
LINE・X・Slack などのプレビューは JavaScript を実行しないため、
https://reshitoru.onrender.com/ などを貼ると「Streamlit」とだけ出ていた
（2026-12-14/15 検収で指摘）。

起動時に APP_FILE に合わせて、その HTML の lang・title・description・
OGP・Twitter カードを書き換える。文言はホーム画面シェル
（docs/index.html, docs/reshitoru/index.html）と同じにそろえる。

2026-12-19 ONLEE 指示：最初に開いたとき、Streamlit の骨組み（灰色の枠）や
暗い画面だけが長く見えて、読み込み中だと分からなかった。同じ HTML の
<body> の先頭に、アプリ名と「読み込み中」の画面（SPLASH）を入れる。
アプリの最初の中身が出たら自動で消える（Streamlit の骨組み
stAppSkeleton・stSkeleton は中身に数えない。2026-12-19 本番で骨組みが
出た時点で消えていたのを直した）。サーバーの起動に時間がかかって
いるときは、その旨も出す。この画面は押せない（下の画面の操作を止めない）。

何度実行しても同じ結果になる（目印コメントで二重挿入を防ぐ）。
書き換えに失敗してもアプリの起動は止めない。
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
from pathlib import Path

MARKER = "<!-- onlee-share-meta -->"
SPLASH_MARKER = "<!-- onlee-boot-splash -->"
SPLASH_MARKER_END = "<!-- /onlee-boot-splash -->"
MARKER_END = "<!-- /onlee-share-meta -->"

SHELL_BASE = "https://onlee0152-bit.github.io/kakutei-mobile"

# ホーム画面に追加したときのアイコン（Streamlit の static フォルダへ置いて
# アプリと同じサーバーから配る。Safari は /apple-touch-icon.png も自動で探す）。
TOUCH_ICON_NAME = "apple-touch-icon.png"
# Google Play 版のパッケージ名（android/app/build.gradle の applicationId と同じ）
ANDROID_PACKAGE = "com.onleeone.reshitoru"
TOUCH_ICON_VERSION = "20261228"
REPO_ROOT = Path(__file__).resolve().parent.parent

APP_META = {
    "kakutei_pro.py": {
        "title": "レシー撮る",
        "description": "レシートを撮影するだけで、仕訳データに。会計ソフト用CSV出力まで一気に。",
        "url": "https://reshitoru.onrender.com/",
        "image": f"{SHELL_BASE}/reshitoru/icons/reshitoru-icon-512.png",
        # 2026-12-28 ONLEE 実機確認: Safari の「ホーム画面に追加」で灰色の「レ」に
        # なっていた（apple-touch-icon がなかった）。同じサーバーから配る。
        "touch_icon": "docs/reshitoru/icons/reshitoru-icon-180.png",
        "splash": {"name": "レシー撮る", "sub": "", "bg": "#F7F4EE", "fg": "#0B2E5C", "mute": "#6B6258", "accent": "#8B6B3D"},
    },
    "un_cashflow.py": {
        "title": "UN｜金持ちのキャッシュフロー",
        "description": (
            "UNスコア・安心の余白（何ヶ月暮らせるか）・税金の取り置きで"
            "お金の流れを見える化するキャッシュフローアプリ"
        ),
        "url": "https://un-cashflow.onrender.com/",
        "image": f"{SHELL_BASE}/icons/icon-512.png",
        "splash": {"name": "UN", "sub": "金持ちのキャッシュフロー", "bg": "#0a1531", "fg": "#f1d89c", "mute": "#b9ae94", "accent": "#d6b062"},
    },
}


def meta_for(app_file: str) -> dict | None:
    return APP_META.get(Path(app_file).name)


def build_meta_block(meta: dict) -> str:
    t = html.escape(meta["title"], quote=True)
    d = html.escape(meta["description"], quote=True)
    u = html.escape(meta["url"], quote=True)
    i = html.escape(meta["image"], quote=True)
    lines = [
        MARKER,
        f'<meta name="description" content="{d}" />',
        '<meta property="og:type" content="website" />',
        '<meta property="og:locale" content="ja_JP" />',
        f'<meta property="og:site_name" content="{t}" />',
        f'<meta property="og:title" content="{t}" />',
        f'<meta property="og:description" content="{d}" />',
        f'<meta property="og:url" content="{u}" />',
        f'<meta property="og:image" content="{i}" />',
        *(
            [
                f'<link rel="apple-touch-icon" sizes="180x180" href="./{TOUCH_ICON_NAME}?v={TOUCH_ICON_VERSION}" />',
                f'<meta name="apple-mobile-web-app-title" content="{t}" />',
            ]
            if meta.get("touch_icon")
            else []
        ),
        '<meta name="twitter:card" content="summary" />',
        f'<meta name="twitter:title" content="{t}" />',
        f'<meta name="twitter:description" content="{d}" />',
        f'<meta name="twitter:image" content="{i}" />',
        MARKER_END,
    ]
    return "\n    ".join(lines)


def build_splash_block(meta: dict) -> str:
    """最初の中身が出るまで見せる「読み込み中」の画面。"""
    sp = meta.get("splash") or {}
    name = html.escape(sp.get("name", meta["title"]), quote=False)
    sub = html.escape(sp.get("sub", ""), quote=False)
    bg, fg = sp.get("bg", "#ffffff"), sp.get("fg", "#111111")
    mute, accent = sp.get("mute", "#666666"), sp.get("accent", "#888888")
    sub_html = f'<div class="ob-sub">{sub}</div>' if sub else ""
    return (
        SPLASH_MARKER
        + '<div id="onlee-boot" role="status" aria-live="polite">'
        + f'<div class="ob-name">{name}</div>{sub_html}'
        + '<div class="ob-dots" aria-hidden="true"><i></i><i></i><i></i></div>'
        + '<div class="ob-msg">読み込み中…</div>'
        + '<div class="ob-slow" hidden>サーバーを起動しています。少し時間がかかることがあります</div>'
        + '<button type="button" class="ob-retry" hidden>再試行</button>'
        + "</div>"
        + "<style>"
        + f"#onlee-boot{{position:fixed;inset:0;z-index:999;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;background:{bg};color:{fg};font-family:'Noto Sans JP',-apple-system,BlinkMacSystemFont,'Hiragino Sans',sans-serif;text-align:center;padding:24px;pointer-events:none;transition:opacity .3s}}"
        + "#onlee-boot.ob-out{opacity:0}"
        + "#onlee-boot .ob-name{font-size:30px;letter-spacing:.2em;font-weight:500}"
        + f"#onlee-boot .ob-sub{{font-size:13px;letter-spacing:.14em;color:{mute}}}"
        + "#onlee-boot .ob-dots{display:flex;gap:8px;margin-top:14px}"
        + f"#onlee-boot .ob-dots i{{width:8px;height:8px;border-radius:50%;background:{accent};animation:obp 1.2s infinite ease-in-out}}"
        + "#onlee-boot .ob-dots i:nth-child(2){animation-delay:.2s}#onlee-boot .ob-dots i:nth-child(3){animation-delay:.4s}"
        + "@keyframes obp{0%,80%,100%{opacity:.25}40%{opacity:1}}"
        + f"#onlee-boot .ob-msg{{font-size:15px;letter-spacing:.12em}}#onlee-boot .ob-slow{{font-size:13px;color:{mute};max-width:22em;line-height:1.7}}"
        + f"#onlee-boot .ob-retry{{pointer-events:auto;margin-top:6px;min-height:44px;padding:0 28px;border-radius:999px;border:1px solid {accent};background:transparent;color:{fg};font:inherit;font-size:15px;letter-spacing:.12em;cursor:pointer}}"
        + "@media (prefers-reduced-motion:reduce){#onlee-boot .ob-dots i{animation:none;opacity:.7}}"
        + "</style>"
        + "<script>(function(){var b=document.getElementById('onlee-boot');if(!b)return;var t0=Date.now();"
        + "function ready(){var c=document.querySelectorAll('[data-testid=\"stMainBlockContainer\"] [data-testid=\"stElementContainer\"]');"
        + "var sk='[data-testid=\"stAppSkeleton\"],[data-testid=\"stSkeleton\"]';"
        + "var any=false;for(var i=0;i<c.length;i++){if(c[i].offsetHeight>0&&!c[i].querySelector(sk)&&!c[i].closest(sk)&&!c[i].querySelector('[data-testid=\"stSpinner\"]')){any=true;break}}"
        # 体験の画面（un_trial / pro_trial）があるときは、その画面が描けて高さが付くまで待つ
        # （先に下の「利用規約」などが出た時点で消すと、体験の画面が出るまで暗い空白が見えた。2026-12-21）
        + "var tr=document.querySelector('iframe[title$=\"un_trial\"],iframe[title$=\"pro_trial\"],iframe[src*=\"un_trial\"],iframe[src*=\"pro_trial\"]');"
        # iframe は中身が高さを知らせるまで、ブラウザ既定の高さ（150px）で描かれる。
        # その間は暗い空白なので、高さが既定より大きくなり、中の画面の読み込みが
        # 終わるまで待つ（2026-12-21 ONLEE：読み込み中のあとに暗い空白が一瞬はさまった）。
        + "if(tr){var ok=false;try{var dd=tr.contentDocument;ok=!dd||dd.readyState==='complete'}catch(e){ok=true}"
        # 体験の画面に高さが付かないまま消すと、下の「利用規約」だけの空白になる
        # （2026-12-22 検収：同じタブで再読み込みすると、空白のまま 90 秒以上）。
        # 消さずに「再接続しています」と「再試行」を出して、押せばもう一度読み込む。
        + "return tr.offsetHeight>160&&ok}return any}"
        + "function slow(){var s=b.querySelector('.ob-slow');if(s)s.hidden=false;"
        + "var el=Date.now()-t0;if(el>15000){var m=b.querySelector('.ob-msg');if(m)m.textContent='再接続しています…';"
        + "if(s)s.textContent='時間がかかっています。「再試行」を押すと、もう一度読み込みます';"
        + "var r=b.querySelector('.ob-retry');if(r&&r.hidden){r.hidden=false;r.onclick=function(){r.disabled=true;r.textContent='読み込み中…';location.reload()}}}}"
        + "var seen=0;"
        + "var iv=setInterval(function(){if(ready()){if(!seen){seen=Date.now();return}if(Date.now()-seen<300)return;"
        + "clearInterval(iv);b.classList.add('ob-out');setTimeout(function(){b.remove()},350);return}seen=0;"
        + "if(Date.now()-t0>8000)slow()},250);"
        # 「戻る」でページが保存された状態から戻ったとき（bfcache）は、サーバーとのつながりが
        # 切れているので、読み込み直して最新の画面にする。
        + "window.addEventListener('pageshow',function(e){if(e.persisted)location.reload()})})();</script>"
        + SPLASH_MARKER_END
    )


def build_assetlinks(fingerprints: str) -> str:
    """Android アプリ（TWA）とこのサイトの関連付け。指紋が無ければ空文字。

    fingerprints は SHA-256 指紋をカンマ区切りで（Play Console の
    「アプリの署名」に出る値と、アップロード鍵の値）。
    """
    values = [f.strip().upper() for f in str(fingerprints or "").split(",") if f.strip()]
    values = [f for f in values if re.fullmatch(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}", f)]
    if not values:
        return ""
    return json.dumps(
        [
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": ANDROID_PACKAGE,
                    "sha256_cert_fingerprints": values,
                },
            }
        ],
        indent=2,
    )


def write_assetlinks(static_dir: Path, app_file: str, fingerprints: str) -> bool:
    """レシー撮るのサーバーに /.well-known/assetlinks.json を置く。"""
    body = build_assetlinks(fingerprints)
    if Path(app_file).name != "kakutei_pro.py" or not body:
        return False
    target = static_dir / ".well-known"
    target.mkdir(parents=True, exist_ok=True)
    (target / "assetlinks.json").write_text(body, encoding="utf-8")
    return True


def patch_html(src: str, meta: dict) -> str:
    """index.html の文字列に lang・title・メタタグを入れて返す。"""
    out = src
    # 以前の挿入分を取り除いてから入れ直す（文言変更にも追従する）
    out = re.sub(
        r"\s*" + re.escape(MARKER) + r".*?" + re.escape(MARKER_END),
        "",
        out,
        flags=re.S,
    )
    out = re.sub(
        r"\s*" + re.escape(SPLASH_MARKER) + r".*?" + re.escape(SPLASH_MARKER_END),
        "",
        out,
        flags=re.S,
    )
    out = re.sub(r'<html\s+lang="[^"]*"', '<html lang="ja"', out, count=1)
    title = html.escape(meta["title"], quote=False)
    out, n = re.subn(r"<title>.*?</title>", f"<title>{title}</title>", out, count=1, flags=re.S)
    block = build_meta_block(meta)
    if n:
        out = re.sub(
            r"(<title>.*?</title>)",
            lambda m: m.group(1) + "\n    " + block,
            out,
            count=1,
            flags=re.S,
        )
    else:
        out = out.replace("</head>", f"    <title>{title}</title>\n    {block}\n  </head>", 1)
    splash = build_splash_block(meta)
    out, n = re.subn(r"(<body[^>]*>)", lambda m: m.group(1) + "\n    " + splash, out, count=1)
    return out


def install_touch_icon(meta: dict, static_dir: Path) -> None:
    """ホーム画面用アイコンを index.html と同じフォルダへ置く（なければ何もしない）。"""
    rel = meta.get("touch_icon")
    if not rel:
        return
    try:
        src = REPO_ROOT / rel
        (static_dir / TOUCH_ICON_NAME).write_bytes(src.read_bytes())
        print(f"[share-meta] {TOUCH_ICON_NAME} を置きました")
    except Exception as exc:  # 起動は止めない
        print(f"[share-meta] {TOUCH_ICON_NAME} を置けませんでした: {exc}", file=sys.stderr)


def streamlit_index_path() -> Path:
    import importlib.util

    spec = importlib.util.find_spec("streamlit")
    if spec is None or not spec.origin:
        raise FileNotFoundError("streamlit が見つかりません")
    return Path(spec.origin).parent / "static" / "index.html"


def main(argv: list[str]) -> int:
    app_file = argv[1] if len(argv) > 1 else os.environ.get("APP_FILE", "")
    meta = meta_for(app_file)
    if meta is None:
        print(f"[share-meta] {app_file!r} は対象外のためスキップ")
        return 0
    try:
        path = Path(argv[2]) if len(argv) > 2 else streamlit_index_path()
        src = path.read_text(encoding="utf-8")
        new = patch_html(src, meta)
        if new != src:
            path.write_text(new, encoding="utf-8")
        install_touch_icon(meta, path.parent)
        write_assetlinks(path.parent, app_file, os.environ.get("ANDROID_CERT_SHA256", ""))
        print(f"[share-meta] {path} を {meta['title']} 用に更新")
    except Exception as exc:  # 起動は止めない
        print(f"[share-meta] 更新できませんでした: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
