"""Google Play 版（?app=android）の表示と、サイト関連付けファイル。"""

from __future__ import annotations

import json
from pathlib import Path

from deploy import patch_index_html as patch

ROOT = Path(__file__).resolve().parent.parent
FP = ":".join(["AB"] * 32)


def test_assetlinks_needs_a_valid_fingerprint(tmp_path):
    assert patch.build_assetlinks("") == ""
    assert patch.build_assetlinks("not-a-fingerprint") == ""
    assert not patch.write_assetlinks(tmp_path, "kakutei_pro.py", "")
    assert not patch.write_assetlinks(tmp_path, "un_cashflow.py", FP)


def test_assetlinks_names_the_android_package(tmp_path):
    assert patch.write_assetlinks(tmp_path, "kakutei_pro.py", f" {FP.lower()} , {FP}")
    data = json.loads((tmp_path / ".well-known" / "assetlinks.json").read_text("utf-8"))
    target = data[0]["target"]
    assert target["package_name"] == patch.ANDROID_PACKAGE
    assert target["sha256_cert_fingerprints"] == [FP, FP]
    gradle = (ROOT / "android/app/build.gradle").read_text("utf-8")
    assert f'applicationId "{patch.ANDROID_PACKAGE}"' in gradle


def test_android_app_hides_paid_plan_offers():
    src = (ROOT / "kakutei_pro.py").read_text("utf-8")
    assert "def in_android_app()" in src
    assert "if portal_url and not in_android_app():" in src
    manifest = (ROOT / "android/app/src/main/AndroidManifest.xml").read_text("utf-8")
    assert "https://reshitoru.onrender.com/?app=android" in manifest
