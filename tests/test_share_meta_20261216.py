"""Render の URL を直接共有したときのリンクプレビュー（2026-12-16）。

Streamlit が最初に返す HTML は lang="en"・タイトル「Streamlit」で、
description・OGP がなかった。起動時に deploy/patch_index_html.py で
アプリごとに書き換える。fixture は streamlit==1.68.0 の static/index.html。
"""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))

import patch_index_html as p  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "streamlit_1_68_index.html").read_text(encoding="utf-8")
START_SH = (ROOT / "deploy" / "start.sh").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "app_file,title,shell",
    [
        ("kakutei_pro.py", "レシー撮る", "docs/reshitoru/index.html"),
        ("un_cashflow.py", "UN｜金持ちのキャッシュフロー", "docs/index.html"),
    ],
)
def test_patched_html_has_japanese_title_and_ogp(app_file, title, shell):
    out = p.patch_html(FIXTURE, p.meta_for(app_file))
    assert '<html lang="ja">' in out
    assert '<html lang="en">' not in out
    assert f"<title>{title}</title>" in out
    assert "<title>Streamlit</title>" not in out
    for key in ("og:title", "og:description", "og:image", "og:url", "og:type"):
        assert f'property="{key}"' in out
    assert 'name="description"' in out
    assert 'name="twitter:card"' in out
    # 文言はホーム画面シェルと同じ
    shell_html = (ROOT / shell).read_text(encoding="utf-8")
    meta = p.meta_for(app_file)
    assert meta["description"] in shell_html
    assert meta["image"] in shell_html
    # メタタグは <head> の中
    assert out.index('property="og:title"') < out.index("</head>")
    # Streamlit 本体の読み込みはそのまま
    assert "./static/js/index." in out


def test_patch_is_idempotent():
    meta = p.meta_for("kakutei_pro.py")
    once = p.patch_html(FIXTURE, meta)
    twice = p.patch_html(once, meta)
    assert once == twice
    assert twice.count('property="og:title"') == 1


def test_switching_app_replaces_previous_block():
    once = p.patch_html(FIXTURE, p.meta_for("kakutei_pro.py"))
    other = p.patch_html(once, p.meta_for("un_cashflow.py"))
    assert other.count('property="og:title"') == 1
    assert "UN｜金持ちのキャッシュフロー" in other
    assert "<title>レシー撮る</title>" not in other


def test_unknown_app_is_skipped(tmp_path):
    f = tmp_path / "index.html"
    f.write_text(FIXTURE, encoding="utf-8")
    assert p.main(["x", "kakutei_mobile.py", str(f)]) == 0
    assert f.read_text(encoding="utf-8") == FIXTURE


def test_cli_rewrites_file(tmp_path):
    f = tmp_path / "index.html"
    f.write_text(FIXTURE, encoding="utf-8")
    subprocess.run(
        [sys.executable, str(ROOT / "deploy" / "patch_index_html.py"), "un_cashflow.py", str(f)],
        check=True,
    )
    assert "<title>UN｜金持ちのキャッシュフロー</title>" in f.read_text(encoding="utf-8")


def test_missing_file_does_not_fail(tmp_path):
    assert p.main(["x", "kakutei_pro.py", str(tmp_path / "nope.html")]) == 0


def test_start_sh_runs_patch_before_streamlit_without_stopping_startup():
    lines = [l for l in START_SH.splitlines() if not l.lstrip().startswith("#")]
    body = "\n".join(lines)
    assert 'python3 deploy/patch_index_html.py "${APP_FILE}" || true' in body
    assert body.index("patch_index_html.py") < body.index("streamlit run")
