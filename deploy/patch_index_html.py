"""Render の URL を直接共有したときのリンクプレビューを整える。

Streamlit がサーバーから最初に返す HTML（streamlit/static/index.html）は
lang="en"・タイトル「Streamlit」で、description や OGP タグがない。
LINE・X・Slack などのプレビューは JavaScript を実行しないため、
https://reshitoru.onrender.com/ などを貼ると「Streamlit」とだけ出ていた
（2026-12-14/15 検収で指摘）。

起動時に APP_FILE に合わせて、その HTML の lang・title・description・
OGP・Twitter カードを書き換える。文言はホーム画面シェル
（docs/index.html, docs/reshitoru/index.html）と同じにそろえる。

何度実行しても同じ結果になる（目印コメントで二重挿入を防ぐ）。
書き換えに失敗してもアプリの起動は止めない。
"""

from __future__ import annotations

import html
import os
import re
import sys
from pathlib import Path

MARKER = "<!-- onlee-share-meta -->"
MARKER_END = "<!-- /onlee-share-meta -->"

SHELL_BASE = "https://onlee0152-bit.github.io/kakutei-mobile"

APP_META = {
    "kakutei_pro.py": {
        "title": "レシー撮る",
        "description": "レシートを撮影するだけで、仕訳データに。会計ソフト用CSV出力まで一気に。",
        "url": "https://reshitoru.onrender.com/",
        "image": f"{SHELL_BASE}/reshitoru/icons/reshitoru-icon-512.png",
    },
    "un_cashflow.py": {
        "title": "UN｜金持ちのキャッシュフロー",
        "description": (
            "UNスコア・安心の余白（何ヶ月暮らせるか）・税金の取り置きで"
            "お金の流れを見える化するキャッシュフローアプリ"
        ),
        "url": "https://un-cashflow.onrender.com/",
        "image": f"{SHELL_BASE}/icons/icon-512.png",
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
        '<meta name="twitter:card" content="summary" />',
        f'<meta name="twitter:title" content="{t}" />',
        f'<meta name="twitter:description" content="{d}" />',
        f'<meta name="twitter:image" content="{i}" />',
        MARKER_END,
    ]
    return "\n    ".join(lines)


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
    return out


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
        print(f"[share-meta] {path} を {meta['title']} 用に更新")
    except Exception as exc:  # 起動は止めない
        print(f"[share-meta] 更新できませんでした: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
