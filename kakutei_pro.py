import base64
import csv
import hashlib
import html
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from PIL import Image, ImageOps

import usage_count
from receipt_scan import scan_photo

# iPhone の写真ライブラリの HEIC を、サーバーが起動した直後から開けるようにする
# （2026-12-17 ONLEE）。これまでは体験の画面を一度通るまで HEIC を開けず、
# 本番では HEIC が元の大きさのまま保存されることがあった。開けると
# optimize_image が長い辺 1200px の JPEG にする。pillow-heif が無い環境では
# これまでどおり（HEIC は元のまま）。
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from un_common import (
    ACCOUNT_CATEGORIES,
    MEMBERSHIP_MONITOR,
    MEMBERSHIP_PASSCODE,
    MEMBERSHIP_STRIPE,
    MEMBERSHIP_TRIAL,
    DETAIL_CSV_COLUMNS,
    EMAIL_CONFIRMATION_SENT_MESSAGE,
    EMAIL_NOT_CONFIRMED_MESSAGE,
    TAX_RATE_LABELS,
    TAX_RATE_UNKNOWN,
    coerce_tax_rate,
    tax_rate_label,
    auth_error_hint,
    base_css,
    build_detail_csv,
    build_recover_endpoint,
    build_share_button,
    build_summary_csv,
    classify_cf_attribute,
    clean_text,
    classify_membership,
    assign_edited_record_hashes,
    dedupe_row_hashes,
    email_confirmation_state,
    ios_download_note,
    is_already_registered_error,
    is_email_not_confirmed_error,
    is_rate_limit_error,
    MARKETING_EMAIL_CONSENT_LABEL,
    page_language_script,
    TERMS_CONSENT_LABEL,
    legal_markdown,
    signup_consent_error,
    signup_consent_metadata,
    make_row_hash,
    normalize_date,
    ocr_error_is_busy,
    parse_yen,
    records_signature,
    safe_email_html,
    transaction_patch_payload,
)
from un_billing import (
    APP_RESHITORU,
    configured_price_ids,
    lookup_billing_subscription,
    membership_status_label,
    render_cancellation_controls,
    render_checkout_offer,
)
from un_receipt import (
    JOURNAL_CSV_FORMATS,
    analyze_receipt_bytes,
    analyze_receipts_parallel,
    build_journal_csv,
    build_store_category_hints,
    MIXED_RATE_MARK,
    inclusive_tax_amount,
    is_split_followup,
    locate_receipts,
    journal_block_reason,
    split_note,
    split_receipt,
    next_record_hash,
    normalize_receipt,
    receipt_to_record,
)
from un_referral import (
    APP_RESHITORU as REFERRAL_APP,
    APP_VIEW_INVITE_BANNER,
    FREE_MONTHLY_LIMIT,
    PAID_MONTHLY_LIMIT,
    ReferralUnavailable,
    apply_stripe_reward,
    bump_monthly_usage,
    card_body,
    card_title,
    claim as claim_referral,
    claim_message,
    confirm as confirm_referral,
    confirm_ready,
    count_registered_this_month,
    credit_amount_yen,
    customer_outstanding_credit_yen,
    decide_reward_mode,
    fetch_status as fetch_referral_status,
    is_monthly_limit_reached,
    is_valid_code,
    mark_reward_applied,
    monthly_free_badge_text,
    monthly_limit_reached_text,
    monthly_status_text,
    normalize_code,
    normalize_monthly_usage,
    referral_link,
    share_targets,
    trial_active,
    trial_label,
    trial_summary,
)
from un_session import (
    capture_auth_fragment,
    forget_pending_deletes,
    is_expired_refresh_error,
    keep_session_cookie,
    mark_session_cookie_deleted,
    read_cookies,
    read_text_cookie,
    refresh_from_cookie,
    pop_recovery_done_note,
    render_pending_deletes,
    render_recovery_password_form,
    write_text_cookie,
)

try:
    import stripe
except ImportError:
    stripe = None

_JST = timezone(timedelta(hours=9))


def _file_stamp() -> str:
    """保存ファイル名の日時（日本時間）。サーバーは UTC なので、そのままだと
    日本時間 19:34 が「1034」になっていた（2026-12-22 検収）。"""
    return datetime.now(_JST).strftime("%Y%m%d_%H%M")


def _page_icon():
    """レシー撮るのアイコン画像。読めなければ文字アイコンにフォールバック。"""
    try:
        return Image.open(
            Path(__file__).resolve().parent / "assets" / "reshitoru-icon-512.png"
        )
    except Exception:
        return "レ"


st.set_page_config(
    page_title="レシー撮る",
    page_icon=_page_icon(),
    layout="centered",
    initial_sidebar_state="collapsed",
)

# 文字サイズの基準（本文 16px / 補足 13〜14px / 見出し 20px / タップ 44px）は
# un_common.base_css() に一本化。ここでは色・余白・カードの形だけを足す。
st.markdown(base_css(), unsafe_allow_html=True)


@st.cache_data(show_spinner=False)
def _pro_hero_data_uri(max_width: int = 1000, quality: int = 82) -> str:
    """入口の写真を CSS に埋め込む data URI（Pro は昼の入口 1 枚だけ）。"""
    path = Path(__file__).resolve().parent / "assets" / "hero" / "hero-pro.png"
    legacy = Path(__file__).resolve().parent / "assets" / "hero" / "hero-pro-receipt.jpg"
    image_path = path if path.exists() else legacy
    if not image_path.exists():
        return ""
    try:
        image = Image.open(image_path).convert("RGB")
        if image.width > max_width:
            height = int(round(image.height * max_width / image.width))
            image = image.resize((max_width, height), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        return ""



@st.cache_data(show_spinner=False)
def _pro_logo_data_uri(kind: str) -> str:
    """メインロゴ（縦型／横型）を data URI で返す。読めなければ空文字。"""
    path = (
        Path(__file__).resolve().parent
        / "assets"
        / f"reshitoru-logo-{kind}.png"
    )
    try:
        return "data:image/png;base64," + base64.b64encode(
            path.read_bytes()
        ).decode("ascii")
    except Exception:
        return ""


def _pro_logo_html(kind: str, css_class: str, fallback_html: str) -> str:
    """ロゴ画像の HTML。画像が読めない場合は従来の文字表示に落とす。"""
    uri = _pro_logo_data_uri(kind)
    if not uri:
        return fallback_html
    return f'<img class="{css_class}" src="{uri}" alt="レシー撮る">'


_PRO_THEME_CSS = """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@500;700&family=Noto+Sans+JP:wght@300;400;500;700&display=swap');
    html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {
        background-color: #F7F4EE !important;
        color: #221E19;
        font-family: "Noto Sans JP", -apple-system, BlinkMacSystemFont, "Hiragino Sans", sans-serif !important;
    }
    [data-testid="stHeader"],
    [data-testid="stToolbar"],
    [data-testid="stDecoration"],
    [data-testid="stStatusWidget"],
    [data-testid="stAppDeployButton"],
    [data-testid="stSidebar"],
    [data-testid="stSidebarCollapsedControl"],
    [data-testid="stExpandSidebarButton"],
    [data-testid="stSidebarCollapseButton"],
    [data-testid="stSidebarResizer"],
    #MainMenu,
    footer {
        display: none !important;
    }
    /* ログイン直後の画面が一段階クローズアップして見えないよう、
       共通基準から本文・見出し・数字だけを少し落とす。注記は13pxを
       下限にし、入力欄は下で16pxに固定してiOSの自動拡大を防ぐ。 */
    :root {
        --un-fs-body: 15px;
        --un-fs-label: 15px;
        --un-fs-caption: 14px;
        --un-fs-note: 13px;
        --un-fs-tab: 14px;
        --un-fs-section: 17px;
        --un-fs-heading: 19px;
        --un-fs-title: 21px;
        --un-fs-subnumber: 22px;
        --un-fs-number: 36px;
        --un-lh-body: 1.62;
        --un-lh-small: 1.55;
    }
    .block-container {
        max-width: 680px !important;
        margin-inline: auto !important;
        padding: 0.35rem 1.25rem 1.25rem !important;
    }
    [data-testid="stAppViewContainer"] input,
    [data-testid="stAppViewContainer"] textarea,
    [data-testid="stAppViewContainer"] [data-baseweb="select"] div[role="button"] {
        font-size: 16px !important;
    }
    /* 高さ0の埋め込み（CSS・JS補助）は場所を取らない。
       そのまま置くと要素間の gap だけが積み上がり、上部や
       トグルと撮影ボタンの間に理由のない空白ができる。 */
    [data-testid="stElementContainer"]:has(style),
    /* 体験の画面（pro_trial）は外す。Streamlit は部品の高さが届くまで iframe を
       height="0" で置くため、ここで隠すと中の画面の高さが 0 と測られ、高さ 0 の
       まま隠れ続けていた（2026-12-22 再検収：同じタブの再読み込みで戻らない）。 */
    [data-testid="stElementContainer"]:has(iframe[height="0"]:not([title$="pro_trial"]):not([src*="pro_trial"])),
    [data-testid="stElementContainer"]:has(iframe[title$="un_session_storage"]),
    [data-testid="stElementContainer"]:has(iframe[src*="un_session_storage"]) {
        display: none !important;
    }
    /* 縦のリズム：主要ブロックの間隔は均一に保ちつつ、1画面に収まる
       よう詰める（余白は最小限。個別マージンもこの gap に寄せる）。 */
    .block-container > [data-testid="stVerticalBlock"],
    .block-container > div > [data-testid="stVerticalBlock"] {
        gap: 0.95rem !important;
    }
    /* 登録なし体験の画面の上に空白を作らない（2026-12-18 ONLEE）。
       体験の前にある高さ0の部品（Cookie・スクロール用）の間隔だけが
       積み上がって、体験画面が下に押されていた。 */
    [data-testid="stMainBlockContainer"]:has(iframe[title$="pro_trial"]),
    [data-testid="stMainBlockContainer"]:has(iframe[src*="pro_trial"]) {
        padding-top: 0 !important;
    }
    [data-testid="stVerticalBlock"]:has(iframe[title$="pro_trial"]),
    [data-testid="stVerticalBlock"]:has(iframe[src*="pro_trial"]) {
        gap: 0 !important;
    }
    /* 文字サイズは共通変数を参照し、上の :root で一段階だけ落とす。
       タップ領域は共通基準の44px以上を維持する。 */
    /* --- アップローダは「日本語のボタン1つ」だけにする ---
       ラベル（同じ言葉の見出し）と英語の説明文は、ボタンと重複するので出さない。 */
    [data-testid="stFileUploader"] label[data-testid="stWidgetLabel"],
    [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzoneInstructions"] {
        display: none !important;
    }
    [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"] {
        border: none !important;
        background: transparent !important;
        padding: 0 !important;
        min-height: 0 !important;
        width: 100% !important;
        max-width: 100% !important;
        /* Streamlit 1.68 のドロップゾーンは横並び flex で、ボタンは
           nowrap の span に包まれる。ボタンの width:100% はその span
           基準になるため、デスクトップ幅では左寄せの小さいボタンに
           なっていた。縦積み＋stretch にして span ごと全幅にする。 */
        flex-direction: column !important;
        align-items: stretch !important;
        gap: 0 !important;
    }
    [data-testid="stFileUploader"] section[data-testid="stFileUploaderDropzone"] > span {
        display: block !important;
        width: 100% !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn],
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *),
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        font-size: 0 !important;
        line-height: 0 !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn] > *,
    [data-testid="stFileUploader"] button[data-pro-btn] svg,
    [data-testid="stFileUploader"] button[data-pro-btn] span,
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > *,
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) > * {
        display: none !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn]::after,
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after,
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        display: inline-block;
        font-size: var(--un-fs-body) !important;
        line-height: 1.4 !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="camera"]::after,
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        content: "撮影";
    }
    [data-testid="stFileUploader"] button[data-pro-btn="upload"]::after,
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        content: "画像・PDFを選択";
    }
    /* --- メイン画面のアクション統一（撮影・画像選択・出力） ---
       高さ 3.5rem・角丸 14px・全幅にそろえる。撮影＝1次（濃い塗り）、
       画像・PDFを選択＝2次（白＋線）。ボタンはウィジェット key の
       st-key- クラスで見分ける（JS の data-pro-btn 付けが遅れても
       英語の Upload が露出しないよう、CSS だけで完結させる）。 */
    [data-testid="stFileUploader"] button[data-pro-btn="camera"],
    [data-testid="stFileUploader"] button[data-pro-btn="upload"],
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *),
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        width: 100% !important;
        min-height: 3.25rem !important;
        padding: 0.72rem 1rem !important;
        border-radius: 14px !important;
        box-shadow: none !important;
        justify-content: center;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="camera"],
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        background: #211D19 !important;
        border: 1px solid #211D19 !important;
        min-height: 3.6rem !important;
        box-shadow: 0 6px 16px rgba(33, 29, 25, 0.22) !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="camera"]::after,
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        color: #FBF9F5 !important;
        font-size: 1.06rem !important;
        font-weight: 700;
        letter-spacing: 0.04em;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="upload"],
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        background: #FFFFFF !important;
        border: 1px solid #D8D2C4 !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn="upload"]::after,
    [class*="st-key-up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *)::after {
        color: #221E19 !important;
        font-weight: 600;
    }

    /* --- 会員バッジ（上品なゴールド） --- */
    .un-member-badge {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        padding: 3px 11px;
        border-radius: 999px;
        border: 1px solid rgba(176, 141, 87, 0.55);
        background: rgba(176, 141, 87, 0.08);
        color: #8c6b3b;
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: var(--un-fs-note);
        letter-spacing: 0.14em;
        text-transform: uppercase;
    }
    .member-row {
        margin: 4px 0 2px;
    }
    .account-line {
        font-size: var(--un-fs-caption);
        color: #4E463C;
        line-height: 1.7;
        padding: 2px 0 4px;
    }
    .un-email {
        color: inherit;
        text-decoration: none;
        pointer-events: none;
        cursor: text;
        -webkit-user-select: text;
        user-select: text;
    }
    [data-testid="stCaptionContainer"] a {
        color: #4E463C !important;
        text-decoration: underline dotted !important;
        font-size: var(--un-fs-caption) !important;
    }

    /* --- ヒーロー（オフホワイト＋細い線の落ち着いた導入） --- */
    .pro-hero {
        background: #FFFFFF;
        color: #221E19;
        padding: 14px 16px 12px;
        border-radius: 22px;
        margin-bottom: 0;
        border: 1px solid #EAE5DC;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.03);
    }
    .pro-brand {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: var(--un-fs-note);
        letter-spacing: 0.22em;
        color: #8C6B3B;
        text-transform: uppercase;
        margin-bottom: 8px;
    }
    .pro-title {
        font-size: var(--un-fs-title);
        font-weight: 700;
        letter-spacing: 0.02em;
        margin: 0;
        color: #1A1512;
    }
    .pro-sub {
        font-size: var(--un-fs-body);
        color: #4E463C;
        margin-top: 8px;
        line-height: 1.7;
        letter-spacing: 0.01em;
    }
    /* 会員状態は1行のコンパクトなバーに圧縮する（バッジと文句が
       折り返して大きな楕円になり、右側が空く形にしない）。 */
    .pro-status {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: nowrap;
        background: #F2EFE9;
        border: 1px solid #E7E2D9;
        border-radius: 14px;
        padding: 7px 12px;
        max-width: 100%;
        min-height: 38px;
        box-sizing: border-box;
    }
    .pro-hero .pro-status {
        margin-top: 10px;
    }
    /* メイン画面：トップバーのロゴと STANDARD バーの間を少し空ける */
    .pro-status-main {
        margin-top: 14px;
    }
    /* 出力ページ：STANDARDバーとは空け、件数・合計は数字に寄せる */
    .pro-export-summary {
        display: flex;
        gap: 28px;
        margin-top: 22px;
        align-items: baseline;
    }
    .pro-export-summary .lbl {
        font-size: var(--un-fs-label);
        color: #4E463C;
        margin-right: 6px;
    }
    .pro-export-summary .val {
        font-size: var(--un-fs-subnumber);
        font-weight: 700;
        color: #221E19;
        font-variant-numeric: tabular-nums;
    }
    /* 保存ボタンと「保存方法について」は寄せる */
    [class*="st-key-pro_save_group"] > [data-testid="stVerticalBlock"] {
        gap: 0.3rem !important;
    }
    .pro-status .un-member-badge {
        flex: 0 0 auto;
        padding: 2px 8px;
        letter-spacing: 0.08em;
        white-space: nowrap;
    }
    .pro-status-text {
        font-size: var(--un-fs-label);
        color: #4B443B;
        letter-spacing: 0.01em;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    .pro-hero .un-member-badge {
        color: #8C6B3B;
        border-color: rgba(176, 141, 87, 0.45);
        background: rgba(176, 141, 87, 0.10);
    }

    /* --- 無料お試しの入口（オフホワイト＋丸い選択バー） ---
       IMG のメニュー画面を参考に、白い面・細い線・丸いバー・大きめの余白で作る。 */
    .free-card {
        background: #FFFFFF;
        border: 1px solid #EAE5DC;
        border-radius: 22px;
        padding: 12px 12px 8px;
        margin: 10px 0;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.03);
    }
    .free-label {
        font-size: var(--un-fs-note);
        letter-spacing: 0.12em;
        color: #655C50;
        margin: 2px 6px 8px;
    }
    .free-row {
        display: flex;
        align-items: center;
        gap: 11px;
        background: #F4F1EB;
        border-radius: 999px;
        padding: 10px 16px;
        margin: 6px 0;
        font-size: var(--un-fs-body);
        color: #2B2620;
        line-height: 1.5;
    }
    .free-row.on {
        background: #E7E2D8;
    }
    .free-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: #B08D57;
        flex: 0 0 auto;
    }
    .free-sep {
        display: flex;
        align-items: center;
        gap: 12px;
        margin: 12px 2px 4px;
        color: #655C50;
        font-size: var(--un-fs-note);
        letter-spacing: 0.06em;
    }
    .free-sep::before,
    .free-sep::after {
        content: "";
        height: 1px;
        background: #E4DFD6;
        flex: 1;
    }
    .free-foot {
        margin: 10px 2px 0;
        font-size: var(--un-fs-caption);
        color: #5A5348;
        line-height: 1.8;
    }

    /* --- 入力欄とボタンは丸いバーにそろえる --- */
    [data-testid="stForm"] {
        background: #FFFFFF;
        border: 1px solid #EAE5DC;
        border-radius: 22px;
        padding: 12px 14px 14px;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.03);
    }
    [data-testid="stForm"] [data-baseweb="input"],
    [data-testid="stForm"] [data-baseweb="base-input"],
    [data-testid="stTextInputRootElement"],
    [data-testid="stNumberInputContainer"] {
        border-radius: 999px !important;
    }
    [data-testid="stForm"] input,
    [data-testid="stTextInputField"] {
        border-radius: 999px !important;
    }
    [data-testid="stFormSubmitButton"] button,
    .stButton button {
        border-radius: 999px !important;
        min-height: 44px;
        font-weight: 600 !important;
        letter-spacing: 0.02em;
    }
    [data-testid="stFormSubmitButton"] button[kind="primary"],
    [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"],
    [data-testid="stBaseButton-primaryFormSubmit"] {
        background: #211D19 !important;
        border: 1px solid #211D19 !important;
        color: #FBF9F5 !important;
    }
    [data-testid="stFormSubmitButton"] button[kind="primary"]:hover,
    [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"]:hover {
        background: #332C26 !important;
        border-color: #332C26 !important;
    }
    [data-testid="stDownloadButton"] button,
    [data-testid="stLinkButton"] a {
        border-radius: 999px !important;
        min-height: 44px;
    }
    /* タブも丸い選択バーにする */
    [data-testid="stTabs"] [role="tablist"] {
        gap: 6px;
        background: transparent;
    }
    [data-testid="stTabs"] [data-testid="stTab"] {
        background: #FFFFFF;
        border-radius: 999px !important;
        padding: 8px 18px;
        border: 1px solid #D8D2C4 !important;
        cursor: pointer;
        color: #655C50 !important;
        font-weight: 600 !important;
        min-height: 44px;
    }
    [data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"] {
        background: #211D19 !important;
        border-color: #211D19 !important;
        color: #FBF9F5 !important;
        font-weight: 700 !important;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.16) !important;
    }
    [data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"] p {
        color: #FBF9F5 !important;
    }
    /* 新規登録のプラン選択は、選択中を濃い塗りで一目で分かるようにする。
       Streamlit 1.68 の segmented control は選択ボタンに data-selected が付く。 */
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"],
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"] {
        min-height: 44px !important;
        padding: 0.55rem 0.75rem !important;
        background: #FFFFFF !important;
        border: 1px solid #D8D2C4 !important;
        color: #655C50 !important;
        font-size: var(--un-fs-body) !important;
        font-weight: 600 !important;
        box-shadow: none !important;
    }
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][data-selected],
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][aria-pressed="true"],
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][data-selected],
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][aria-pressed="true"] {
        background: #211D19 !important;
        border-color: #211D19 !important;
        color: #FBF9F5 !important;
        font-weight: 700 !important;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.16) !important;
        position: relative;
        z-index: 1;
    }
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"] *,
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"] * {
        color: inherit !important;
        font-weight: inherit !important;
    }
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"]:focus-visible,
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"]:focus-visible {
        outline: 2px solid #B08D57 !important;
        outline-offset: 2px !important;
    }

    /* --- 入口（ログイン主役＋新規会員登録ボタン） --- */
    .pro-entry-lead {
        text-align: center;
        color: #5A5248;
        font-size: 0.92rem;
        margin: 2px 0 12px;
    }
    /* はじめての人向けの入口説明（2026-12-17） */
    .pro-first-intro { margin: 4px 0 14px; }
    .pro-first-intro .pro-entry-lead {
        color: #221E19;
        font-size: 1.05rem;
        font-weight: 700;
        margin: 2px 0 6px;
    }
    .pro-first-sub {
        text-align: center;
        color: #5A5248;
        font-size: var(--un-fs-caption);
        line-height: 1.7;
        margin: 0 4px 12px;
    }
    .pro-first-intro .free-foot { text-align: center; margin-top: 0; }
    .pro-entry-heading {
        font-size: 1.15rem;
        font-weight: 800;
        color: #211D19;
        margin: 4px 0 10px;
    }
    .pro-entry-divider {
        display: flex;
        align-items: center;
        gap: 12px;
        margin: 18px 0 12px;
        color: #655C50;
        font-size: var(--un-fs-note, 0.85rem);
        font-weight: 600;
    }
    .pro-entry-divider::before,
    .pro-entry-divider::after {
        content: "";
        flex: 1;
        border-top: 1px solid #D8D2C4;
    }
    /* ロゴ画像が読めないときの入口タイトル（ロゴの代わり） */
    .pro-entry-brand {
        text-align: center;
        font-size: var(--un-fs-note, 0.85rem);
        font-weight: 700;
        letter-spacing: 0.14em;
        color: #8A6D3B;
        margin-top: 10px;
    }
    .pro-entry-title {
        text-align: center;
        font-size: 1.9rem;
        font-weight: 800;
        color: #211D19;
        margin: 2px 0 18px;
    }
    /* 登録画面の下部に置く説明ブロックとの間隔 */
    .pro-signup-intro { margin-top: 26px; }
    /* ベータ先行公開の一行（入口） */
    .pro-beta-note {
        text-align: center;
        font-size: var(--un-fs-note, 0.85rem);
        color: #5F5850;
        background: #F3EDE2;
        border-radius: 999px;
        padding: 6px 14px;
        margin: 0 auto 14px;
        width: fit-content;
        max-width: 100%;
    }

    /* --- 新規登録時の FREE / Standard 比較カード（選択中を強調） --- */
    .pro-plan-grid {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 8px;
        margin: 2px 0 10px;
    }
    .pro-plan-card {
        background: #FFFFFF;
        border: 1px solid #D8D2C4;
        border-radius: 14px;
        padding: 10px 12px;
        color: #655C50;
    }
    .pro-plan-card.is-selected {
        background: #211D19;
        border-color: #B08D57;
        color: #FBF9F5;
        box-shadow: 0 2px 8px rgba(36, 31, 26, 0.16);
    }
    .pro-plan-name {
        font-weight: 700;
        font-size: var(--un-fs-body);
        letter-spacing: 0.04em;
    }
    .pro-plan-detail {
        font-size: var(--un-fs-note);
        line-height: 1.55;
        margin-top: 2px;
    }

    /* --- ドロワー最下部の UN 案内 ---
       アカウント設定画面には置かず、メニューの中だけで控えめに見せる。 */
    .pro-spotlight {
        background: #FFF6E6;
        border: 1px solid #D9C49A;
        border-radius: 14px;
        padding: 14px 14px 12px;
        /* 紹介文と下の開くボタンの間を少しだけ空ける */
        margin: 14px 0 16px;
    }
    .pro-spotlight-kicker {
        font-size: var(--un-fs-body);
        font-weight: 800;
        letter-spacing: 0.06em;
        color: #5C3F14 !important;
        margin-bottom: 6px;
    }
    .pro-spotlight-copy {
        font-size: var(--un-fs-note);
        font-weight: 600;
        color: #2A251F !important;
        line-height: 1.65;
    }
    .st-key-pro_menu [data-testid="stLinkButton"] a {
        min-height: 3.35rem;
        border-radius: 14px !important;
        /* ボタン文字は折り返さず1行に収める */
        font-size: 0.95rem;
        white-space: nowrap;
        font-weight: 700;
        justify-content: flex-start;
        text-align: left;
        background: #FFFFFF;
        border: 1px solid #C9BBA0 !important;
        color: #221E19 !important;
        box-shadow: none;
    }
    /* お問い合わせ行は、ほかのメニュー行（ボタン）と同じ見た目にする */
    .st-key-pro_menu .st-key-pro_menu_contact [data-testid="stLinkButton"] a {
        font-size: 1rem;
        font-weight: 400;
        margin-bottom: 0.35rem;
        border: 1px solid #E3DCCE !important;
    }
    .st-key-pro_menu .st-key-pro_menu_contact [data-testid="stLinkButton"] a p,
    .st-key-pro_menu .st-key-pro_menu_contact [data-testid="stLinkButton"] a span {
        font-weight: 400;
    }
    .st-key-pro_menu [data-testid="stLinkButton"] a p,
    .st-key-pro_menu [data-testid="stLinkButton"] a span {
        color: #221E19 !important;
        font-weight: 700;
        white-space: nowrap;
    }
    /* ドロワー内に残る中身のない要素（空のピル型枠）を出さない */
    .st-key-pro_menu [data-testid="stElementContainer"]:empty,
    .st-key-pro_menu [data-testid="stElementContainer"]:has(> div:empty) {
        display: none !important;
    }
    /* --- 上部バー（1行：左にアプリ名・右に招待の小さなボタン） --- */
    .st-key-pro_topbar [data-testid="stHorizontalBlock"] {
        flex-wrap: nowrap !important;
        align-items: center;
    }
    .st-key-pro_topbar [data-testid="stColumn"] {
        min-width: 0 !important;
    }
    .pro-topbar-brand {
        font-size: 14px;
        font-weight: 700;
        letter-spacing: 0.06em;
        color: #221E19;
        white-space: nowrap;
    }
    /* メインロゴ：高さの限られるトップバーは横型、入口は縦型。
       文字だけの表示より大きく読める大きさを下限にする。 */
    .pro-logo-topbar {
        display: block;
        height: 46px;
        width: auto;
        max-width: 100%;
        margin-inline: auto;
    }
    .pro-logo-vertical {
        display: block;
        height: 176px;
        width: auto;
        max-width: 78%;
        margin: 4px auto 14px;
    }
    .pro-logo-horizontal {
        display: block;
        height: 52px;
        width: auto;
        max-width: 100%;
        margin-bottom: 10px;
    }
    .st-key-pro_topbar [data-testid="stButton"] {
        text-align: right;
    }
    .st-key-pro_topbar [data-testid="stButton"] button {
        min-height: 38px;
        padding: 4px 8px;
        background: #FFFFFF;
        border: 1px solid #E3DCCE !important;
        color: #4B443B;
        box-shadow: none;
        white-space: nowrap !important;
    }
    .st-key-pro_topbar [data-testid="stButton"] button p {
        white-space: nowrap !important;
    }
    /* --- 状態ゾーン（撮影ブロックと「出力」ボタンの間） ---
       平面にならないよう、上辺に細いゴールドのアクセントと
       ごく浅い影だけ足す（装飾はこれ以上増やさない）。
       メイン画面下部の余白を吸収するため、カード自体に
       画面高さに応じた最小高さを持たせ、内容（件数・バー・
       処理状態）を上下へ均等に分散させる。固定高さにはせず、
       失敗時の再試行ボタンなど内容が増えれば自然に伸びる。 */
    .st-key-pro_status_zone {
        --pro-status-min-h: clamp(208px, 27dvh, 248px);
        background: #FFFFFF;
        border: 1px solid #EAE5DC;
        border-radius: 18px;
        padding: 20px 18px 22px;
        min-height: var(--pro-status-min-h);
        box-shadow: inset 0 3px 0 rgba(176, 141, 87, 0.55),
                    0 2px 10px rgba(36, 31, 26, 0.05);
    }
    .st-key-pro_status_zone > [data-testid="stVerticalBlock"] {
        height: 100%;
        /* カード上下パディング分を引いた高さで分散させる */
        min-height: calc(var(--pro-status-min-h) - 42px);
        justify-content: space-between;
        gap: 0.85rem !important;
    }
    /* --- メニュー: 左からかぶさるドロワー（本文を押し下げない） ---
       メニューボタン（2本線）を押すと画面左に固定されたドロワーが
       本文の上に重なって開く。上部バーはドロワーより手前に残し、
       ボタンの再押下で閉じられる。
       ドロワー内に閉じる行は置かない（戻る導線を増やさない）。
       背景側は半透明の幕で覆って触れないようにし、開いている間は
       背後のスクロールを止める（:has が使えるブラウザのみ）。 */
    .st-key-pro_topbar {
        /* 緊急復旧（2026-12-14）: UNで fixed配置のバーが画面中央に
           表示され本文を覆ったため、レシー撮るも固定を諦めて通常配置に
           戻す。本文が見えることを最優先する。relative + 高い z-index は
           ドロワー開放時に2本線ボタンが手前に残るため。 */
        position: relative;
        z-index: 999995;
        margin: 0 !important;
        padding: 0 !important;
    }
    body:has(.st-key-pro_menu)::after {
        content: "";
        position: fixed;
        inset: 0;
        background: rgba(36, 31, 26, 0.32);
        z-index: 999980;
    }
    body:has(.st-key-pro_menu) {
        overflow: hidden !important;
    }
    [data-testid="stAppViewContainer"]:has(.st-key-pro_menu) {
        overflow: hidden !important;
    }
    .st-key-pro_menu {
        position: fixed;
        top: 0;
        left: 0;
        width: min(82vw, 340px);
        height: 100dvh;
        z-index: 999990;
        background: #FBF9F5;
        border-right: 1px solid #E7E2D9;
        box-shadow: 8px 0 32px rgba(36, 31, 26, 0.18);
        padding: 116px 16px 24px;
        overflow-y: auto;
    }
    .st-key-pro_menu { box-sizing: border-box; }
    .st-key-pro_menu > [data-testid="stVerticalBlock"] {
        height: 100%;
        display: flex;
        flex-direction: column;
    }
    /* UN案内はドロワーの一番下に置く。flex の margin-top:auto は
       Streamlit のラッパー構造で効かないことがあるため、画面下部へ
       直接固定して確実に最下段に置く。 */
    .st-key-pro_menu_un {
        position: fixed;
        left: 16px;
        bottom: calc(52px + env(safe-area-inset-bottom));
        width: calc(min(82vw, 340px) - 32px);
        z-index: 999991;
    }
    .st-key-pro_menu [data-testid="stButton"] button {
        min-height: 3.35rem;
        border-radius: 14px !important;
        font-size: 1rem;
        justify-content: flex-start;
        text-align: left;
        margin-bottom: 0.35rem;
        background: #FFFFFF;
        border: 1px solid #E3DCCE !important;
        color: #221E19;
        box-shadow: none;
    }
    /* メニューボタンはSVG背景の細い2本線だけ。疑似要素で描くと
       残留スタイルの回転で×に見える事故があったため、疑似要素は
       content:none で完全に消し、回転し得ない背景画像で描く。
       ラベル文字は読み上げ用に残し、画面には出さない。
       ボタン共通の白い背景（.stButton > button[kind="secondary"] の
       background 一括指定、同じ詳細度で後に書かれている）に 2本線の
       background-image が消され、白い空のボタンになっていたため、
       [kind] を足して詳細度を上げる（2026-12-21 ONLEE 実機）。 */
    .st-key-pro_topbar .st-key-pro_menu_toggle button,
    .st-key-pro_topbar .st-key-pro_menu_toggle button[kind] {
        min-height: 44px !important;
        background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='14' viewBox='0 0 24 14'%3E%3Crect y='2' width='24' height='2' rx='1' fill='%23221E19'/%3E%3Crect y='10' width='24' height='2' rx='1' fill='%23221E19'/%3E%3C/svg%3E") !important;
        background-repeat: no-repeat !important;
        background-position: center !important;
        background-size: 24px 14px !important;
    }
    .st-key-pro_topbar .st-key-pro_menu_toggle button::before,
    .st-key-pro_topbar .st-key-pro_menu_toggle button::after {
        content: none !important;
        display: none !important;
    }
    .st-key-pro_topbar .st-key-pro_menu_toggle button > *,
    .st-key-pro_topbar .st-key-pro_menu_toggle button svg {
        display: none !important;
    }
    /* --- 段階ラベル（1 撮影 / 2 状態 / 3 出力） ---
       番号は小さな円形バッジにし、ラベルの右へ細い線を伸ばして
       3段の流れが一目で読めるようにする。数字はボタンの外に置く。 */
    .pro-step-label {
        display: flex;
        align-items: center;
        gap: 8px;
        font-size: var(--un-fs-note);
        font-weight: 700;
        letter-spacing: 0.1em;
        color: #4E463C;
        /* 段階の区切りとして上を広く取り、番号・ラベルの下にも
           余白を入れて、次のブロックに張り付かないようにする。 */
        margin: 0.75rem 2px 0.4rem;
    }
    /* メイン画面の最初の段階（①撮影）は、上の STANDARD バーとの
       間を少し広く取る */
    .pro-step-label-first {
        margin-top: 1.4rem;
    }
    .pro-step-label::after {
        content: "";
        flex: 1;
        height: 1px;
        background: #E3DCCE;
    }
    .pro-step-num {
        flex: 0 0 auto;
        width: 24px;
        height: 24px;
        border-radius: 999px;
        background: #211D19;
        color: #E9D9B8;
        font-size: var(--un-fs-note);
        font-weight: 700;
        letter-spacing: 0;
        display: inline-flex;
        align-items: center;
        justify-content: center;
    }
    /* 状態カードの項目は1項目1行の縦並び（左ラベル・右値）。
       横並びの「・」区切りだと項目の境目が読み取りにくいため。 */
    .pro-status-rows {
        margin: 0;
    }
    .pro-status-row {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 16px;
        padding: 8px 0;
        border-bottom: 1px solid #F0EAE0;
        font-size: var(--un-fs-body);
        line-height: 1.5;
    }
    .pro-status-row:last-child {
        border-bottom: none;
        padding-bottom: 2px;
    }
    .pro-status-row:first-child {
        padding-top: 0;
    }
    .pro-status-label {
        color: #655C50;
        font-weight: 600;
        white-space: nowrap;
    }
    .pro-status-value {
        color: #221E19;
        font-weight: 700;
        text-align: right;
        font-variant-numeric: tabular-nums;
    }
    /* --- 今月の使用量バー（無料 n/300・有料 n/1,000） --- */
    .pro-usage-bar {
        height: 8px;
        border-radius: 999px;
        background: #EFE9DC;
        margin: 4px 0 2px;
        overflow: hidden;
    }
    .pro-usage-bar-fill {
        height: 100%;
        border-radius: 999px;
        background: #B08D57;
    }
    .pro-usage-bar-fill.is-near {
        background: #B4552D;
    }
    /* --- メイン画面のボタン統一（st.button 側） ---
       出力＝1次（濃い塗り）、状態ゾーンの再試行と各セクションの
       「ホーム」＝2次（白＋線）。高さ 3.5rem・角丸 14px で
       アップローダのボタンとそろえる。 */
    .st-key-pro_goto_export button {
        min-height: 3.6rem;
        font-size: 1.06rem !important;
        font-weight: 700 !important;
        letter-spacing: 0.04em;
        padding: 0.72rem 1rem;
        border-radius: 14px !important;
        background: #211D19 !important;
        border: 1px solid #211D19 !important;
        color: #FBF9F5 !important;
        box-shadow: 0 6px 16px rgba(33, 29, 25, 0.22);
    }
    .st-key-pro_goto_export button:hover {
        background: #332C26 !important;
        border-color: #332C26 !important;
        color: #FBF9F5 !important;
    }
    .st-key-pro_status_zone button,
    .st-key-pro_referral_back button,
    .st-key-pro_account_back button {
        min-height: 3.25rem;
        padding: 0.72rem 1rem;
        border-radius: 14px !important;
        background: #FFFFFF !important;
        border: 1px solid #D8D2C4 !important;
        color: #221E19 !important;
        box-shadow: none;
    }
    /* --- 友達紹介（招待リンク） --- */
    .referral-copy {
        font-size: var(--un-fs-body);
        color: #4B443B;
        line-height: 1.8;
        margin: 2px 0 10px;
    }
    .referral-state {
        display: block;
        background: #F2EFE9;
        border: 1px solid #E7E2D9;
        border-radius: 14px;
        padding: 10px 14px;
        margin-bottom: 12px;
        font-size: var(--un-fs-label);
        color: #4B443B;
        line-height: 1.6;
    }
    .referral-label {
        font-size: var(--un-fs-note);
        letter-spacing: 0.08em;
        color: #655C50;
        margin: 2px 2px 6px;
    }
    .referral-link {
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 14px;
        line-height: 1.6;
        color: #2B2620;
        background: #F4F1EB;
        border: 1px solid #E4DFD6;
        border-radius: 12px;
        padding: 10px 12px;
        margin: 0 0 10px;
        word-break: break-all;
    }
    /* ==========================================
       新しい入口（写真ヒーロー＋3ステップ）
       ========================================== */
    .pro-photo-hero {
        position: relative;
        min-height: 232px;
        border-radius: 22px;
        overflow: hidden;
        display: flex;
        flex-direction: column;
        justify-content: flex-end;
        margin: 0 0 14px;
        background-color: #221E19;
        background-image:
            linear-gradient(180deg,
                rgba(20, 16, 12, 0.18) 0%,
                rgba(20, 16, 12, 0.02) 34%,
                rgba(20, 16, 12, 0.55) 66%,
                rgba(20, 16, 12, 0.90) 100%),
            url("__HERO_PRO__");
        background-size: cover;
        background-position: center 30%;
        border: 1px solid #E6DFD2;
        box-shadow: 0 6px 18px rgba(36, 31, 26, 0.06);
    }
    .pro-photo-badge {
        position: absolute;
        top: 16px;
        left: 16px;
        display: inline-block;
        padding: 7px 14px;
        border-radius: 999px;
        background: rgba(247, 244, 238, 0.94);
        color: #221E19;
        font-size: 13px;
        font-weight: 600;
        letter-spacing: 0.02em;
        backdrop-filter: blur(8px);
    }
    .pro-photo-body { padding: 0 20px 18px; }
    .pro-photo-brand {
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 13px;
        font-weight: 600;
        letter-spacing: 0.30em;
        color: #EADCC2;
        text-transform: uppercase;
    }
    .pro-photo-title {
        font-size: 29px;
        font-weight: 700;
        line-height: 1.32;
        letter-spacing: 0.02em;
        color: #FFFFFF;
        margin-top: 8px;
        text-shadow: 0 2px 18px rgba(0, 0, 0, 0.35);
    }
    .pro-photo-sub {
        font-size: 13px;
        color: #EAE0D1;
        line-height: 1.75;
        margin-top: 10px;
    }

    .step-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 9px;
        margin: 0 0 14px;
    }
    .step-card {
        background: #FFFFFF;
        border: 1px solid #EAE5DC;
        border-radius: 18px;
        padding: 10px 8px 10px;
        text-align: center;
        box-shadow: 0 1px 4px rgba(36, 31, 26, 0.03);
    }
    .step-num {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 24px;
        height: 24px;
        border-radius: 50%;
        border: 1px solid #C8A96B;
        color: #8C6B3B;
        font-family: 'Cormorant Garamond', Georgia, serif;
        font-size: 15px;
        font-weight: 600;
        margin-bottom: 8px;
    }
    .step-title { font-size: 14px; font-weight: 700; color: #221E19; }
    .step-sub {
        font-size: 13px;
        color: #4E463C;
        line-height: 1.55;
        margin-top: 4px;
    }
    .free-note {
        font-size: 13px;
        color: #4E463C;
        line-height: 1.7;
        margin: 2px 2px 10px;
    }
    .login-line {
        display: flex;
        align-items: center;
        gap: 12px;
        margin: 12px 2px 6px;
        color: #655C50;
        font-size: 13px;
        letter-spacing: 0.04em;
    }
    .login-line::before,
    .login-line::after {
        content: "";
        height: 1px;
        background: #E4DFD6;
        flex: 1;
    }

    /* --- ベーステーマが夜でも、Pro は昼の面を保つ --- */
    [data-testid="stAppViewContainer"] [data-baseweb="input"],
    [data-testid="stAppViewContainer"] [data-baseweb="base-input"],
    [data-testid="stTextInputRootElement"],
    [data-testid="stNumberInputContainer"],
    [data-testid="stAppViewContainer"] textarea,
    [data-testid="stAppViewContainer"] [data-baseweb="select"] > div {
        background-color: #FFFFFF !important;
        border-color: #DCD4C6 !important;
    }
    [data-testid="stAppViewContainer"] input,
    [data-testid="stAppViewContainer"] textarea {
        color: #221E19 !important;
        -webkit-text-fill-color: #221E19 !important;
    }
    [data-testid="stAppViewContainer"] input::placeholder,
    [data-testid="stAppViewContainer"] textarea::placeholder {
        color: #857A68 !important;
        -webkit-text-fill-color: #857A68 !important;
    }
    [data-testid="stWidgetLabel"] p,
    [data-testid="stWidgetLabel"] label,
    [data-testid="stAppViewContainer"] .stMarkdown p {
        color: #2B2620;
    }
    [data-testid="stCaptionContainer"],
    [data-testid="stCaptionContainer"] p,
    .stCaption p {
        color: #4E463C !important;
    }
    [data-testid="stExpander"] details {
        background: #FFFFFF !important;
        border: 1px solid #EAE5DC !important;
        border-radius: 18px !important;
    }
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] p,
    [data-testid="stExpander"] label {
        color: #221E19 !important;
    }
    /* 「…について」は説明への入口なので控えめに（Kim 2026-12-11：
       目立ちすぎる。主要ボタンより一段下の階層にする）。
       白いカード面と枠を外し、小さめ・薄めの文字だけにする。 */
    [class*="st-key-help_"] [data-testid="stExpander"] details {
        background: transparent !important;
        border: none !important;
        border-radius: 0 !important;
        box-shadow: none !important;
    }
    [class*="st-key-help_"] [data-testid="stExpander"] summary {
        min-height: 2.25rem !important;
        padding: 0.3rem 0.15rem !important;
        background: transparent !important;
    }
    [class*="st-key-help_"] [data-testid="stExpander"] summary,
    [class*="st-key-help_"] [data-testid="stExpander"] summary p {
        font-size: 0.82rem !important;
        font-weight: 500 !important;
        color: #7A7163 !important;
    }
    /* 鉛筆で開く欄の勘定科目の組：低めにして一覧を短くする */
    [class*="st-key-pick_fold_"] [data-testid="stExpander"] details {
        border-radius: 12px !important;
    }
    [class*="st-key-pick_fold_"] [data-testid="stExpander"] summary {
        min-height: 2.15rem !important;
        padding: 0.2rem 0.6rem !important;
    }
    [class*="st-key-pick_fold_"] [data-testid="stExpander"] summary p {
        font-size: 0.84rem !important;
        letter-spacing: 0 !important;
    }
    /* flash メッセージは薄い帯にする（大きなブロックにしない） */
    [data-testid="stAlert"] {
        background: #FFFFFF !important;
        color: #221E19 !important;
        border: 1px solid #EAE5DC !important;
        border-radius: 14px !important;
        padding: 8px 14px !important;
        min-height: 0 !important;
    }
    [data-testid="stAlert"] > div {
        padding: 0 !important;
    }

    /* ==========================================
       トーン合わせ（2026-12-18 ONLEE 了承）
       新しい体験画面（components/pro_trial）と同じ色・文字・ボタンの形に
       そろえる。配置と機能は変えない。上の指定を色・太さ・形だけ上書きする。
       主色：#8B6B3D（以前の濃い墨色・ゴールドの主ボタンを置き換え）。
       ========================================== */
    :root {
        --pro-pri: #8B6B3D;
        --pro-pri-hover: #7A5D34;
        --pro-ink: #1F1B16;
        --pro-sub: #6B6258;
        --pro-line: #E4DCCF;
        --pro-navy: #0B2E5C;
        --pro-teal: #0E7A72;
        --pro-tint: #F3EDE2;
    }
    html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {
        color: var(--pro-ink);
    }
    [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] p,
    [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] li {
        font-weight: 300;
        letter-spacing: 0.06em;
    }
    [data-testid="stAppViewContainer"] h1,
    [data-testid="stAppViewContainer"] h2,
    [data-testid="stAppViewContainer"] h3,
    .pro-entry-heading {
        font-weight: 400 !important;
        letter-spacing: 0.1em;
        color: var(--pro-ink);
    }
    [data-testid="stAppViewContainer"] :focus-visible {
        outline: 3px solid var(--pro-teal) !important;
        outline-offset: 2px !important;
    }
    /* ボタン：丸い形・細めの文字（大きさ・余白は変えない） */
    .stButton > button,
    [data-testid="stFormSubmitButton"] button,
    [data-testid="stDownloadButton"] button,
    [data-testid="stLinkButton"] a {
        border-radius: 999px !important;
        font-weight: 400 !important;
        letter-spacing: 0.06em !important;
    }
    .stButton > button[kind="secondary"],
    [data-testid="stBaseButton-secondary"],
    [data-testid="stDownloadButton"] button,
    [data-testid="stLinkButton"] a {
        background: #FFFFFF !important;
        border: 1px solid var(--pro-line) !important;
        color: var(--pro-ink) !important;
    }
    .stButton > button[kind="primary"],
    [data-testid="stBaseButton-primary"],
    [data-testid="stFormSubmitButton"] button[kind="primary"],
    [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"],
    [data-testid="stBaseButton-primaryFormSubmit"],
    .st-key-pro_goto_export button {
        background: var(--pro-pri) !important;
        border: 1px solid var(--pro-pri) !important;
        color: #FFFFFF !important;
        border-radius: 999px !important;
        font-weight: 400 !important;
    }
    .stButton > button[kind="primary"]:hover,
    [data-testid="stFormSubmitButton"] button[kind="primary"]:hover,
    [data-testid="stFormSubmitButton"] button[kind="primaryFormSubmit"]:hover,
    .st-key-pro_goto_export button:hover {
        background: var(--pro-pri-hover) !important;
        border-color: var(--pro-pri-hover) !important;
    }
    .st-key-pro_goto_export button,
    [data-testid="stFileUploader"] button[data-pro-btn="camera"],
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        box-shadow: 0 6px 16px rgba(139, 107, 61, 0.24) !important;
    }
    /* 撮影ボタン（濃い塗り）も主色に */
    [data-testid="stFileUploader"] button[data-pro-btn="camera"],
    [class*="st-key-cam_up_"] [data-testid="stFileUploader"] button:not([data-testid="stFileChips"] *) {
        background: var(--pro-pri) !important;
        border: 1px solid var(--pro-pri) !important;
    }
    [data-testid="stFileUploader"] button[data-pro-btn] {
        border-radius: 999px !important;
        font-weight: 400 !important;
    }
    /* 選択中のタブ・プラン選択は主色の塗り */
    [data-testid="stTabs"] [data-testid="stTab"] {
        border-color: var(--pro-line) !important;
        font-weight: 400 !important;
    }
    [data-testid="stTabs"] [data-testid="stTab"][aria-selected="true"],
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][data-selected],
    .st-key-pro_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][aria-pressed="true"],
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][data-selected],
    .st-key-pro_account_signup_plan [data-testid="stButtonGroup"] button[data-variant="segmented_control"][aria-pressed="true"] {
        background: var(--pro-pri) !important;
        border-color: var(--pro-pri) !important;
        color: #FFFFFF !important;
        font-weight: 400 !important;
    }
    .pro-plan-card.is-selected {
        background: var(--pro-pri);
        border-color: var(--pro-pri);
    }
    .pro-step-num {
        background: var(--pro-pri);
        color: #FFFFFF;
        font-family: Inter, "Noto Sans JP", sans-serif;
    }
    </style>
"""
st.markdown(
    _PRO_THEME_CSS.replace("__HERO_PRO__", _pro_hero_data_uri()),
    unsafe_allow_html=True,
)

PRIMARY_MODEL = "gemini-3.1-flash-lite"
# FREEは「月（JST）30件」まで（un_referral.FREE_MONTHLY_LIMIT）。
# Standardは月1,000件まで（PAID_MONTHLY_LIMIT）。無料体験は無い（2026-12-11 決定）。
# 以前の「1日10件」だと月末にまとめて撮る人が初日に壁に当たるため、同じ月間総量を
# 月単位（毎月1日・日本時間にリセット）に変えた（2026-12-10 決定）。
FREE_TRIAL_LIMIT = FREE_MONTHLY_LIMIT  # 旧名（通算ではなく「今月」の上限）


def current_monthly_limit() -> int:
    """今月の読み取り上限。FREEは月30件、Standardは月1,000件。"""
    return PAID_MONTHLY_LIMIT if st.session_state.get("is_pro") else FREE_MONTHLY_LIMIT


def monthly_limit_message() -> str:
    """上限到達時の案内（無料／有料で文面を分ける）。"""
    return monthly_limit_reached_text(
        current_monthly_limit(),
        paid=bool(st.session_state.get("is_pro")),
        app_view=in_android_app(),
    )
WARN_LIMIT_TEXT_ONLY = 300
WARN_LIMIT_WITH_IMAGES = 150
# UN（金持ちのキャッシュフロー）。メンバーは UN の中で撮影できるので、このアプリへの
# ログインは「単体で使う人の任意の連携」に下げられる。Secrets の UN_APP_URL で差し替え可。
DEFAULT_UN_APP_URL = "https://un-cashflow.onrender.com/"
# レシー撮るの中で UN（金持ちのキャッシュフロー）に触れるか。レシー撮るを関係者へ
# 先に配る間は出さない（2026-12-22 ONLEE）。メニュー最下部の UN 案内、ログイン前の
# 「確定申告 × UN」、Standard 説明の「UN は別プラン」の一文がこれに従う。
# UN を公開するときは True に戻すだけでよい。
SHOW_UN_IN_RESHITORU = False
PRO_BRAND_KICKER = "確定申告 × UN" if SHOW_UN_IN_RESHITORU else "確定申告"
# このアプリ自身の URL（確認メールの戻り先）。Secrets の PRO_APP_URL で差し替え可。
DEFAULT_PRO_APP_URL = "https://reshitoru.onrender.com"
# お問い合わせ先（2026-12-22 ONLEE）。メニュー・最初の画面・体験の最後のカードに出す。
PRO_CONTACT_EMAIL = "reshitoru@onleeone.com"
PRO_CONTACT_MAILTO = "mailto:" + PRO_CONTACT_EMAIL + "?subject=" + urllib.parse.quote("レシー撮る お問い合わせ")
# 無料お試しで登録したメールアドレスを覚えておく Cookie（30日）。
# これがないと、画面を更新するたびに登録をやり直すことになる。
FREE_COOKIE = "pro_free"
# 招待リンク（?ref=）のコードを覚えておく Cookie（30日）。
# 確認メールをはさんで翌日にログインしても、紹介の特典を受け取れるように。
REF_COOKIE = "pro_ref"
# 新規登録時に選んだプラン（FREE / Standard）を覚えておく Cookie（30日）。
# メール確認とログインのあと、Standard 希望者を最終確認へ案内するため。
PLAN_COOKIE = "pro_signup_plan"


def get_secret(key: str, fallback: str = "") -> str:
    try:
        val = st.secrets.get(key, "")
        if not val and fallback:
            val = st.secrets.get(fallback, "")
        return str(val).strip()
    except Exception:
        return ""


def normalize_email(email: str) -> str:
    return str(email or "").strip().lower()


# ==========================================
# 月の無料枠（日本時間の今月 300 件）
# ==========================================
def supabase_creds() -> tuple[str, str]:
    return get_secret("SUPABASE_URL").rstrip("/"), get_secret("SUPABASE_KEY")


def remember_utm() -> dict:
    """最初に開いたときの utm を、この画面のあいだだけ覚える（決めた値だけ）。"""
    if "_pro_utm" not in st.session_state:
        try:
            st.session_state["_pro_utm"] = usage_count.utm_from_params(st.query_params)
        except Exception:
            st.session_state["_pro_utm"] = usage_count.utm_from_params(None)
    return st.session_state["_pro_utm"]


def count_usage(event: str, seconds: float = 0.0, times: int = 1) -> None:
    """日ごとの回数に足す（個人を特定する情報なし。画面は待たない）。"""
    base_url, api_key = supabase_creds()
    usage_count.count(base_url, api_key, event, seconds, times)
    if event in usage_count.SOURCE_EVENTS:
        usage_count.count_source(base_url, api_key, event, remember_utm())


def count_usage_once(event: str) -> None:
    """画面を開いているあいだに 1 回だけ数える。"""
    key = f"_pro_counted_{event}"
    if not st.session_state.get(key):
        st.session_state[key] = True
        count_usage(event)


def monthly_usage_key() -> str:
    """無料枠を数える単位。ログイン中はアカウントごと、未ログインはこの画面ごと。"""
    email = normalize_email(st.session_state.get("un_sync_email", "")) or normalize_email(
        st.session_state.get("pro_free_email", "")
    )
    return email or "guest"


def monthly_used() -> int:
    """日本時間の今月、登録した件数。

    未ログインはこの画面の中だけで数える（更新すると消える）。ログイン中の無料会員は、
    クラウドの登録日時（created_at）が今月（JST）の分とも比べて、大きい方を採る
    （別の端末で登録しても、同じ月の枠を超えないように）。
    """
    key = monthly_usage_key()
    store = st.session_state.get("pro_monthly_usage")
    if not isinstance(store, dict):
        store = {}
    usage = normalize_monthly_usage(store.get(key))
    if key != "guest" and st.session_state.get("un_access_token"):
        cloud = count_registered_this_month(
            [
                rec.get("_created_at")
                for rec in st.session_state.get("records") or []
                if isinstance(rec, dict) and not is_split_followup(rec.get("摘要・品目"))
            ]
        )
        if cloud > usage["count"]:
            usage["count"] = cloud
    store[key] = usage
    st.session_state["pro_monthly_usage"] = store
    return int(usage["count"])


def remember_monthly_use(add: int = 1) -> None:
    """登録できた1件を、今月の無料枠に数える。"""
    key = monthly_usage_key()
    store = st.session_state.get("pro_monthly_usage")
    if not isinstance(store, dict):
        store = {}
    store[key] = bump_monthly_usage(store.get(key), add)
    st.session_state["pro_monthly_usage"] = store


# ==========================================
# 友達紹介（招待コード・無料体験）
# ==========================================
def referral_status() -> dict:
    status = st.session_state.get("referral_status")
    return status if isinstance(status, dict) else {}


def refresh_referral_status(force: bool = False) -> dict:
    """ログイン中の人だけ、招待コードと無料体験の残りを取っておく。"""
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    token = st.session_state.get("un_access_token", "")
    if not email or not token:
        st.session_state["referral_status"] = {}
        return {}
    current = referral_status()
    if not force and current.get("email") == email and current.get("loaded"):
        return current
    base_url, api_key = supabase_creds()
    status = fetch_referral_status(base_url, api_key, token, app=REFERRAL_APP)
    if status is None:
        # deploy/referral.sql がまだの環境：画面は「準備中」に落とす（止めない）
        stored = {"email": email, "loaded": True, "available": False}
    else:
        stored = {"email": email, "loaded": True, "available": True, **status}
    st.session_state["referral_status"] = stored
    return stored


def trial_end_for(email: str) -> str:
    """そのアカウントの無料体験の終了日時（未取得・未参加なら空文字）。"""
    status = referral_status()
    if normalize_email(status.get("email", "")) == normalize_email(email):
        return str(status.get("trial_ends_at") or "")
    return ""


def apply_membership_state(email: str) -> None:
    """会員判定（Stripe・特別枠・無料体験）をまとめて session に入れる。"""
    ok, plan_label, _, kind = verify_email_subscription(email)
    st.session_state["is_pro"] = ok
    st.session_state["pro_email"] = email if ok else ""
    st.session_state["pro_plan_label"] = plan_label if ok else ""
    st.session_state["pro_membership_kind"] = kind if ok else ""


def query_referral_code() -> str:
    """URL の ?ref= から招待コードを取る（壊れた値は無視）。"""
    raw = st.query_params.get("ref", "")
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return normalize_code(raw) if is_valid_code(raw) else ""


def pending_referral_code() -> str:
    """使う予定の招待コード（URL → Cookie で覚えた値の順）。"""
    code = query_referral_code()
    if code:
        return code
    saved = normalize_code(st.session_state.get("referral_code", ""))
    return saved if is_valid_code(saved) else ""


def remember_referral_code() -> str:
    """?ref= の招待コードを Cookie にも残す（確認メールをはさんでも消えないように）。"""
    code = pending_referral_code()
    if not code:
        return ""
    st.session_state["referral_code"] = code
    if not st.session_state.get("_referral_code_saved"):
        st.session_state["_referral_code_saved"] = True
        write_text_cookie(REF_COOKIE, code)
    return code


# --- Android アプリ（Google Play 版）での表示 -------------------------------
# Play 版は https://reshitoru.onrender.com/?app=android を開く。Google Play の
# 支払いポリシーは、アプリから Play 課金以外の支払いへ案内することを認めないため、
# このときは Standard の料金・申し込み・支払い方法の変更を出さない
# （ウェブで申し込んだ Standard はそのまま使える）。Cookie はブラウザと共有
# されるので使わず、URL の ?app=android とこの画面のセッションだけで判定する。
ANDROID_APP_PARAM = "android"


def in_android_app() -> bool:
    if str(st.query_params.get("app", "")) == ANDROID_APP_PARAM:
        st.session_state["_pro_android_app"] = True
    return bool(st.session_state.get("_pro_android_app"))


def plan_foot_html() -> str:
    """入口の下に出すプランの一行。Android アプリでは FREE だけを出す。"""
    free = f"FREE：月{FREE_MONTHLY_LIMIT}件まで"
    if in_android_app():
        return f'<div class="free-foot">{free}（無料・カード登録不要）。</div>'
    return (
        f'<div class="free-foot">{free}'
        f'　／　<strong>Standard：月{PAID_MONTHLY_LIMIT:,}件まで</strong>'
        "（月額 550円／年額 5,500円・税込）。</div>"
    )


def normalize_signup_plan(plan: str) -> str:
    """登録時プラン選択を "free" / "standard" にそろえる（既定は FREE）。"""
    return "standard" if str(plan or "").strip().lower().startswith("standard") else "free"


def _queue_or_write_text_cookie(cookie_name: str, value: str) -> None:
    """Cookie 書き込み。登録処理中は次回描画へ遅らせる。

    Cookie コンポーネントを描くとブラウザから値が返って rerun が要求され、
    実行中のスクリプトが次の st.* 呼び出しで中断される。登録の途中で
    描くと、確認メール送信後に確認待ち状態を入れる前に中断され、
    「送信中…」のまま固まる（2026-12-12 実機再テスト）。
    """
    if st.session_state.get("_pro_defer_cookie_writes"):
        queue = st.session_state.setdefault("_pro_deferred_cookie_writes", {})
        queue[cookie_name] = value
    else:
        write_text_cookie(cookie_name, value)


def flush_deferred_cookie_writes() -> None:
    """遅らせた Cookie 書き込みを、画面が落ち着いた場所で実行する。"""
    st.session_state.pop("_pro_defer_cookie_writes", None)
    queue = st.session_state.pop("_pro_deferred_cookie_writes", None) or {}
    for cookie_name, value in queue.items():
        write_text_cookie(cookie_name, value)


def remember_signup_plan_choice(email: str, plan: str) -> str:
    """登録時に選んだプランを画面と Cookie（30日）に覚える。

    メール確認をはさんでも消えないよう Cookie にも残す。実際に案内する
    かどうかは、ログインしたメールアドレスが一致するかで後から判定する
    （別の人が同じブラウザを使っても、他人の希望で決済へ進ませない）。
    """
    em = normalize_email(email)
    choice = normalize_signup_plan(plan)
    if not em:
        return choice
    st.session_state["pro_signup_plan_choice"] = choice
    st.session_state["pro_signup_plan_email"] = em
    _queue_or_write_text_cookie(PLAN_COOKIE, f"{em}|{choice}")
    return choice


def signup_plan_choice_for(email: str) -> str:
    """そのメールアドレスで登録時に選んだプラン（無ければ空文字）。"""
    em = normalize_email(email)
    if not em or in_android_app():
        # Android アプリでは申し込み画面へ案内しない
        return ""
    if normalize_email(st.session_state.get("pro_signup_plan_email", "")) == em:
        choice = str(st.session_state.get("pro_signup_plan_choice") or "")
        if choice:
            return normalize_signup_plan(choice)
    raw = str(st.session_state.get("_pro_signup_plan_cookie") or "")
    saved_email, _, saved_plan = raw.partition("|")
    if normalize_email(saved_email) == em and saved_plan:
        return normalize_signup_plan(saved_plan)
    return ""


def clear_signup_plan_choice(email: str) -> None:
    """Standard 希望を取り下げる（Cookie は FREE 選択で上書きして消す）。"""
    em = normalize_email(email)
    st.session_state["pro_signup_plan_choice"] = "free"
    st.session_state["pro_signup_plan_email"] = em
    st.session_state["_pro_signup_plan_cookie"] = f"{em}|free" if em else ""
    st.session_state["pro_signup_standard_pending"] = False
    st.session_state.pop("_pro_signup_plan_routed_for", None)
    if em:
        write_text_cookie(PLAN_COOKIE, f"{em}|free")


def clear_referral_query_param() -> None:
    """招待を使ったあと、アドレスバーの ?ref= を消す（再読み込みで二重に使わない）。

    st.query_params を触ると Streamlit が描画をやり直して、受け取りの案内が
    一瞬で消えてしまうため、ブラウザ側の history だけを書き換える。
    """
    components.html(
        """
        <script>
        (function () {
          try {
            var url = new URL(window.parent.location.href);
            if (url.searchParams.has("ref")) {
              url.searchParams.delete("ref");
              window.parent.history.replaceState(
                {}, "", url.pathname + (url.search || "") + (url.hash || "")
              );
            }
          } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def _referral_billing_snapshot(email: str):
    """紹介特典の渡し方を決めるため、その人のレシー撮る契約を引く。"""
    em = normalize_email(email)
    if not em:
        return None
    if em == normalize_email(st.session_state.get("un_sync_email", "")):
        try:
            return current_pro_billing_snapshot(em)
        except Exception:
            return None
    api_key = get_secret("STRIPE_SECRET_KEY")
    if not api_key or stripe is None:
        return None
    try:
        return lookup_billing_subscription(
            stripe,
            api_key,
            app=APP_RESHITORU,
            email=em,
            price_ids=configured_price_ids(APP_RESHITORU, get_secret),
            product_ids=(),
        )
    except Exception:
        return None


def _apply_referral_rewards(rewards) -> None:
    """確定済み特典の Stripe 側処理（残高クレジット等）を行い、印を付ける。

    冪等キー付きなので、途中で失敗しても次の描画で再試行できる。
    """
    if not rewards:
        return
    base_url, api_key = supabase_creds()
    token = st.session_state.get("un_access_token", "")
    stripe_key = get_secret("STRIPE_SECRET_KEY")
    for reward in rewards:
        if not isinstance(reward, dict):
            continue
        target_email = (
            reward.get("invitee_email")
            if reward.get("side") == "invitee"
            else reward.get("inviter_email")
        )
        snapshot = _referral_billing_snapshot(target_email or "")
        try:
            applied = apply_stripe_reward(stripe, stripe_key, reward, snapshot)
        except Exception:
            applied = False
        if applied and token:
            mark_reward_applied(
                base_url,
                api_key,
                token,
                REFERRAL_APP,
                reward.get("invitee_email", ""),
                reward.get("side", ""),
            )


def referral_note_text(result: dict) -> str:
    """招待の受付・確定のお知らせ文。Play 版ではアプリ向けの文面にする。"""
    if in_android_app():
        return claim_message(result.get("reason"), REFERRAL_APP, app_view=True)
    return result.get("message") or ""


def maybe_confirm_referral() -> None:
    """確定条件（最初のレシート登録）を満たしていれば紹介特典を確定する。

    受付（pending）のままの招待だけが対象。特典は両方に Standard 1ヶ月。
    すでに Standard 課金中の人には、次回請求から1ヶ月分を差し引く
    残高クレジットで渡す（decide_reward_mode）。
    """
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    token = st.session_state.get("un_access_token", "")
    if not email or not token:
        return
    status = referral_status()
    if status.get("claim_status") != "pending":
        return
    if not confirm_ready(
        REFERRAL_APP, receipt_count=len(st.session_state.get("records") or [])
    ):
        return
    done_key = f"referral_confirm_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True

    inviter_email = normalize_email(status.get("invited_by", ""))
    invitee_snapshot = _referral_billing_snapshot(email)
    inviter_snapshot = _referral_billing_snapshot(inviter_email)
    invitee_mode = decide_reward_mode(
        REFERRAL_APP, getattr(invitee_snapshot, "status", "")
    )
    inviter_mode = decide_reward_mode(
        REFERRAL_APP, getattr(inviter_snapshot, "status", "")
    )

    def _credit(mode, snapshot):
        if mode != "credit" or snapshot is None:
            return 0
        try:
            outstanding = customer_outstanding_credit_yen(
                stripe, get_secret("STRIPE_SECRET_KEY"), snapshot.customer_id
            )
        except Exception:
            outstanding = 0
        return credit_amount_yen(REFERRAL_APP, outstanding)

    base_url, api_key = supabase_creds()
    try:
        result = confirm_referral(
            base_url,
            api_key,
            token,
            REFERRAL_APP,
            invitee_mode=invitee_mode,
            inviter_mode=inviter_mode,
            invitee_credit_jpy=_credit(invitee_mode, invitee_snapshot),
            inviter_credit_jpy=_credit(inviter_mode, inviter_snapshot),
        )
    except Exception:
        # 次の描画・次の登録で再試行できるよう、済み印を外す
        st.session_state.pop(done_key, None)
        return
    if not result.get("ok"):
        return
    _apply_referral_rewards(result.get("pending_rewards"))
    refresh_referral_status(force=True)
    apply_membership_state(email)
    if result.get("reason") == "confirmed":
        st.session_state["referral_claim_note"] = ("success", referral_note_text(result))


def maybe_apply_pending_rewards() -> None:
    """Stripe 側の処理が残っている確定済み特典を、このセッションで1回処理する。"""
    status = referral_status()
    rewards = status.get("pending_rewards") or []
    if not rewards:
        return
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    done_key = f"referral_rewards_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True
    _apply_referral_rewards(rewards)
    refresh_referral_status(force=True)


def maybe_claim_referral() -> None:
    """?ref= の招待コードを、ログイン済みの本人のアカウントで1回だけ受け付ける。

    受付時点では特典は付かない。最初のレシートを登録した時点で
    maybe_confirm_referral() が両方へ Standard 1ヶ月を付与する。
    SQL 未適用の環境では何も付けず「準備中」とだけ伝える。
    """
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    token = st.session_state.get("un_access_token", "")
    code = pending_referral_code()
    if not email or not token or not code:
        return
    done_key = f"referral_claim_done::{email}"
    if st.session_state.get(done_key):
        return
    st.session_state[done_key] = True
    base_url, api_key = supabase_creds()
    try:
        result = claim_referral(base_url, api_key, token, code, app=REFERRAL_APP)
    except ReferralUnavailable:
        st.session_state["referral_claim_note"] = (
            "info",
            "友達紹介の特典は、ただいま準備中です。準備ができ次第、同じリンクから受け取れます。",
        )
        return
    except Exception:
        st.session_state["referral_claim_note"] = (
            "warning",
            "友達紹介の特典を確認できませんでした。時間をおいて、もう一度リンクを開いてください。",
        )
        return

    st.session_state["referral_claim_note"] = (
        "success" if result.get("ok") else "warning",
        referral_note_text(result),
    )
    if result.get("ok"):
        refresh_referral_status(force=True)
        clear_referral_query_param()
        # 使った招待コードは残さない（次回のログインで二重に使わない）
        st.session_state["referral_code"] = ""
        mark_session_cookie_deleted(REF_COOKIE)
        # すでにレシートを登録済みの人なら、その場で確定する
        maybe_confirm_referral()


def get_admin_emails() -> set[str]:
    """管理者メールは Secrets の ADMIN_EMAILS のみで管理する。"""
    emails: set[str] = set()
    for part in get_secret("ADMIN_EMAILS").replace("\n", ",").split(","):
        em = normalize_email(part)
        if em:
            emails.add(em)
    return emails


def get_monitor_emails() -> set[str]:
    emails = get_admin_emails()
    for k in ("MONITOR_EMAILS", "ALLOWLIST_EMAILS", "TEST_EMAILS"):
        v = get_secret(k)
        if v:
            for part in v.replace("\n", ",").split(","):
                em = normalize_email(part)
                if em:
                    emails.add(em)
    return emails


def get_valid_passcodes() -> list[str]:
    codes = []
    for k in ("PRO_PASSCODES", "PRO_PASSCODE", "ACCESS_CODE"):
        v = get_secret(k)
        if v:
            for part in v.replace("\n", ",").split(","):
                c = part.strip()
                if c and c not in codes:
                    codes.append(c)
    return codes


def fetch_pro_billing_snapshot(email: str):
    """レシー撮る単体の Stripe 契約を引く（UN の契約とは混ぜない）。"""
    api_key = get_secret("STRIPE_SECRET_KEY")
    if not api_key or stripe is None:
        return None
    snapshot = lookup_billing_subscription(
        stripe,
        api_key,
        app=APP_RESHITORU,
        email=normalize_email(email),
        price_ids=configured_price_ids(APP_RESHITORU, get_secret),
        product_ids=(),
    )
    st.session_state["pro_billing_snapshot"] = snapshot
    return snapshot


def current_pro_billing_snapshot(email: str):
    snapshot = st.session_state.get("pro_billing_snapshot")
    if snapshot is not None and normalize_email(getattr(snapshot, "email", "")) == normalize_email(email):
        return snapshot
    try:
        return fetch_pro_billing_snapshot(email)
    except Exception:
        return None


def pro_app_url() -> str:
    """このアプリの公開 URL（確認メールの戻り先）。"""
    return (get_secret("PRO_APP_URL") or DEFAULT_PRO_APP_URL).rstrip("/")


def verified_url() -> str:
    return f"{pro_app_url()}/?verified=1"


def signup_endpoint() -> str:
    """確認メールの戻り先を Pro にする（GoTrue は ?redirect_to= を見る）。"""
    return "signup?redirect_to=" + urllib.parse.quote(verified_url(), safe="")


def register_free_lead(email: str, source: str = "pro_free") -> bool:
    """無料お試しのメールアドレスを un_leads に残す（未ログインでも通る RPC）。

    auth/v1/signup は、確認メールの送信制限や通信エラーで失敗することがある。
    そのときでもメールアドレスだけは残しておきたいので、登録の前にこれを呼ぶ。
    記録できなくても画面は止めない（無料お試しの価値を先に渡す）。
    """
    em = normalize_email(email)
    if not em:
        return False
    try:
        base_url = get_secret("SUPABASE_URL").rstrip("/")
        api_key = get_secret("SUPABASE_KEY")
        if not base_url or not api_key:
            return False
        payload = json.dumps({"p_email": em, "p_source": source}).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/rest/v1/rpc/un_register_lead",
            data=payload,
            headers={
                "apikey": api_key,
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            resp.read()
        return True
    except Exception:
        return False


def remember_free_email(email: str) -> str:
    """無料お試しのメールアドレスを、画面と Cookie（30日）の両方に覚える。"""
    em = normalize_email(email)
    if not em:
        return ""
    st.session_state["pro_free_email"] = em
    _queue_or_write_text_cookie(FREE_COOKIE, em)
    return em


def resend_endpoint() -> str:
    """確認メール再送の戻り先も Pro にする。"""
    return "resend?redirect_to=" + urllib.parse.quote(verified_url(), safe="")


def set_email_confirmation_state(state, token: str = "") -> None:
    """メール確認済み判定をセッションに残す（None は判定材料なし）。"""
    st.session_state["pro_email_confirmed"] = state
    if token:
        st.session_state["_pro_email_confirmation_checked_token"] = token


def remember_pending_email_confirmation(email: str, notice: str = "signup") -> None:
    """確認待ち画面を出すための状態。メールを覚えるだけでは使用権は渡さない。"""
    # 確認待ち状態を先に確定する（Cookie 描画による rerun 中断で
    # 状態が入らないまま画面だけ戻るのを防ぐ）。
    em = normalize_email(email)
    st.session_state["pro_pending_email_confirmation"] = em
    st.session_state["pro_pending_confirmation_notice"] = notice
    st.session_state.pop("_pro_signup_submitting_at", None)
    remember_free_email(em)


def clear_pending_email_confirmation() -> None:
    st.session_state["pro_pending_email_confirmation"] = ""
    st.session_state["pro_pending_confirmation_notice"] = ""


def resolve_email_confirmation(force: bool = False):
    """ログイン中セッションのメール確認済み状態を確定する。

    認証応答に user が無い／判定材料が無い場合は GET /auth/v1/user で
    確かめる。確認できない間は None を返し、呼び出し側でメイン画面を
    出さない（存在しないアドレスのまま使い始められないようにする）。
    """
    token = str(st.session_state.get("un_access_token") or "")
    if not token:
        return None
    state = st.session_state.get("pro_email_confirmed")
    checked_token = str(
        st.session_state.get("_pro_email_confirmation_checked_token") or ""
    )
    if not force and checked_token == token:
        return state
    if not force and state is not None and checked_token:
        # token が回った直後でも、直前の判定があればそれを使う
        # （refresh 応答で判定が更新されれば checked_token も更新される）。
        set_email_confirmation_state(state, token)
        return state
    try:
        state = email_confirmation_state(un_auth_current_user(token))
    except Exception:
        state = None
    set_email_confirmation_state(state, token)
    return state


def sync_existing_records_after_confirmation() -> None:
    """確認完了後に、画面に残っていた明細をクラウドへ同期する。"""
    if not st.session_state.get("records"):
        return
    try:
        synced_existing = sync_records_to_un(st.session_state["records"])
    except Exception:
        return
    if synced_existing > 0:
        st.session_state["last_status"] = (
            "success",
            f"登録済みの {synced_existing} 件をUNへ同期しました",
        )


def render_email_confirmation_pending() -> None:
    """メール確認が終わるまで、撮影・記録などのメインUIを出さない画面。"""
    email = normalize_email(
        st.session_state.get("pro_pending_email_confirmation")
        or st.session_state.get("un_sync_email")
        or st.session_state.get("pro_free_email")
        or ""
    )
    notice = str(st.session_state.get("pro_pending_confirmation_notice") or "signup")

    if signup_plan_choice_for(email) == "standard":
        pending_sub = (
            "登録を完了してログインすると、"
            "Standardのお申し込み（最終確認）へ進めます。"
        )
    else:
        pending_sub = f"登録を完了すると、FREE（月{FREE_MONTHLY_LIMIT}件まで）を使い始められます。"
    st.markdown(
        f"""
        <div class="pro-hero">
          {_pro_logo_html("horizontal", "pro-logo-horizontal", '<div class="pro-brand">レシー撮る</div>')}
          <div class="pro-title">メール確認をお願いします</div>
          <div class="pro-sub">{html.escape(pending_sub)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if notice == "rate_limit":
        st.warning(
            "確認メールの送信が混み合っています。しばらく待ってから再送してください。"
            "既に登録済みの場合はメールは届きませんので、ログインをお試しください。"
        )
    elif notice == "unknown":
        st.warning(
            "メール確認の状態を確認できませんでした。通信環境を確認して、"
            "「確認状況を再確認する」からもう一度お試しください。"
        )
    elif notice in ("unconfirmed", "login"):
        st.warning(EMAIL_NOT_CONFIRMED_MESSAGE)
    else:
        st.info(EMAIL_CONFIRMATION_SENT_MESSAGE)
    if email:
        st.markdown(
            f'<div class="account-line">送信先：{safe_email_html(email)}</div>',
            unsafe_allow_html=True,
        )
    # 青い案内（EMAIL_CONFIRMATION_SENT_MESSAGE）が迷惑メール・登録済み・
    # ログインの案内を含むため、送信直後はその下で同じことを繰り返さない
    # （検収34: 青い箱と灰色の文が重複）。警告を出した場合だけ補足する。
    if notice != "signup":
        st.caption(
            "届かないときは、迷惑メールフォルダと送信先アドレスをご確認ください。"
            "リンクを開いたあとは、この画面でログインしてください。"
        )
    # アプリ紹介は1行だけ（上の見出し下の文と FREE 件数が重なるため）。
    st.markdown(
        '<div class="pro-entry-lead">レシートを撮るだけで経費データに。'
        "撮影 → 読み取り → 出力（CSV）まで、カード登録不要です。</div>",
        unsafe_allow_html=True,
    )
    if pending_referral_code():
        st.caption("友達紹介の招待コードは覚えています。確認後にログインすると受け付けます。")

    _resend_recent = time.time() - float(
        st.session_state.get("_pro_confirmation_resend_at", 0) or 0
    ) < 60
    if st.button(
        "送信中…" if _resend_recent else "確認メールを再送する",
        key="pro_confirmation_resend",
        width="stretch",
        disabled=_resend_recent,
    ):
        st.session_state["_pro_confirmation_resend_at"] = time.time()
        try:
            un_auth_request(
                resend_endpoint(), {"type": "signup", "email": email}
            )
            st.success(
                "確認メールを再送しました。既に登録済みの場合はメールは届きませんので、"
                "ログインをお試しください。"
            )
        except Exception as exc:
            st.error(f"再送できませんでした：{auth_error_hint(exc)}")

    if st.session_state.get("un_access_token"):
        if st.button(
            "確認状況を再確認する", key="pro_confirmation_recheck", width="stretch"
        ):
            state = resolve_email_confirmation(force=True)
            if state is True:
                clear_pending_email_confirmation()
                apply_membership_state(
                    normalize_email(st.session_state.get("un_sync_email", ""))
                )
                sync_existing_records_after_confirmation()
                st.rerun()
            elif state is False:
                st.session_state["pro_pending_confirmation_notice"] = "unconfirmed"
                st.info("まだメール確認が完了していません。")
            else:
                st.session_state["pro_pending_confirmation_notice"] = "unknown"
                st.warning("メール確認の状態を確認できませんでした。")

    if st.button("ログイン画面へ戻る", key="pro_confirmation_back", width="stretch"):
        clear_pending_email_confirmation()
        if st.session_state.get("un_access_token"):
            clear_un_login_state()
        st.session_state["_pro_entry_view"] = "login"
        st.rerun()

    render_legal_toggle("pro_legal_confirmation")


def handle_signup_response(email: str, res: dict, plan: str = "free") -> None:
    """新規登録応答の共通処理。メール確認前はメイン画面へ進ませない。

    登録時に Standard を選んだ人は、選択を覚えておき、メール確認と
    ログインのあとに決済の最終確認へ案内する（確認前は決済へ進ませない）。
    """
    remember_signup_plan_choice(email, plan)
    res = res or {}
    token = str(res.get("access_token") or "")
    state = email_confirmation_state(res)
    st.session_state.pop("_pro_signup_submitting_at", None)
    if not token:
        # 確認メール待ち。登録済みメールでも Supabase は成功のように応答し、
        # メールを送らないことがあるため、待ち画面の文言でその場合も案内する。
        set_email_confirmation_state(None)
        remember_pending_email_confirmation(email, "signup")
        return

    start_un_login(
        email,
        token,
        res.get("refresh_token", ""),
        confirmation_state=state,
    )
    if state is True:
        clear_pending_email_confirmation()
        remember_free_email(email)
        apply_membership_state(email)
        st.session_state["last_status"] = (
            "success",
            (
                "ようこそ。Standardのお申し込み（最終確認）へご案内します。"
                if normalize_signup_plan(plan) == "standard"
                else f"ようこそ。月{FREE_MONTHLY_LIMIT}件まで無料でお使いいただけます。"
            ),
        )
        return

    # セッションが返っても未確認（または判定材料なし）なら使用権は渡さない。
    st.session_state["is_pro"] = False
    st.session_state["pro_email"] = ""
    st.session_state["pro_plan_label"] = ""
    st.session_state["pro_membership_kind"] = ""
    remember_pending_email_confirmation(
        email, "unconfirmed" if state is False else "unknown"
    )


def handle_free_signup(
    email_raw: str,
    password: str,
    plan: str = "free",
    password2: str = "",
    terms_agreed: bool = False,
    marketing_opt_in: bool = False,
) -> None:
    """入口の新規登録。FREE / Standard の選択を覚え、確認完了後に使い始める。"""
    email = normalize_email(email_raw)
    local, _, domain = email.partition("@")
    if not local or "." not in domain or " " in email:
        st.warning("メールアドレスの形式をご確認ください（例: example@gmail.com）。")
        return
    if len(str(password or "")) < 8:
        st.warning("パスワードは8文字以上で設定してください。")
        return
    if password2 and password != password2:
        st.warning("確認用パスワードが一致していません。")
        return
    _consent_error = signup_consent_error(terms_agreed)
    if _consent_error:
        st.warning(_consent_error)
        return

    # 二重押下・連打で確認メールを複数送らない（直近60秒の同一アドレスは
    # 送信済みとして確認待ち画面へ進める）。
    _last = st.session_state.get("_pro_signup_last_attempt") or {}
    if (
        _last.get("email") == email
        and time.time() - float(_last.get("at", 0) or 0) < 60
    ):
        remember_pending_email_confirmation(email, "signup")
        st.rerun()
    st.session_state["_pro_signup_last_attempt"] = {
        "email": email,
        "at": time.time(),
    }
    st.session_state["_pro_signup_submitting_at"] = time.time()

    # 登録処理の間は Cookie コンポーネントを描かない（描くと rerun 要求で
    # 処理が中断され、確認待ち画面へ移れない）。書き込みは次回描画で
    # flush_deferred_cookie_writes() が実行する。
    st.session_state["_pro_defer_cookie_writes"] = True
    try:
        remember_signup_plan_choice(email, plan)
        # 案内メール用リードは事前同意（オプトイン）した方だけ残す。
        if marketing_opt_in:
            register_free_lead(email)

        with st.spinner("登録しています…"):
            try:
                res = un_auth_request(
                    signup_endpoint(),
                    {
                        "email": email,
                        "password": password,
                        "data": signup_consent_metadata(
                            terms_agreed, marketing_opt_in
                        ),
                    },
                )
            except Exception as exc:
                message = str(exc)
                if is_already_registered_error(message):
                    # 登録済みなら確認メールは届かない。待ち画面でログインを案内する。
                    remember_pending_email_confirmation(email, "signup")
                    st.rerun()
                if is_rate_limit_error(message):
                    remember_pending_email_confirmation(email, "rate_limit")
                    st.rerun()
                st.session_state.pop("_pro_signup_submitting_at", None)
                st.session_state.pop("_pro_signup_last_attempt", None)
                st.error(f"登録できませんでした：{auth_error_hint(message)}")
                return

        if (res or {}).get("identities") != []:  # 登録済みのメールは数えない
            count_usage("signup")
        handle_signup_response(email, res or {}, plan)
    finally:
        st.session_state.pop("_pro_defer_cookie_writes", None)
    st.rerun()


# ==========================================
# UN 認証・クラウド同期・Stripe会員判定（統合）
# ==========================================
# 再読み込み（更新）でもメンバーログインが続くように、refresh token を Cookie に預ける
# （UN と同じ仕組み・同じ Supabase アカウント）。
SESSION_COOKIE = "pro_login"


def un_auth_request(endpoint: str, payload: dict) -> dict:
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("Secrets に SUPABASE_URL / SUPABASE_KEY が設定されていません。")

    url = f"{base_url}/auth/v1/{endpoint.lstrip('/')}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"apikey": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = err_json.get("msg") or err_json.get("error_description") or err_json.get("message") or err_body
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


def un_auth_current_user(access_token: str) -> dict:
    """GET /auth/v1/user で現在のユーザーを引く（メール確認済み判定用）。"""
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key or not access_token:
        raise RuntimeError("ログイン状態を確認できませんでした。")
    req = urllib.request.Request(
        f"{base_url}/auth/v1/user",
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = (
                err_json.get("msg")
                or err_json.get("error_description")
                or err_json.get("message")
                or err_body
            )
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


def un_refresh_session_status() -> str:
    """refresh_token で access_token を更新する。

    戻り値: "ok" / "expired"（もう使えない）/ "error"（一時的な失敗）/ "none"。
    一時的な失敗でログイン状態を消さないための区別（消すと再接続のたびに
    ログイン画面へ落ちる）。

    Supabase は更新のたびに refresh token を回すので、Cookie も最新にそろえる。
    """
    refresh_token = st.session_state.get("un_refresh_token", "")
    if not refresh_token:
        return "none"
    try:
        res = un_auth_request("token?grant_type=refresh_token", {"refresh_token": refresh_token})
    except Exception as exc:
        return "expired" if is_expired_refresh_error(exc) else "error"
    new_token = (res or {}).get("access_token", "")
    if not new_token:
        return "expired"
    st.session_state["un_access_token"] = new_token
    if res.get("refresh_token"):
        st.session_state["un_refresh_token"] = res["refresh_token"]
    state = email_confirmation_state(res)
    if state is not None:
        set_email_confirmation_state(state, new_token)
    return "ok"



def un_refresh_session() -> bool:
    return un_refresh_session_status() == "ok"

def un_send_password_reset(email: str) -> dict:
    """パスワード再設定メールを送る（C3）。戻り先はこのアプリ自身。

    新しいパスワードの確定は、ログイン後の「アカウント・設定」の
    パスワード変更で行う（recovery セッションは URL ハッシュで返るため
    Streamlit では受け取れない。メール確認の verified フローと同じ割り切り）。
    """
    return un_auth_request(
        build_recover_endpoint(pro_app_url()),
        {"email": normalize_email(email)},
    )


def un_update_user(access_token: str, payload: dict) -> dict:
    """ログイン中のユーザーを更新する（PUT /auth/v1/user）。"""
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key or not access_token:
        raise RuntimeError("ログイン状態を確認できませんでした。")
    req = urllib.request.Request(
        f"{base_url}/auth/v1/user",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "apikey": api_key,
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err_json = json.loads(err_body)
            msg = err_json.get("msg") or err_json.get("error_description") or err_json.get("message") or err_body
        except Exception:
            msg = err_body
        raise RuntimeError(msg)


def un_change_password(access_token: str, new_password: str) -> dict:
    return un_update_user(access_token, {"password": new_password})


def un_change_email(access_token: str, new_email: str) -> dict:
    """メールアドレス変更（新アドレスへ確認メールが送られる）。"""
    return un_update_user(access_token, {"email": normalize_email(new_email)})


def un_set_marketing_opt_in(access_token: str, opt_in: bool) -> dict:
    """案内メール同意を user_metadata に記録する（配信停止もここ）。"""
    return un_update_user(
        access_token,
        {
            "data": {
                "marketing_email_opt_in": bool(opt_in),
                "marketing_email_opt_in_at": datetime.now(timezone.utc).isoformat(),
            }
        },
    )


# ベータ先行公開の表示（2026-12-22 検収：ベータであることがどこにも書かれていなかった）。
PRO_BETA_NOTE = "ベータ版（先行公開）です。正式版は2027年1月に公開予定です。"


def render_pro_beta_note() -> None:
    """入口（ログイン・新規会員登録）に出す、ベータ先行公開の一行。"""
    st.markdown(
        f'<p class="pro-beta-note">{PRO_BETA_NOTE}</p>',
        unsafe_allow_html=True,
    )


def render_legal_toggle(key: str) -> None:
    """利用規約・プライバシー・解約条件の表示（C4）。

    expander の中からも呼ばれるため、入れ子にできない expander ではなく
    チェックボックスで開閉する。
    """
    if st.checkbox("利用規約・プライバシー・解約条件を表示", key=key):
        st.caption(f"「レシー撮る」は{PRO_BETA_NOTE}")
        app_view = in_android_app()
        if not app_view:
            # 独立ページには料金が載るので、Android アプリでは案内しない
            st.caption(
                "独立ページでも確認できます："
                "[利用規約・プライバシーポリシー・特商法表記]"
                "(https://apps.onleeone.com/legal/)"
            )
        st.markdown(legal_markdown(app_view=app_view))


def start_un_login(
    email: str, token: str, refresh_token: str, confirmation_state=None
) -> None:
    """ログイン成功時に、画面の状態へ保存する（Cookie は次の描画で書き込む）。

    confirmation_state が True でない間は、呼び出し側／入口ゲートで
    メール確認待ち画面に止める（セッションだけでは使用権を渡さない）。
    """
    st.session_state["un_sync_email"] = normalize_email(email)
    st.session_state["un_access_token"] = token
    st.session_state["un_refresh_token"] = refresh_token
    set_email_confirmation_state(confirmation_state, token)
    if confirmation_state is True:
        clear_pending_email_confirmation()
    st.session_state.pop("_pro_login_note", None)
    forget_pending_deletes()


def clear_un_login_state(clear_cookie: bool = True):
    st.session_state["un_sync_email"] = ""
    st.session_state["un_access_token"] = ""
    st.session_state["un_refresh_token"] = ""
    st.session_state["is_pro"] = False
    st.session_state["pro_email"] = ""
    st.session_state["pro_plan_label"] = ""
    st.session_state["pro_membership_kind"] = ""
    set_email_confirmation_state(None)
    st.session_state["_pro_email_confirmation_checked_token"] = ""
    clear_pending_email_confirmation()
    st.session_state["pro_signup_standard_pending"] = False
    st.session_state.pop("_pro_signup_plan_routed_for", None)
    # 紹介の受け取り案内は、ログアウトしたら消す（別の人が同じ画面を使うため）
    st.session_state.pop("referral_claim_note", None)
    st.session_state.pop("referral_status", None)
    # 切り出し待ちのレシート画像も残さない
    st.session_state["pro_multi"] = None
    st.session_state["pro_last_crop"] = None
    if clear_cookie:
        mark_session_cookie_deleted(SESSION_COOKIE)


def _un_send(method: str, url: str, headers: dict, data):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="ignore")
    except urllib.error.URLError as e:
        raise RuntimeError(f"UNサーバーに接続できません: {e.reason}")


def un_rest_request(
    method: str,
    path: str,
    params: dict = None,
    payload=None,
    prefer: str = "",
    extra_headers: dict = None,
):
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("Secrets に SUPABASE_URL / SUPABASE_KEY が設定されていません。")

    url = f"{base_url}/rest/v1/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    token = st.session_state.get("un_access_token", "")
    if not token:
        # anon キーへのフォールバックはしない
        raise RuntimeError("メンバーログインが必要です。画面下からログインし直してください。")

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None

    def _headers(current_token: str) -> dict:
        headers = {
            "apikey": api_key,
            "Authorization": f"Bearer {current_token}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        if extra_headers:
            headers.update(extra_headers)
        return headers

    status, body = _un_send(method, url, _headers(token), data)
    refresh_status = ""
    if status == 401:
        refresh_status = un_refresh_session_status()
        if refresh_status == "ok":
            status, body = _un_send(method, url, _headers(st.session_state["un_access_token"]), data)
    if status >= 400:
        if status == 401:
            if refresh_status in ("ok", "expired"):
                # 更新できても通らない／refresh token 自体が失効＝本当に切れている
                clear_un_login_state()
                raise RuntimeError("セッションの有効期限が切れました。もう一度メンバーログインしてください。")
            # 一時的な通信失敗ではログイン状態を消さない（次の描画で戻れる）
            raise RuntimeError("ログイン状態を確認できませんでした（通信エラー）。少し待ってからもう一度お試しください。")
        raise RuntimeError(f"UN通信エラー ({status}): {body}")
    return json.loads(body) if body else []


def un_rest_get_all(path: str, params: dict = None, page_size: int = 1000, max_pages: int = 100) -> list:
    """PostgREST の 1,000 件上限を超えても欠けないよう Range ヘッダで全件取得する。"""
    rows: list = []
    offset = 0
    for _ in range(max_pages):
        chunk = un_rest_request(
            "GET",
            path,
            params,
            extra_headers={"Range-Unit": "items", "Range": f"{offset}-{offset + page_size - 1}"},
        )
        if not isinstance(chunk, list) or not chunk:
            break
        rows.extend(chunk)
        if len(chunk) < page_size:
            break
        offset += page_size
    return rows


def verify_email_subscription(email: str, trial_ends_at: str = "") -> tuple[bool, str, str, str]:
    """Pro 側の会員判定。戻り値は (会員か, プラン表示, メッセージ, 会員の種類)。

    判定規則は un_billing.lookup_billing_subscription。metadata.app が
    reshitoru の Stripe 契約者だけを MEMBERSHIP_STRIPE とし、UN の契約とは
    混ぜない。Stripe 契約のないモニター枠は MEMBERSHIP_MONITOR、友達紹介の
    無料体験中（trial_ends_at が未来）は MEMBERSHIP_TRIAL として扱う。
    """
    em = normalize_email(email)
    if not em or "@" not in em:
        return False, "", "有効なメールアドレスを入力してください。", ""

    stripe_member = False
    billing_snapshot = None
    api_key = get_secret("STRIPE_SECRET_KEY")
    if api_key and stripe is not None:
        try:
            billing_snapshot = fetch_pro_billing_snapshot(em)
            stripe_member = bool(billing_snapshot and billing_snapshot.is_member)
        except Exception as exc:
            # 照合失敗でもモニター枠の判定は続ける（決済障害で締め出さない）
            stripe_member = False
            st.session_state["pro_billing_snapshot"] = None
            api_error = f"契約照合エラー: {exc}"
        else:
            api_error = ""
    else:
        api_error = ""

    kind = classify_membership(
        em,
        get_monitor_emails(),
        stripe_member=stripe_member,
        trial_active=trial_active(trial_ends_at or trial_end_for(em)),
    )
    if kind == MEMBERSHIP_STRIPE:
        return (
            True,
            membership_status_label(billing_snapshot, APP_RESHITORU),
            "契約を確認しました。",
            kind,
        )
    if kind == MEMBERSHIP_MONITOR:
        return True, "Standard有効中（運営付与枠・決済不要）", "運営付与枠で確認しました。", kind
    if kind == MEMBERSHIP_TRIAL:
        return (
            True,
            trial_label(
                trial_ends_at or trial_end_for(em),
                app=REFERRAL_APP,
                app_view=in_android_app(),
            ),
            "友達紹介の特典期間を確認しました。"
            if in_android_app()
            else "友達紹介のStandard無料期間を確認しました。",
            kind,
        )
    if api_error:
        return False, "", api_error, kind
    return False, "", "このアカウントは現在「FREE」です。", kind


def _tax_rate_note(record: dict) -> str:
    """登録直後のお知らせに足す、税率が要確認のときの一言。"""
    if MIXED_RATE_MARK in str(record.get("摘要・品目") or ""):
        return "（税率が混ざっています：出力の表で行を分けて、金額と税率を直してください）"
    if coerce_tax_rate(record.get("税率(%)")) != TAX_RATE_UNKNOWN:
        return ""
    return "（税率は要確認：出力で選んでください）"


def fill_tax_for_confirmed_rates(previous: list, records: list) -> None:
    """「要確認」から税率を選んだ行は、空の消費税額を選んだ税率で埋める。"""
    unknown = {
        clean_text(rec.get("_row_hash"))
        for rec in previous or []
        if isinstance(rec, dict)
        and coerce_tax_rate(rec.get("税率(%)")) == TAX_RATE_UNKNOWN
    } - {""}
    for rec in records or []:
        if clean_text(rec.get("_row_hash")) not in unknown:
            continue
        rate = coerce_tax_rate(rec.get("税率(%)"))
        if rate > 0 and not parse_yen(rec.get("消費税額")):
            rec["消費税額"] = inclusive_tax_amount(rec.get("税込金額"), rate)


def record_to_transaction(record: dict, email: str, row_hash: str = "") -> dict:
    """画面の1行（日本語カラム）を un_transactions の1行に変換する。

    CF属性の分類は un_common（UN と同じ規則）を使う。
    """
    d_str = normalize_date(record.get("日付"))
    partner = clean_text(record.get("取引先・店名"))
    cat = clean_text(record.get("勘定科目")) or "雑費"
    amt = parse_yen(record.get("税込金額"))
    memo = clean_text(record.get("摘要・品目"))

    return {
        "user_email": email,
        "row_hash": row_hash or make_row_hash(d_str, "出金", partner, amt),
        "tx_date": d_str,
        "flow_type": "出金",
        "partner": partner,
        "category": cat,
        "cf_attribute": classify_cf_attribute(cat, "出金"),
        "amount": amt,
        "memo": memo,
        "source": "kakutei_pro",
        # 検収25・26: 支払方法・登録番号・消費税額もクラウドへ保存する
        # （列が無い環境では送信側で落として再送する）。
        "tax_rate": coerce_tax_rate(record.get("税率(%)")),
        "tax_amount": parse_yen(record.get("消費税額")),
        "invoice_no": clean_text(record.get("インボイス番号")),
        "payment_method": clean_text(record.get("支払方法")),
    }


_RECEIPT_FIELD_KEYS = ("tax_rate", "tax_amount", "invoice_no", "payment_method")


def _is_missing_column_error(exc) -> bool:
    message = str(exc).lower()
    return any(
        marker in message
        for marker in ("pgrst204", "column", "schema cache")
    ) and any(key in message for key in _RECEIPT_FIELD_KEYS)


def un_patch_transaction(email: str, row_hash: str, payload: dict) -> int:
    """1行を row_hash で特定して PATCH する。更新件数を返す。"""
    if not email or not row_hash or not payload:
        return 0
    res = un_rest_request(
        "PATCH",
        "un_transactions",
        {"user_email": f"eq.{email}", "row_hash": f"eq.{row_hash}"},
        payload=payload,
        prefer="return=representation",
    )
    return len(res) if isinstance(res, list) else 0


def is_duplicate_row_hash_error(exc) -> bool:
    """PATCH の row_hash 変更が既存行と衝突したか。"""
    message = str(exc).lower()
    return "409" in message or "23505" in message or "duplicate key" in message


def sync_edited_records(previous: list[dict], current: list[dict]) -> dict:
    """data_editor の編集結果を un_transactions に反映する。

    - 既存行の変更 → PATCH（user_email + row_hash）
    - 日付/取引先/金額が変わったら row_hash も更新する（衝突時は旧 hash のまま再送）
    - 新規行 → 従来の重複スキップ付き INSERT
    - 行削除もクラウドへ反映する（UNと数字をずらさない）
    """
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    if not email or not st.session_state.get("un_access_token"):
        return {
            "updated": 0,
            "added": 0,
            "deleted": 0,
            "failed": [],
            "skipped": True,
            "hash_updates": {},
        }

    result = {
        "updated": 0,
        "added": 0,
        "deleted": 0,
        "failed": [],
        "skipped": False,
        "hash_updates": {},
    }
    previous = previous or []
    current = current or []
    prev_by_hash = {
        clean_text(rec.get("_row_hash")): rec
        for rec in previous
        if isinstance(rec, dict) and clean_text(rec.get("_row_hash"))
    }
    current_hashes = set()

    for record in current:
        if not isinstance(record, dict):
            continue
        row_hash = clean_text(record.get("_row_hash"))

        if not row_hash:
            # 新規追加行（金額があれば保存）。識別キーを振って、次回の編集で PATCH できるようにする
            # 返品（マイナス）も保存する。0 の行だけ飛ばす。
            if parse_yen(record.get("税込金額")) == 0:
                continue
            record["_row_hash"] = make_row_hash(
                normalize_date(record.get("日付")),
                "出金",
                clean_text(record.get("取引先・店名")),
                parse_yen(record.get("税込金額")),
            )
            try:
                result["added"] += sync_records_to_un([record])
            except Exception as exc:
                result["failed"].append(f"追加: {exc}")
            continue

        current_hashes.add(row_hash)
        old = prev_by_hash.get(row_hash)
        if old is None:
            continue

        old_tx = record_to_transaction(old, email, row_hash=row_hash)
        new_tx = record_to_transaction(record, email, row_hash=row_hash)
        new_hash = make_row_hash(
            new_tx["tx_date"], new_tx.get("flow_type", "出金"), new_tx["partner"], new_tx["amount"]
        )
        payload = transaction_patch_payload(old_tx, new_tx, new_row_hash=new_hash)
        if not payload:
            continue
        if parse_yen(new_tx["amount"]) == 0:
            result["failed"].append(
                f"{new_tx['tx_date']} / {new_tx['partner'] or '（取引先なし）'}: 金額が 0 のためクラウドに反映していません"
            )
            continue

        try:
            try:
                updated = un_patch_transaction(email, row_hash, payload)
            except Exception as patch_exc:
                if not _is_missing_column_error(patch_exc):
                    raise
                stripped = {
                    k: v for k, v in payload.items() if k not in _RECEIPT_FIELD_KEYS
                }
                updated = (
                    un_patch_transaction(email, row_hash, stripped)
                    if stripped
                    else 0
                )
            result["updated"] += updated
            if updated > 0 and payload.get("row_hash"):
                # 画面側の識別キーも新しくする（次回編集の PATCH 先が消えないように）
                result["hash_updates"][row_hash] = payload["row_hash"]
        except Exception as exc:
            if "row_hash" in payload and is_duplicate_row_hash_error(exc):
                # 同じ内容の別行が既にある → 識別キーは変えずに内容だけ更新
                payload.pop("row_hash", None)
                try:
                    result["updated"] += un_patch_transaction(email, row_hash, payload)
                    result["failed"].append(
                        "同じ日付・取引先・金額の明細がすでにあるため、識別キーは旧のままで保存しました"
                    )
                except Exception as retry_exc:
                    result["failed"].append(f"更新: {retry_exc}")
            else:
                result["failed"].append(f"更新: {exc}")

    # 検収27: 行削除もクラウドへ同期する（UNと数字をずらさない）。
    deleted_hashes = sorted(set(prev_by_hash) - current_hashes)
    for deleted_hash in deleted_hashes:
        try:
            removed = un_rest_request(
                "DELETE",
                "un_transactions",
                {"user_email": f"eq.{email}", "row_hash": f"eq.{deleted_hash}"},
                prefer="return=representation",
            )
            result["deleted"] += len(removed) if isinstance(removed, list) else 1
        except Exception as exc:
            result["failed"].append(f"削除: {exc}")
    return result


def sync_records_to_un(items: list[dict]) -> int:
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    token = st.session_state.get("un_access_token", "")
    if not email or not token or not items:
        return 0

    rows = []
    for it in items:
        if not isinstance(it, dict):
            continue
        # 登録時に付けたハッシュがあればそれを使う（再同期しても同じ行になる）
        tx = record_to_transaction(it, email, row_hash=clean_text(it.get("_row_hash")))
        if parse_yen(tx.get("amount")) == 0:
            continue
        rows.append(tx)

    if not rows:
        return 0

    dedupe_row_hashes(rows)
    try:
        res = un_rest_request(
            "POST",
            "un_transactions",
            {"on_conflict": "user_email,row_hash"},
            payload=rows,
            prefer="resolution=ignore-duplicates,return=representation",
        )
    except Exception as exc:
        if not _is_missing_column_error(exc):
            raise
        # 列追加SQL未適用の環境では従来列だけで保存する（明細自体は落とさない）
        stripped_rows = [
            {k: v for k, v in row.items() if k not in _RECEIPT_FIELD_KEYS}
            for row in rows
        ]
        res = un_rest_request(
            "POST",
            "un_transactions",
            {"on_conflict": "user_email,row_hash"},
            payload=stripped_rows,
            prefer="resolution=ignore-duplicates,return=representation",
        )
    added = len(res) if isinstance(res, list) else 0
    # UN の付与は、税率で分けた行をまとめて1枚のレシートとして数える。
    receipts = sum(
        1
        for row in (res if isinstance(res, list) else [])
        if not is_split_followup((row or {}).get("memo"))
    )
    if receipts > 0:
        bonus_un = receipts * 20
        reason = f"レシー撮る自動連携（{receipts}件）"
        users = un_rest_request("GET", "un_users", {"user_email": f"eq.{email}", "select": "user_email"})
        if not users:
            un_rest_request(
                "POST",
                "un_users",
                payload={
                    "user_email": email,
                    "opening_balance": 500000,
                    "tax_reserve_rate": 20,
                    "un_balance": 0,
                    "current_stage": "Stage 1：整頓のはじまり",
                },
            )
        try:
            # RLS 有効下でも競合しないようサーバー側で原子的に加算
            un_rest_request("POST", "rpc/un_award", payload={"amount": bonus_un, "reason": reason})
        except Exception as exc:
            message = str(exc)
            if not any(token in message for token in ("404", "PGRST202", "un_award")):
                raise
            # 過渡期フォールバック: RPC 未作成の間だけ従来方式
            un_rest_request(
                "POST",
                "un_wallet_logs",
                payload={"user_email": email, "delta_un": bonus_un, "reason": reason},
            )
            current = un_rest_request("GET", "un_users", {"user_email": f"eq.{email}", "select": "un_balance"})
            if current:
                new_bal = int(current[0].get("un_balance", 0)) + bonus_un
                un_rest_request(
                    "PATCH",
                    "un_users",
                    {"user_email": f"eq.{email}"},
                    payload={"un_balance": new_bal, "updated_at": datetime.utcnow().isoformat() + "Z"},
                )
    return added


def load_records_from_un(email: str) -> list[dict]:
    """クラウド上の Pro 明細を画面用レコードに戻す（リロード・無料枠復元用）。"""
    if not email or not st.session_state.get("un_access_token"):
        return []
    rows = un_rest_get_all(
        "un_transactions",
        {
            "user_email": f"eq.{normalize_email(email)}",
            "source": "eq.kakutei_pro",
            "order": "tx_date.asc,id.asc",
            "select": "*",
        },
    )
    if not isinstance(rows, list):
        return []
    records = []
    for r in rows:
        _rate = coerce_tax_rate(r.get("tax_rate"))
        records.append(
            {
                "日付": str(r.get("tx_date") or "")[:10],
                "取引先・店名": str(r.get("partner") or ""),
                "勘定科目": str(r.get("category") or "雑費"),
                "税込金額": parse_yen(r.get("amount")),
                # 税率・消費税額・登録番号・支払方法は保存列から復元する。
                # 税率が残っていない明細は「要確認」（10%と決めつけない）。
                "税率(%)": _rate,
                "消費税額": (
                    parse_yen(r.get("tax_amount"))
                    or inclusive_tax_amount(r.get("amount"), _rate)
                ),
                "インボイス番号": clean_text(r.get("invoice_no")),
                "支払方法": clean_text(r.get("payment_method")),
                "摘要・品目": str(r.get("memo") or ""),
                "画像ファイル名": "",
                "_row_hash": str(r.get("row_hash") or ""),
                "_created_at": str(r.get("created_at") or ""),
            }
        )
    for _rec in records:
        for _col in ("支払方法", "インボイス番号"):
            _rec[_col] = clean_text(_rec.get(_col))
    return records


# 支払方法が空の行を表の上で見せる文字（保存はしない）
PAYMENT_UNSET_LABEL = "未選択"

RECORDS_RELOAD_SECONDS = 60
RECORDS_INLINE_RETRY_WAIT = 0.5
RECORDS_AUTO_ATTEMPTS = 3


def ensure_records_loaded(force: bool = False):
    """ログイン済みで画面が空のとき、クラウドから明細を復元する。
    これがないとリロードのたびに一覧と無料お試しカウントが 0 に戻る。

    2026-12-14 再検収（2回）: 再読み込み・新しいタブで「今月 0 / 150件」
    「まだレシートがありません」のまま「出力」も押せず、「クラウドの明細を
    読み込み直す」を押すまで過去分が出なかった（その間に同じレシートを撮ると
    二重登録になる）。1回目の読込が失敗・0件だと、そのまま 60 秒は読み直さ
    なかったため。いまは同じ描画の中で少し待って読み直し（失敗は2回、0件は
    1回）、それでも空なら次の描画でも読み直す（セッションで最大
    RECORDS_AUTO_ATTEMPTS 回）。一度読めたあとに空になった（データクリア）
    ときは勝手に戻さない。
    """
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    if not email or not st.session_state.get("un_access_token"):
        return
    if not force and st.session_state.get("records"):
        return
    state_key = f"records_load_state::{email}"
    state = st.session_state.get(state_key)
    if not isinstance(state, dict):
        state = {}
    attempts = int(state.get("attempts") or 0)
    if not force:
        if state.get("result") == "loaded":
            # 一度読めたあとに空になった＝「データクリア」（表示だけ消す操作）。
            # 勝手に戻さない（状態カードのボタンで読み込み直せる）。
            return
        if attempts >= RECORDS_AUTO_ATTEMPTS and state.get("at") and (
            time.time() - float(state["at"]) < RECORDS_RELOAD_SECONDS
        ):
            return
        if attempts >= RECORDS_AUTO_ATTEMPTS:
            attempts = 0  # 60 秒たったら、また数回だけ自動で読み直す
    result, loaded, error = "empty", [], ""
    for attempt in range(3):
        if attempt:
            time.sleep(RECORDS_INLINE_RETRY_WAIT)
        try:
            loaded = load_records_from_un(email)
        except Exception as exc:
            result, error = "error", str(exc)
            continue
        if loaded:
            result = "loaded"
            break
        result, error = "empty", ""
        if attempt >= 1:
            break  # 0件は1回だけ読み直す（本当に0件の人を待たせすぎない）
    st.session_state[state_key] = {
        "at": time.time(),
        "result": result,
        "error": error,
        "attempts": attempts + 1,
    }
    if result == "error":
        st.session_state["records_load_error"] = (
            "クラウドの明細を読み込めませんでした。通信状態を確認して、"
            "「クラウドの明細を読み込み直す」を押してください。"
        )
        st.session_state["last_status"] = ("warning", f"クラウドのデータ読込に失敗しました: {error}")
        return
    st.session_state.pop("records_load_error", None)
    if loaded:
        st.session_state["records"] = loaded
        st.session_state["export_dirty"] = True


def fix_auth_autocomplete() -> None:
    """ログイン欄と新規登録欄で autocomplete を付け分け、Chrome の誤認を防ぐ。

    ログインと新規登録が同じ画面に並ぶため、Chrome がログイン側の
    パスワード欄まで「新しいパスワード」と誤認し、登録済みのユーザーにも
    「安全なパスワード」の生成ポップアップを出していた（2026-12-09 実画面）。
    ウィジェットの key は st-key-<key> クラスとして DOM に出る
    （apply_camera_capture_preference と同じ見分け方）ので、key で欄を
    見分けて、ログイン欄には current-password / username、新規登録欄と
    パスワード変更欄には new-password / username を付ける。

    あわせて、パスワード表示切替（目のアイコン）が iPhone で反応しない
    問題（2026-12-11 実画面）への対処として、目アイコンのタップを
    自前で受けて入力欄の type を切り替える JS も注入する。
    """
    components.html(
        """
        <script>
        (function() {
            const RULES = {
                "pro_gate_login_form_mail": "username",
                "pro_gate_login_form_pw": "current-password",
                "pro_un_login_form_mail": "username",
                "pro_un_login_form_pw": "current-password",
                "pro_free_mail": "username",
                "pro_free_pw": "new-password",
                "pro_free_pw2": "new-password",
                "pro_su_mail": "username",
                "pro_su_pw": "new-password",
                "pro_su_pw2": "new-password",
                "pro_new_pw": "new-password",
                "pro_new_pw2": "new-password"
            };
            function keyOf(el) {
                let node = el;
                for (let i = 0; i < 6 && node; i++) {
                    if (node.classList) {
                        for (const cls of Array.from(node.classList)) {
                            if (cls.indexOf("st-key-") === 0) return cls.slice(7);
                        }
                    }
                    node = node.parentElement;
                }
                return "";
            }
            function fixAuthAutocomplete() {
                const doc = (window.parent && window.parent.document) || document;
                doc.querySelectorAll("input").forEach(function(el) {
                    const ac = RULES[keyOf(el)];
                    if (!ac) return;
                    if (el.getAttribute("autocomplete") !== ac) {
                        el.setAttribute("autocomplete", ac);
                    }
                    // iPhone のパスワード自動入力（Face ID）が欄の役割を
                    // 認識しやすいよう、name と入力補助属性もそろえる。
                    if (ac === "username") {
                        if (el.getAttribute("name") !== "username") el.setAttribute("name", "username");
                        el.setAttribute("inputmode", "email");
                        el.setAttribute("autocapitalize", "none");
                        el.setAttribute("autocorrect", "off");
                        el.setAttribute("spellcheck", "false");
                    } else {
                        if (el.getAttribute("name") !== "password") el.setAttribute("name", "password");
                    }
                });
            }
            function installPasswordToggleFix() {
                const doc = (window.parent && window.parent.document) || document;
                if (!doc || !doc.body || doc.body._pwVisibilityToggleFix) return;
                doc.body._pwVisibilityToggleFix = true;
                let touchStart = null;
                doc.addEventListener("touchstart", function(event) {
                    const t = event.changedTouches && event.changedTouches[0];
                    touchStart = t ? { x: t.clientX, y: t.clientY } : null;
                }, true);
                function onToggle(event) {
                    const target = event.target;
                    let button = target && target.closest
                        ? target.closest('button[aria-label="Show password"], button[aria-label="Hide password"], button[aria-label="パスワードを表示"], button[aria-label="パスワードを隠す"]')
                        : null;
                    if (!button && target && target.closest) {
                        // aria-label が付かない描画でも、パスワード欄の中の
                        // 小さなボタン（目のアイコン）を拾う
                        const cand = target.closest("button");
                        const wrap = cand && cand.closest('[data-testid="stTextInput"]');
                        if (cand && wrap && wrap.querySelector('input[type="password"], input[data-pw-shown]')) {
                            button = cand;
                        }
                    }
                    if (!button) return;
                    if (event.type === "touchend" && touchStart) {
                        const t = event.changedTouches && event.changedTouches[0];
                        if (t && Math.hypot(t.clientX - touchStart.x, t.clientY - touchStart.y) > 12) {
                            return;  // スクロール操作なので切り替えない
                        }
                    }
                    // Streamlit 標準の切替は mousedown の preventDefault と
                    // click の組み合わせで、iPhone（ホーム画面シェルの iframe
                    // 経由）では click が届かず反応しないことがある
                    // （2026-12-11 実画面）。ここで確実に切り替え、標準側の
                    // ハンドラへは渡さない（二重切替の防止）。
                    event.preventDefault();
                    event.stopPropagation();
                    if (event.stopImmediatePropagation) event.stopImmediatePropagation();
                    const now = Date.now();
                    if (button._pwToggleAt && now - button._pwToggleAt < 600) return;
                    button._pwToggleAt = now;
                    const root = button.closest('[data-testid="stTextInput"]') || button.parentElement;
                    const input = root ? root.querySelector("input") : null;
                    if (!input) return;
                    const show = input.type === "password";
                    input.dataset.pwShown = show ? "1" : "";
                    const applyType = function() {
                        input.type = show ? "text" : "password";
                    };
                    applyType();
                    // 自動生成パスワードの自動入力直後は React の再描画で
                    // type が password に戻ることがあるため、少し置いて再適用
                    [50, 200, 500].forEach(function(ms) { setTimeout(applyType, ms); });
                    button.setAttribute("aria-label", show ? "パスワードを隠す" : "パスワードを表示");
                    button.setAttribute("aria-pressed", show ? "true" : "false");
                    button.querySelectorAll("*").forEach(function(node) {
                        const text = (node.textContent || "").trim();
                        if (text === "visibility" || text === "visibility_off") {
                            node.textContent = show ? "visibility_off" : "visibility";
                        }
                    });
                }
                doc.addEventListener("touchend", onToggle, true);
                doc.addEventListener("pointerup", onToggle, true);
                doc.addEventListener("click", onToggle, true);
            }

            function installCredentialStore() {
                const doc = (window.parent && window.parent.document) || document;
                if (!doc || !doc.body || doc.body._pwCredentialStore) return;
                doc.body._pwCredentialStore = true;
                function tryStore(form) {
                    try {
                        const nav = (window.parent && window.parent.navigator) || navigator;
                        if (!nav.credentials || !nav.credentials.store ||
                            typeof PasswordCredential === "undefined") return;
                        const scope = form || doc;
                        const pw = scope.querySelector(
                            'input[autocomplete="new-password"], input[autocomplete="current-password"]');
                        const user = scope.querySelector('input[autocomplete="username"]');
                        if (!pw || !pw.value || !user || !user.value) return;
                        const cred = new PasswordCredential({
                            id: user.value, password: pw.value, name: user.value
                        });
                        nav.credentials.store(cred).catch(function() {});
                    } catch (e) {}
                }
                doc.addEventListener("submit", function(event) {
                    tryStore(event.target);
                }, true);
                doc.addEventListener("click", function(event) {
                    const btn = event.target && event.target.closest
                        ? event.target.closest("button") : null;
                    if (!btn) return;
                    const form = btn.closest("form");
                    if (form && form.querySelector('input[type="password"], input[data-pw-shown]')) {
                        // 送信処理で欄が消える前に保存を促す
                        setTimeout(function() { tryStore(form); }, 300);
                    }
                }, true);
            }
            installPasswordToggleFix();
            installCredentialStore();
            fixAuthAutocomplete();
            [100, 300, 700, 1500].forEach(function(ms) {
                setTimeout(fixAuthAutocomplete, ms);
            });
            try {
                const doc = (window.parent && window.parent.document) || document;
                if (doc && doc.body && !doc.body._proAuthAutocompleteObserver) {
                    doc.body._proAuthAutocompleteObserver = true;
                    const obs = new MutationObserver(function() {
                        fixAuthAutocomplete();
                    });
                    obs.observe(doc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def render_member_login_form(
    form_key: str = "pro_un_login_form",
    submit_label: str = "メンバーログイン",
    prefill_email: str = "",
) -> None:
    """メンバーログインの入力欄と処理（入口の画面と画面下の両方で使う）。

    prefill_email は、このブラウザが覚えているメールアドレス（FREE_COOKIE）を
    最初から入れておくためのもの。再入力の手間を省く。
    """
    fix_auth_autocomplete()
    with st.form(form_key):
        u_mail = st.text_input(
            "メールアドレス",
            placeholder="example@gmail.com",
            key=f"{form_key}_mail",
            value=prefill_email,
        )
        u_pw = st.text_input("パスワード", type="password", key=f"{form_key}_pw")
        login_submitted = st.form_submit_button(submit_label, width="stretch")
    # 通信中に何も出ずに固まったように見えないよう、押した直後から応答を返す
    if login_submitted:
        if not u_mail or not u_pw:
            st.warning("メールアドレスとパスワードを入力してください。")
        else:
            with st.spinner("ログインしています…"):
                try:
                    res = un_auth_request(
                        "token?grant_type=password",
                        {"email": normalize_email(u_mail), "password": u_pw},
                    )
                    token = res.get("access_token", "")
                    if token:
                        em = normalize_email(u_mail)
                        state = email_confirmation_state(res)
                        start_un_login(
                            em,
                            token,
                            res.get("refresh_token", ""),
                            confirmation_state=state,
                        )
                        if state is True:
                            apply_membership_state(em)
                            sync_existing_records_after_confirmation()
                        else:
                            # 未確認／判定材料なしのセッションではメインへ進ませず、
                            # 入口ゲートで確認待ち画面に止める。
                            st.session_state["is_pro"] = False
                            st.session_state["pro_email"] = ""
                            st.session_state["pro_plan_label"] = ""
                            st.session_state["pro_membership_kind"] = ""
                            remember_pending_email_confirmation(
                                em,
                                "unconfirmed" if state is False else "unknown",
                            )
                        st.rerun()
                    else:
                        st.session_state["pro_login_error"] = "サーバーからログイン情報が返りませんでした。"
                except Exception as exc:
                    st.session_state["pro_login_error"] = str(exc)

    # フォームの中にボタンを置けないので、失敗の案内は外に出す。
    # メール未確認だけは原文エラーを出さず、確認待ち画面へ送る。
    login_error = st.session_state.pop("pro_login_error", "")
    if login_error:
        if is_email_not_confirmed_error(login_error):
            remember_pending_email_confirmation(
                normalize_email(u_mail), "unconfirmed"
            )
            st.rerun()
        hint = auth_error_hint(login_error)
        st.error(f"ログインできませんでした：{hint}")

    # パスワード再設定（C3）。expander の中からも呼ばれるためチェックボックスで開閉する
    if st.checkbox("パスワードを忘れた方", key=f"{form_key}_reset_toggle"):
        st.caption(
            "登録したメールアドレス宛てに、再設定のご案内メールをお送りします。"
            "メール内のリンクを開くと、新しいパスワードを決める画面が開きます。"
        )
        if u_mail:
            st.caption(f"送信先：{u_mail}（別のアドレスに送る場合は下に入力）")
        reset_mail = st.text_input(
            "別のアドレスに送る場合のみ入力",
            placeholder="example@gmail.com",
            key=f"{form_key}_reset_mail",
            value="",
        ) or u_mail
        if st.button("再設定メールを送る", key=f"{form_key}_reset_send", width="stretch"):
            if "@" not in str(reset_mail or ""):
                st.warning("正しいメールアドレスを入力してください。")
            else:
                try:
                    un_send_password_reset(reset_mail)
                    st.success(
                        "再設定のご案内メールを送りました。届かない場合は、迷惑メールフォルダもご確認ください。"
                    )
                except Exception as exc:
                    st.error(f"送信できませんでした：{auth_error_hint(exc)}")


def verified_note() -> str:
    """確認メールのリンクから戻ってきたときの案内。"""
    if st.query_params.get("verified") != "1":
        return ""
    return (
        "メールアドレスの確認が完了しました。「ログイン」から、登録した"
        "メールアドレスとパスワードでお入りください（明細がクラウドに保存されます）。"
    )


def render_referral_copy_button(link: str) -> None:
    """招待リンクをワンタップでコピーするボタン（クリップボード）。"""
    if not link:
        return
    components.html(
        """
        <style>
          html, body { margin: 0; padding: 0; background: transparent; }
          #pro-copy-link {
            width: 100%; height: 46px; margin: 0;
            border-radius: 999px; border: 1px solid #8B6B3D; background: #8B6B3D;
            color: #FFFFFF; cursor: pointer;
            font: 400 16px "Noto Sans JP", -apple-system, BlinkMacSystemFont, sans-serif;
            letter-spacing: 0.06em;
          }
          #pro-copy-link.done { background: #0E7A72; border-color: #0E7A72; }
        </style>
        <button id="pro-copy-link" type="button">招待リンクをコピー</button>
        <script>
        (function () {
          var text = __LINK__;
          var btn = document.getElementById("pro-copy-link");
          if (!btn) return;
          function done() {
            btn.textContent = "コピーしました";
            btn.classList.add("done");
          }
          function fallback() {
            var area = document.createElement("textarea");
            area.value = text;
            document.body.appendChild(area);
            area.select();
            try { document.execCommand("copy"); } catch (e) {}
            area.remove();
            done();
          }
          btn.addEventListener("click", function () {
            if (navigator.clipboard && navigator.clipboard.writeText) {
              navigator.clipboard.writeText(text).then(done, fallback);
            } else {
              fallback();
            }
          });
        })();
        </script>
        """.replace("__LINK__", json.dumps(link, ensure_ascii=False)),
        height=52,
    )


def render_referral_section() -> None:
    """友達紹介（招待リンクのコピー・共有と、無料体験の残り）。ログイン中の人だけ。"""
    email = normalize_email(st.session_state.get("un_sync_email", ""))
    if not email:
        return
    status = refresh_referral_status()
    with st.expander(card_title(REFERRAL_APP), expanded=False):
        st.markdown(
            f'<div class="referral-copy">{html.escape(card_body(REFERRAL_APP, app_view=in_android_app())).replace(chr(10), "<br>")}</div>'
            f'<div class="referral-state">'
            f'{html.escape(trial_summary(status.get("trial_ends_at"), status.get("invite_count"), app=REFERRAL_APP, claim_status=status.get("claim_status", ""), app_view=in_android_app()))}'
            f'</div>',
            unsafe_allow_html=True,
        )
        if not status.get("available"):
            st.info(
                "友達紹介の特典は、ただいま準備中です。準備ができ次第、この画面に招待リンクが出ます。"
            )
            return
        code = normalize_code(status.get("code"))
        link = referral_link(pro_app_url(), code)
        if not link:
            st.info("招待リンクを準備しています。少し待ってから画面を再読み込みしてください。")
            return
        st.markdown('<div class="referral-label">あなたの招待リンク</div>', unsafe_allow_html=True)
        st.markdown(
            f'<div class="referral-link">{html.escape(link)}</div>', unsafe_allow_html=True
        )
        render_referral_copy_button(link)
        targets = share_targets(link, REFERRAL_APP, app_view=in_android_app())
        columns = st.columns(3)
        for column, label, key in zip(
            columns, ("LINE", "X", "メール"), ("line", "x", "mail")
        ):
            if targets.get(key):
                column.link_button(label, targets[key], width="stretch")


def _help_expander(label: str, text: str) -> None:
    """長い説明は常時出さず、見出しを押したときだけ開く。"""
    key = "help_" + hashlib.md5(label.encode("utf-8")).hexdigest()[:10]
    with st.expander(label, expanded=False, key=key):
        st.caption(text)


def render_signup_plan_choice(key: str) -> str:
    """新規登録時の FREE / Standard 選択（既定は FREE、選択中を強調）。

    比較カードと切り替えを並べ、選んだ方だけ濃く塗る。Standard を選んでも
    その場では課金せず、メール確認とログインのあと最終確認へ案内する。
    戻り値は "free" / "standard"。
    """
    if in_android_app():
        st.caption(f"FREE：月{FREE_MONTHLY_LIMIT}件まで（無料・カード登録不要）")
        return "free"
    selected = st.segmented_control(
        "プランを選んでください",
        ["FREE", "Standard"],
        default="FREE",
        key=key,
        width="stretch",
    )
    choice = normalize_signup_plan(selected or "FREE")
    free_class = "pro-plan-card is-selected" if choice == "free" else "pro-plan-card"
    standard_class = (
        "pro-plan-card is-selected" if choice == "standard" else "pro-plan-card"
    )
    st.markdown(
        f"""
        <div class="pro-plan-grid">
          <div class="{free_class}">
            <div class="pro-plan-name">FREE</div>
            <div class="pro-plan-detail">月{FREE_MONTHLY_LIMIT}件まで<br>無料・カード登録不要</div>
          </div>
          <div class="{standard_class}">
            <div class="pro-plan-name">Standard</div>
            <div class="pro-plan-detail">月{PAID_MONTHLY_LIMIT:,}件まで<br>月額550円（税込）</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if choice == "standard":
        st.caption(
            "Standardは、メール確認とログインのあとに"
            "お申し込み前の最終確認へ進みます（この画面では課金されません）。"
        )
    else:
        st.caption("FREEで始めて、あとからいつでもStandardへ変更できます。")
    return choice


def _render_pro_signup_intro(entry_title: str) -> None:
    """新規会員登録画面の中に置く説明（写真ヒーロー＋3ステップ＋注記）。

    最初の画面はロゴ＋ログイン＋FREEボタンだけに絞る（2026-12-11 Kim 指示）。
    説明はすべて FREE ボタンの先（登録画面）へ移し、登録フォームの下に置く。
    注意: この HTML は行頭インデントなしで書く。空行（ロゴのみで
    entry_title が空のとき）のあとに4スペース以上インデントした行が
    続くと Markdown のコードブロック扱いになり、生タグが画面に出る
    （2026-12-11 実画面）。
    """
    standard_note = (
        "" if in_android_app() else "Standardを選んだ方は、確認とログインのあと最終確認へ進みます。"
    )
    st.markdown(
        f"""<div class="pro-signup-intro">
<div class="pro-photo-hero">
<div class="pro-photo-badge">{html.escape(monthly_free_badge_text(FREE_MONTHLY_LIMIT))}</div>
<div class="pro-photo-body">
{entry_title}
<div class="pro-photo-sub">レシートを撮るだけで経費データに。<br>確定申告の準備がぐっとラクになります。</div>
</div>
</div>
<div class="step-grid">
<div class="step-card">
<div class="step-num">1</div>
<div class="step-title">撮影</div>
<div class="step-sub">カメラを向けるだけ</div>
</div>
<div class="step-card">
<div class="step-num">2</div>
<div class="step-title">読み取り</div>
<div class="step-sub">日付・店名・金額を自動で</div>
</div>
<div class="step-card">
<div class="step-num">3</div>
<div class="step-title">出力</div>
<div class="step-sub">CSV・画像ZIP</div>
</div>
</div>
<div class="free-note">登録後、確認メールのリンクを開くと使い始められます。FREEはクレジットカード不要で月{FREE_MONTHLY_LIMIT}件まで（毎月1日・日本時間にリセット）。{standard_note}</div>
</div>
""",
        unsafe_allow_html=True,
    )



def _pro_entry_is_returning(saved_free_email: str) -> bool:
    """この端末で使ったことがある人か（ログインを先に出すかの判定）。

    Cookie にメールアドレスが残っている、またはログイン Cookie があったのに
    戻れなかった（期限切れ・通信エラー）人は登録済みとみなす。
    """
    if saved_free_email:
        return True
    return st.session_state.get("_pro_boot_restore_status") in ("expired", "error")


def _render_pro_first_visit_intro() -> None:
    """はじめて来た人向けの入口の説明（何をするアプリか・3ステップ・料金）。

    テスター指摘（2026-12-17）：アプリの説明がないままログインから始まると
    登録が増えない。2026-12-11 の「入口はログイン主役」を改め、はじめての
    人には説明と「登録なしでまず体験する」を先に見せる（ONLEE 指示）。
    料金の文言は登録画面の free-foot と同じ。
    注意: HTML は行頭インデントなしで書く（Markdown のコードブロック化防止）。
    """
    # Android アプリでは Standard の料金を出さない（plan_foot_html と同じ）
    paid_plan = (
        ""
        if in_android_app()
        else f"　／　<strong>Standard：月{PAID_MONTHLY_LIMIT:,}件まで</strong>（月額 550円／年額 5,500円・税込）"
    )
    st.markdown(
        f"""<div class="pro-first-intro">
<div class="pro-entry-lead">レシートを撮るだけで経費データに。</div>
<div class="pro-first-sub">日付・店名・金額を自動で読み取り、会計ソフト（freee・マネーフォワード・弥生）用のCSVで保存できます。</div>
<div class="step-grid">
<div class="step-card">
<div class="step-num">1</div>
<div class="step-title">撮影</div>
<div class="step-sub">カメラを向けるだけ</div>
</div>
<div class="step-card">
<div class="step-num">2</div>
<div class="step-title">読み取り</div>
<div class="step-sub">日付・店名・金額を自動で</div>
</div>
<div class="step-card">
<div class="step-num">3</div>
<div class="step-title">出力</div>
<div class="step-sub">CSV・画像ZIP</div>
</div>
</div>
<div class="free-foot">FREE：月{FREE_MONTHLY_LIMIT}件まで{paid_plan}。</div>
</div>
""",
        unsafe_allow_html=True,
    )


# 登録なし体験（入口）からも使うため、入口より前で定義する。
# 入口は会員判定の途中で st.stop() するので、後ろで定義した関数は
# 入口の時点ではまだ存在しない（2026-12-17 NameError の修正）。
def optimize_image(file_bytes: bytes, max_px: int = 1200, quality: int = 72) -> bytes:
    try:
        img = Image.open(io.BytesIO(file_bytes))
        # 大きい JPEG は展開の段階で小さくする（全部展開するとメモリを数倍使う）。
        if max(img.size) > max_px:
            img.draft(img.mode, (img.width * max_px // max(img.size), img.height * max_px // max(img.size)))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_px:
            scale = max_px / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()
    except Exception:
        return file_bytes


def apply_camera_capture_preference():
    components.html(
        """
        <script>
        (function() {
            // ラベルは label_visibility="collapsed" で隠しているため、文字ではなく
            // ウィジェットの key（st-key-...）と aria-label で種類を見分ける。
            function keyOf(box) {
                let holder = box;
                while (holder) {
                    for (const cls of Array.from(holder.classList || [])) {
                        if (cls.indexOf("st-key-") === 0) return cls.slice(7);
                    }
                    holder = holder.parentElement;
                }
                return "";
            }
            function kindOf(box) {
                const key = keyOf(box);
                if (key.indexOf("un_cam_up_") === 0 || key.indexOf("cam_up_") === 0) return "camera";
                if (key.indexOf("shot_up_") === 0) return "screenshot";
                if (key.indexOf("excel_") === 0) return "excel";
                if (key.indexOf("un_receipt_upload_") === 0 || key.indexOf("up_") === 0) return "upload";
                const zone = box.querySelector('[data-testid="stFileUploaderDropzone"]');
                const label = (zone && zone.getAttribute("aria-label")) || box.innerText || "";
                if (label.indexOf("撮影") >= 0) return "camera";
                if (label.indexOf("スクショ") >= 0) return "screenshot";
                if (label.indexOf("Excel") >= 0) return "excel";
                if (label.indexOf("画像") >= 0 || label.indexOf("PDF") >= 0) return "upload";
                return "";
            }
            function bindCaptureInputs() {
                const doc = (window.parent && window.parent.document) || document;
                const uploaders = doc.querySelectorAll('[data-testid="stFileUploader"]');
                uploaders.forEach(function(box) {
                    const kind = kindOf(box);
                    if (!kind) return;
                    const inp = box.querySelector('input[type="file"]');
                    // data-pro-btn はアップロードボタンだけに付ける
                    // （チップの削除ボタンや Add files には付けない）。
                    let btn = null;
                    box.querySelectorAll('button').forEach(function(b) {
                        const a = b.getAttribute('aria-label') || '';
                        const isChipBtn = b.closest('[data-testid="stFileChips"]') !== null
                            || a === 'Add files'
                            || a.indexOf('Remove ') === 0
                            || a.indexOf('Cancel upload') === 0;
                        if (isChipBtn) {
                            if (b.getAttribute('data-pro-btn')) b.removeAttribute('data-pro-btn');
                        } else if (!btn) {
                            btn = b;
                        }
                    });
                    if (inp) {
                        if (kind === "camera") {
                            inp.setAttribute("accept", "image/*");
                            inp.setAttribute("capture", "environment");
                        } else {
                            inp.removeAttribute("capture");
                        }
                    }
                    if (btn && btn.getAttribute("data-pro-btn") !== kind) {
                        btn.setAttribute("data-pro-btn", kind);
                    }
                });
            }
            bindCaptureInputs();
            [100, 300, 700, 1500].forEach(function(ms) {
                setTimeout(bindCaptureInputs, ms);
            });
            try {
                const doc = (window.parent && window.parent.document) || document;
                if (doc && doc.body && !doc.body._kakuteiBtnObserver) {
                    doc.body._kakuteiBtnObserver = true;
                    const obs = new MutationObserver(function() {
                        bindCaptureInputs();
                    });
                    obs.observe(doc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def _step_label(num: int, text: str) -> str:
    """段階ラベル（円形バッジ＋言葉＋右へ伸びる細い線）の HTML。

    数字はボタンの外に置く（「3 出力」のようにボタンへ入れない）。
    """
    first = " pro-step-label-first" if num == 1 else ""
    return (
        f'<div class="pro-step-label{first}">'
        f'<span class="pro-step-num">{num}</span>'
        f"<span>{html.escape(text)}</span></div>"
    )


# 登録なし体験で読み取るサンプルレシート（実在の店・番号は使わない）。
# 画面のレシート絵と同じ内容を、本番と同じ receipt_to_record に通す。
GUEST_SAMPLE_RECEIPT = {
    "date": "2026-12-09",
    "store": "サンプル文具店",
    "category": "消耗品費",
    "category_confidence": "high",
    "amount": 1280,
    "tax_rate": 10,
    "tax_amount": 116,
    "invoice_no": "",
    "payment_method": "現金",
    "summary": "ボールペン・ノート",
}
# 自分のレシートを実際に読み取れる回数（このブラウザのセッションごと）。
# 登録なしで AI 読み取りを使い放題にしないための上限。
GUEST_OWN_READ_LIMIT = 3


GUEST_IMAGE_MAX_PX = 1200
GUEST_IMAGE_QUALITY = 72


def _guest_light_image(raw: bytes):
    """体験で撮った・選んだ写真を、読み取りと保存の両方に使う軽い画像にする。

    2026-12-17 ONLEE 要望：撮影した写真も、既に撮ってある写真も軽くして
    保存したい（軽くするのはこのアプリの基本）。出すのは JPEG か PNG だけ。
    - PNG（スクリーンショットなど）は PNG のまま、長い辺を縮めて最適化。
    - それ以外（カメラの写真・HEIC など）は JPEG（画質 GUEST_IMAGE_QUALITY）。
    長い辺は GUEST_IMAGE_MAX_PX（文字は読める大きさ）。iPhone の HEIC は
    pillow-heif で開く。開けないときは (元のバイト列, None) を返す。
    """
    try:
        import pillow_heif  # requirements.txt にある。無い環境では HEIC を開けない。

        pillow_heif.register_heif_opener()
    except Exception:
        pass
    try:
        img = Image.open(io.BytesIO(raw))
        is_png = (img.format or "").upper() == "PNG"
        # 大きい JPEG は展開の段階で小さくする（全部展開するとメモリを数倍使う）。
        if max(img.size) > GUEST_IMAGE_MAX_PX:
            side = max(img.size)
            img.draft(img.mode, (img.width * GUEST_IMAGE_MAX_PX // side, img.height * GUEST_IMAGE_MAX_PX // side))
        img = ImageOps.exif_transpose(img)
        w, h = img.size
        if max(w, h) > GUEST_IMAGE_MAX_PX:
            scale = GUEST_IMAGE_MAX_PX / float(max(w, h))
            img = img.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))),
                Image.Resampling.LANCZOS,
            )
        buf = io.BytesIO()
        if is_png:
            if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                img = img.convert("RGBA")
            img.save(buf, format="PNG", optimize=True)
            return buf.getvalue(), "image/png"
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, format="JPEG", quality=GUEST_IMAGE_QUALITY, optimize=True)
        return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw, None


def _locate_receipts(jpeg: bytes) -> list:
    """レシートが何枚あるかを AI に探してもらう（読み取り件数には数えない）。"""
    return locate_receipts(get_secret("GEMINI_API_KEY"), jpeg, model=PRIMARY_MODEL)


# 体験で複数枚を探すときの写真の大きさ（大きい写真をそのまま展開せず、メモリを抑える）
GUEST_SCAN_MAX_PX = 2400


def _guest_scan(raw: bytes):
    """体験の写真にレシートが何枚あるか調べる。調べられなければ None。"""
    return scan_photo(raw, locate=_locate_receipts, max_px=GUEST_SCAN_MAX_PX)


def _guest_image(payload: bytes, mime: str) -> dict:
    """CSV と一緒に手元へ保存する画像（この画面のメモリにだけ置く）。"""
    ext = {"application/pdf": "pdf", "image/heic": "heic", "image/png": "png"}.get(mime, "jpg")
    return {"bytes": payload, "ext": ext, "mime": mime}


def _guest_parts(parsed: dict) -> list:
    """1枚の読み取り結果を行にする（税率が混ざれば分ける）。金額が読めなければ空。"""
    if not parse_yen(receipt_to_record(parsed).get("税込金額")):
        return []
    return [receipt_to_record(part) for part in split_receipt(parsed)]


def _guest_read_crops(key: str, crops: list) -> list:
    """切り出したレシートを並列で読む。読めた分の {parts, image} を返す。"""
    lights = [_guest_light_image(crop) for crop in crops]
    results = analyze_receipts_parallel(
        key,
        [{"data_bytes": payload, "mime_type": mime or "image/jpeg"} for payload, mime in lights],
        model=PRIMARY_MODEL,
    )
    batch = []
    for (payload, mime), result in zip(lights, results):
        parts = _guest_parts(result["parsed"]) if result["ok"] else []
        if parts:
            batch.append({"parts": parts, "image": _guest_image(payload, mime or "image/jpeg")})
    return batch


def _guest_read_own_receipt(uploaded_file) -> None:
    """登録なし体験で、自分のレシートを本番と同じ AI で読み取る（保存しない）。

    画面の記録（records）・クラウド・月の件数には一切入れない。
    結果は _pro_guest_record（1枚）か _pro_guest_batch（1枚の写真に複数）に
    だけ置き、画面を閉じれば消える。
    複数枚は1枚ずつに分けて読み、読めた枚数を体験の回数に数える
    （2026-12-30 ONLEE「잘라 읽은 영수증 장수를 기준」、12-31「체험판에도 넣어」）。
    回数が足りないときは、残りの回数の分だけ読む。
    """
    used = int(st.session_state.get("_pro_guest_reads", 0))
    st.session_state["_pro_guest_reads"] = used + 1
    raw = uploaded_file.getvalue()
    if not raw:
        st.session_state["_pro_guest_error"] = "空のファイルでした。もう一度選んでください。"
        return
    name = (uploaded_file.name or "").lower()
    ftype = (uploaded_file.type or "").lower()
    if ftype == "application/pdf" or name.endswith(".pdf"):
        payload, mime = raw, "application/pdf"
    else:
        payload, mime = _guest_light_image(raw)
        if mime is None:
            # 開けなかった画像はそのまま読み取りに回す（保存も元の形式）。
            mime = "image/heic" if (name.endswith(".heic") or "heic" in ftype) else (ftype or "image/jpeg")
    key = get_secret("GEMINI_API_KEY")
    # 写真全体の読み取りは、レシートを分けるのと同時に始める
    # （レシートが1枚の写真では、待ち時間が増えないように）。
    pool = ThreadPoolExecutor(max_workers=1)
    whole = pool.submit(
        lambda: analyze_receipt_bytes(key, payload, mime_type=mime, model=PRIMARY_MODEL)
    )
    pool.shutdown(wait=False)
    scan = None if mime in ("application/pdf", "image/png") else _guest_scan(raw)
    if scan is not None and scan.count >= 2:
        crops = scan.crops[: max(1, GUEST_OWN_READ_LIMIT - used)]
        batch = _guest_read_crops(key, crops)
        if batch:
            st.session_state["_pro_guest_reads"] = used + len(batch)
            st.session_state["_pro_guest_batch"] = batch
            st.session_state["_pro_guest_found"] = (scan.count, len(crops))
            st.session_state["_pro_guest_source"] = "own"
            return
    try:
        parsed = whole.result()
    except Exception as exc:
        st.session_state["_pro_guest_error"] = (
            "いま読み取りが混み合っています。少し待ってからもう一度お試しください。"
            if ocr_error_is_busy(exc)
            else "読み取れませんでした。明るい場所でレシート全体が入るように撮るか、"
            "サンプルでお試しください。"
        )
        return
    parts = _guest_parts(parsed)
    if not parts:
        st.session_state["_pro_guest_error"] = (
            "金額を読み取れませんでした。レシート全体が入るように撮り直してください。"
        )
        return
    st.session_state["_pro_guest_record"] = parts
    st.session_state["_pro_guest_source"] = "own"
    # 撮ったレシート画像は、CSV と一緒に手元へ保存できるよう、この画面の
    # セッション（メモリ）にだけ置く。サーバーやクラウドには保存しない。
    st.session_state["_pro_guest_image"] = _guest_image(payload, mime)


# 登録なし体験の画面（components/pro_trial）。2026-12-18 ONLEE 指示：
# 新しい体験画面で、撮影もサンプルも同じ画面の中で読み取りまで進める。
_PRO_TRIAL_COMPONENT = None
_PRO_TRIAL_COMPONENT_TRIED = False
# 画面から届く画像の上限（8MB を超える写真は画面側で縮めてから送る）。
GUEST_UPLOAD_MAX_BYTES = 12 * 1024 * 1024
GUEST_TRIAL_PAYMENTS = ("現金", "クレジットカード", "電子マネー・QR", "振込", "不明")
GUEST_TRIAL_EDIT_FIELDS = (
    "日付",
    "取引先・店名",
    "勘定科目",
    "税込金額",
    "税率(%)",
    "消費税額",
    "インボイス番号",
    "支払方法",
    "摘要・品目",
)


def _pro_trial_component():
    """登録なし体験の画面部品。読めなければ None。"""
    global _PRO_TRIAL_COMPONENT, _PRO_TRIAL_COMPONENT_TRIED
    if _PRO_TRIAL_COMPONENT_TRIED:
        return _PRO_TRIAL_COMPONENT
    _PRO_TRIAL_COMPONENT_TRIED = True
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "components", "pro_trial")
    if not os.path.isfile(os.path.join(path, "index.html")):
        return None
    try:
        _PRO_TRIAL_COMPONENT = components.declare_component("pro_trial", path=path)
    except Exception:
        _PRO_TRIAL_COMPONENT = None
    return _PRO_TRIAL_COMPONENT


class _GuestUpload:
    """画面から届いた画像を、st.file_uploader の戻り値と同じ形にする。"""

    def __init__(self, data: bytes, name: str, mime: str):
        self._data = data
        self.name = name
        self.type = mime

    def getvalue(self) -> bytes:
        return self._data


def _guest_trial_rows() -> list:
    rows = st.session_state.get("_pro_trial_rows")
    if not isinstance(rows, list):
        rows = []
        st.session_state["_pro_trial_rows"] = rows
    return rows


def _guest_trial_add(record: dict, image, source: str, group: str = "", photo=None) -> None:
    rows = _guest_trial_rows()
    # group は税率で分けた行をまとめる印（同じレシート＝同じ画像）。
    row = {"record": record, "image": image, "source": source, "group": group}
    if photo:
        # 1枚の写真から分けた複数のレシートをまとめる印（画面の切り替えに使う）。
        row["photo"] = photo
    rows.append(row)
    st.session_state["_pro_trial_rev"] = int(st.session_state.get("_pro_trial_rev", 0)) + 1


def _guest_trial_edit(idx, record) -> None:
    """画面で直した値を行に入れる（決めた欄だけ・金額は整数）。"""
    rows = _guest_trial_rows()
    if not isinstance(record, dict) or not isinstance(idx, int) or not 0 <= idx < len(rows):
        return
    target = rows[idx]["record"]
    for col in GUEST_TRIAL_EDIT_FIELDS:
        if col not in record:
            continue
        value = record.get(col)
        if col in ("税込金額", "消費税額"):
            target[col] = parse_yen(value)
        elif col == "税率(%)":
            target[col] = coerce_tax_rate(value)
        else:
            target[col] = str(value or "")[:200]


def _pro_trial_start_guide() -> None:
    """体験に入るたびに、使い方を 1/4 から開かせる（2026-12-23 ONLEE）。

    ?trial=1 で入ったときと、入口の「登録なしでまず体験する」を押したときに
    数を 1 つ進める。画面はこの数が変わったら、前にどこまで見たかに関係なく
    使い方を 1 枚目から開く。
    """
    st.session_state["_pro_trial_guide_open"] = (
        int(st.session_state.get("_pro_trial_guide_open", 0)) + 1
    )


def _guest_trial_apply_browser_reads(value) -> None:
    """ブラウザに残っている体験の読み取り回数を、この画面の回数に反映する。

    回数はこの画面（Streamlit のつながり）で数えていたため、新しいタブや
    再読み込みで「あと3回」に戻っていた（2026-12-22 再検収）。ONLEE 指示：
    体験はサーバーで数えず、ブラウザに記録する。少ない方へは戻さない
    （大きい方を採る）。ブラウザの記録を消すと戻るのは、了解済み。
    """
    try:
        n = int(value)
    except (TypeError, ValueError):
        return
    n = max(0, min(n, GUEST_OWN_READ_LIMIT))
    if n > int(st.session_state.get("_pro_guest_reads", 0)):
        st.session_state["_pro_guest_reads"] = n


def _guest_trial_handle(event) -> None:
    """画面からの操作を 1 回だけ処理する（同じ id は二度処理しない）。"""
    if not isinstance(event, dict):
        return
    event_id = str(event.get("id") or "")
    if not event_id or event_id == st.session_state.get("_pro_trial_done"):
        return
    st.session_state["_pro_trial_done"] = event_id
    ack = {"id": event_id, "error": ""}
    kind = event.get("kind")
    # どの操作にも、ブラウザに残っている読み取り回数が付いてくる
    _guest_trial_apply_browser_reads(event.get("known"))
    if kind == "reads":
        pass  # 回数を合わせるだけ（上で反映済み）
    elif kind == "saved":
        count_usage("trial_export")
    elif kind == "sample":
        count_usage("trial_sample")
        _guest_trial_add(receipt_to_record(GUEST_SAMPLE_RECEIPT), None, "sample")
        st.session_state["_pro_guest_clicks"] = (
            int(st.session_state.get("_pro_guest_clicks", 0)) + 1
        )
    elif kind == "read":
        if int(st.session_state.get("_pro_guest_reads", 0)) >= GUEST_OWN_READ_LIMIT:
            ack["error"] = "limit"
            count_usage("trial_limit")
        else:
            try:
                raw = base64.b64decode(str(event.get("b64") or ""), validate=False)
            except Exception:
                raw = b""
            if len(raw) > GUEST_UPLOAD_MAX_BYTES:
                ack["error"] = "画像が大きすぎます。もう一度撮るか、小さい画像を選んでください。"
            else:
                st.session_state.pop("_pro_guest_error", None)
                st.session_state.pop("_pro_guest_record", None)
                st.session_state.pop("_pro_guest_batch", None)
                started = time.monotonic()
                # 読み取りは従来の体験と同じ関数（回数を先に数える・保存しない）。
                _guest_read_own_receipt(
                    _GuestUpload(raw, str(event.get("name") or ""), str(event.get("type") or ""))
                )
                error = st.session_state.pop("_pro_guest_error", "")
                parts = st.session_state.pop("_pro_guest_record", None)
                image = st.session_state.pop("_pro_guest_image", None)
                batch = st.session_state.pop("_pro_guest_batch", None)
                found = st.session_state.pop("_pro_guest_found", None)
                count_usage(
                    "trial_read_ng" if not batch and (error or not parts) else "trial_read_ok",
                    time.monotonic() - started,
                )
                if batch:
                    photo = {"id": event_id, "found": found[0], "asked": found[1], "read": len(batch)}
                    for num, receipt in enumerate(batch, start=1):
                        for part in receipt["parts"]:
                            _guest_trial_add(
                                part, receipt["image"], "own", f"{event_id}-{num}", photo
                            )
                elif error or not parts:
                    ack["error"] = error or "読み取れませんでした。サンプルでお試しください。"
                else:
                    for part in parts:
                        _guest_trial_add(part, image, "own", event_id)
    elif kind == "edit":
        _guest_trial_edit(event.get("idx"), event.get("record"))
    elif kind in ("signup", "login"):
        st.session_state["_pro_entry_view"] = kind
    st.session_state["_pro_trial_ack"] = ack
    st.rerun()


def _guest_image_name(record: dict, num: int, ext: str) -> str:
    day = (record.get("日付") or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
    return f"{day}_{num:03d}.{ext}"


def _guest_trial_file(data: bytes, name: str, mime: str, encoding: str = "utf-8-sig") -> dict:
    """書き出し 1 つ分（保存用の中身と、画面の表で見せる行）。"""
    item = {"name": name, "mime": mime, "b64": base64.b64encode(data).decode("ascii")}
    if mime == "text/csv":
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            text = data.decode("cp932", errors="replace")
        item["text"] = text
        item["rows"] = [list(r) for r in csv.reader(io.StringIO(text.lstrip("\ufeff")))][:60]
    return item


def _guest_trial_exports(rows: list) -> dict:
    """本番の出力と同じ部品で、体験の書き出しを作る。

    明細CSV（build_detail_csv）・会計ソフト用CSV（build_journal_csv）。
    撮った写真があるときは、本番の ZIP と同じ中身（明細CSV＋勘定科目別集計CSV
    ＋receipts/ の画像）も作る。画面の「画像もZIPに同梱する」がオンならこちらを保存する。
    """
    if not rows:
        return {}
    stamp = _file_stamp()
    records = []
    images = []
    group_images = {}
    for num, row in enumerate(rows, start=1):
        record = dict(row["record"])
        image = row.get("image") or {}
        group = row.get("group")
        # PDF で選んだレシートは画像同梱の対象外（本番と同じ。2026-12-22 ONLEE）。
        if image.get("bytes") and image.get("ext") != "pdf":
            if group and group in group_images:
                record["画像ファイル名"] = group_images[group]
            else:
                image_name = _guest_image_name(record, num, image.get("ext") or "jpg")
                record["画像ファイル名"] = image_name
                images.append((image_name, image["bytes"]))
                if group:
                    group_images[group] = image_name
        records.append(record)
    detail_name = f"kakutei_meisai_taiken_{stamp}.csv"
    detail_bytes = build_detail_csv(records)
    exports = {"std": _guest_trial_file(detail_bytes, detail_name, "text/csv")}
    for key, (_label, suffix, _builder) in JOURNAL_CSV_FORMATS.items():
        if journal_block_reason(records, key):
            continue
        exports[key] = _guest_trial_file(
            build_journal_csv(records, key),
            f"shiwake_{suffix}_taiken_{stamp}.csv",
            "text/csv",
        )
    if images:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(detail_name, detail_bytes)
            zf.writestr(f"kakutei_shuukei_taiken_{stamp}.csv", build_summary_csv(records))
            for image_name, data in images:
                zf.writestr(f"receipts/{image_name}", data)
        exports["zip"] = _guest_trial_file(
            zbuf.getvalue(), f"kakutei_set_taiken_{stamp}.zip", "application/zip"
        )
    return exports


def _guest_trial_rows_for_screen(rows: list) -> list:
    out = []
    for row in rows:
        image = row.get("image") or {}
        src = ""
        if image.get("mime") in ("image/jpeg", "image/png") and image.get("bytes"):
            src = f"data:{image['mime']};base64," + base64.b64encode(image["bytes"]).decode("ascii")
        out.append(
            {
                "record": row["record"],
                "image": src,
                "source": row.get("source", ""),
                "group": row.get("group", ""),
                "photo": row.get("photo"),
            }
        )
    return out


def _render_pro_guest_demo() -> None:
    """登録なし体験：撮影 → 読み取り → 出力（CSV・ZIP）を一つの画面で試す。

    テスター指摘（2026-12-12）：体験してから登録したい。
    ONLEE 指摘（2026-12-17）：体験が説明だけで、実際に撮れない。
    ONLEE 指示（2026-12-18）：新しい体験画面に置き換え、撮影もサンプルも
    同じ画面の中で読み取りまで進める（別ページへ移らない）。
    → 画面は components/pro_trial。読み取りはこのアプリ（サーバー）で行い、
      サンプルは AI を使わず本番と同じ変換・CSV を通し、自分のレシートは
      本番と同じ AI で GUEST_OWN_READ_LIMIT 回まで読み取る（回数はこのセッションで数える）。
    どちらも記録・クラウド・月の件数には入れず、保存はされません。
    """
    count_usage_once("trial_open")
    component = _pro_trial_component()
    rows = _guest_trial_rows()
    if component is None:
        st.warning("体験の画面を開けませんでした。少し待ってから開き直してください。")
        if st.button("ログインへ戻る", key="pro_guest_to_login", width="stretch"):
            st.session_state["_pro_entry_view"] = "login"
            st.rerun()
        return
    event = component(
        rows=_guest_trial_rows_for_screen(rows),
        rev=int(st.session_state.get("_pro_trial_rev", 0)),
        reads=int(st.session_state.get("_pro_guest_reads", 0)),
        guide=int(st.session_state.get("_pro_trial_guide_open", 0)),
        limit=GUEST_OWN_READ_LIMIT,
        app=in_android_app(),
        free_limit=FREE_MONTHLY_LIMIT,
        categories=list(ACCOUNT_CATEGORIES),
        payments=list(GUEST_TRIAL_PAYMENTS),
        exports=_guest_trial_exports(rows),
        journal_block={
            key: journal_block_reason([row["record"] for row in rows], key)
            for key in JOURNAL_CSV_FORMATS
        },
        ack=st.session_state.get("_pro_trial_ack") or {},
        key="pro_trial",
        default=None,
    )
    _guest_trial_handle(event)


def render_free_entry() -> None:
    """無料入口。メール確認が完了してから「月30件」の無料枠を始める。

    はじめての人：ロゴ → 説明（3ステップ・料金）→「登録なしでまず体験する」
    →「FREE 月30件まで 新規会員登録」→ ログイン（2026-12-17 ONLEE 指示）。
    この端末で使ったことがある人：従来どおりログインを先に出す。
    写真ヒーローと詳しい注記は登録画面の中（2026-12-11 Kim 指示のまま）。
    """
    fix_auth_autocomplete()
    # 「?trial=1」で開いたら、最初の1回だけ登録なし体験を直接開く
    # （公開ページ docs/trial/reshitoru からの案内、2026-12-18）。
    # 1回だけにしているので、体験から「ログイン」を押せばログインへ進める。
    if st.query_params.get("trial") == "1" and not st.session_state.get("_pro_trial_link_done"):
        st.session_state["_pro_trial_link_done"] = True
        st.session_state["_pro_entry_view"] = "guest"
        _pro_trial_start_guide()
    # 入口は縦型メインロゴを大きく置く（スペース上きつければ横型へ）。
    # ロゴが読めない場合は文字タイトルをロゴの代わりに置く。
    _entry_logo = _pro_logo_html("vertical", "pro-logo-vertical", "")
    _entry_title = (
        ""
        if _entry_logo
        else f'<div class="pro-photo-brand">{PRO_BRAND_KICKER}</div>'
        '<div class="pro-photo-title">レシー撮る</div>'
    )
    # 登録なし体験は画面の上に自前のロゴ・ログインがあるので、大きいロゴは出さない。
    if st.session_state.get("_pro_entry_view") == "guest":
        pass
    elif _entry_logo:
        st.markdown(_entry_logo, unsafe_allow_html=True)
    else:
        st.markdown(
            f'<div class="pro-entry-brand">{PRO_BRAND_KICKER}</div>'
            '<div class="pro-entry-title">レシー撮る</div>',
            unsafe_allow_html=True,
        )

    if st.session_state.get("_pro_entry_view") != "guest":
        render_pro_beta_note()

    if pending_referral_code():
        st.info(
            APP_VIEW_INVITE_BANNER
            if in_android_app()
            else "友達からの招待で来ました。メール確認とログインのあと、最初のレシートを登録すると、"
            "お互いにStandard 1ヶ月無料になります（最大3ヶ月まで）。"
        )

    vnote = verified_note()
    if vnote:
        st.success(vnote)

    # 入口はログイン主役（2026-12-11 Kim 指示）。戻ってきた人がすぐ入れるよう
    # メールアドレス・パスワード・ログインボタン・「パスワードを忘れた方」を
    # 最初の画面に出し、新規会員登録は「FREE 月30件まで 新規会員登録」
    # ボタンから開く別画面にする（登録フォームと FREE / Standard 選択は
    # その画面の中で従来どおり）。
    saved_free_email = normalize_email(
        st.session_state.get("_pro_free_cookie_email")
        or st.session_state.get("pro_free_email")
        or ""
    )
    entry_view = st.session_state.get("_pro_entry_view", "login")
    if entry_view == "guest":
        _render_pro_guest_demo()
    elif entry_view == "signup":
        st.markdown(
            '<div class="pro-entry-heading">新規会員登録</div>',
            unsafe_allow_html=True,
        )
        signup_plan = render_signup_plan_choice("pro_signup_plan")
        with st.form("pro_free_form", border=False):
            free_mail = st.text_input(
                "メールアドレス", placeholder="example@gmail.com", key="pro_free_mail"
            )
            free_pw = st.text_input(
                "パスワード（8文字以上）",
                type="password",
                key="pro_free_pw",
            )
            free_pw2 = st.text_input(
                "パスワード（確認用）",
                type="password",
                key="pro_free_pw2",
            )
            free_terms_agreed = st.checkbox(
                TERMS_CONSENT_LABEL, value=False, key="pro_free_terms_agreed"
            )
            free_marketing_opt_in = st.checkbox(
                MARKETING_EMAIL_CONSENT_LABEL,
                value=False,
                key="pro_free_marketing_opt_in",
            )
            _signup_sending = time.time() - float(
                st.session_state.get("_pro_signup_submitting_at", 0) or 0
            ) < 60
            free_submitted = st.form_submit_button(
                "送信中…" if _signup_sending else "確認メールを送る",
                type="primary",
                width="stretch",
                disabled=_signup_sending,
            )
        if free_submitted:
            handle_free_signup(
                free_mail,
                free_pw,
                signup_plan,
                free_pw2,
                terms_agreed=free_terms_agreed,
                marketing_opt_in=free_marketing_opt_in,
            )

        st.caption(
            "利用規約・プライバシーポリシーは、下の「利用規約・プライバシー・解約条件を表示」"
            "から確認できます。ご案内メールは、チェックした方にのみお送りします"
            "（いつでも配信停止できます）。"
        )
        if st.button("ログインへ戻る", key="pro_entry_back_to_login", width="stretch"):
            st.session_state["_pro_entry_view"] = "login"
            st.rerun()
        # 説明（ヒーロー・3ステップ・プラン注記）は登録画面の中だけに出す。
        # フォームが埋もれないよう、フォームと戻る導線の下に置く。
        _render_pro_signup_intro(_entry_title)
        st.markdown(plan_foot_html(), unsafe_allow_html=True)
        if not in_android_app():
            _help_expander(
                "Standardについて",
                "新規登録時にStandardを選ぶと、メール確認とログインのあとに"
                "お申し込み前の最終確認へ進みます。FREEで登録した方も、"
                "アカウント・設定からいつでもお申し込みいただけます。"
                + ("「UN | 金持ちのキャッシュフロー」は別プランです。" if SHOW_UN_IN_RESHITORU else ""),
            )
        valid_codes = get_valid_passcodes()
        if valid_codes:
            with st.expander("招待パスコードをお持ちの方"):
                entered_code = st.text_input(
                    "招待パスコード", type="password", key="unlock_code_entry_input"
                )
                if st.button("パスコードを有効化", key="unlock_code_entry", width="stretch"):
                    if entered_code.strip() in valid_codes:
                        st.session_state["is_pro"] = True
                        st.session_state["pro_plan_label"] = "Standard有効中（パスコード認証）"
                        st.session_state["pro_membership_kind"] = MEMBERSHIP_PASSCODE
                        st.session_state["last_status"] = ("success", "Standardを有効化しました。")
                        st.rerun()
                    else:
                        st.error("パスコードが一致しません。")
    else:
        # はじめての人には説明と体験を先に、この端末で使ったことがある人には
        # ログインを先に出す（2026-12-17 ONLEE 指示。テスター指摘への対応）。
        returning = _pro_entry_is_returning(saved_free_email)

        def _newcomer_buttons(primary_guest: bool) -> None:
            if st.button(
                "登録なしでまず体験する",
                key="pro_entry_open_guest",
                type="primary" if primary_guest else "secondary",
                width="stretch",
            ):
                st.session_state.pop("pro_gate_login_form_reset_toggle", None)
                st.session_state["_pro_entry_view"] = "guest"
                _pro_trial_start_guide()
                st.session_state["_pro_guest_clicks"] = 0
                st.session_state.pop("_pro_guest_record", None)
                st.session_state.pop("_pro_guest_source", None)
                st.session_state.pop("_pro_guest_image", None)
                st.session_state.pop("_pro_trial_rows", None)
                st.session_state["_pro_trial_rev"] = (
                    int(st.session_state.get("_pro_trial_rev", 0)) + 1
                )
                st.rerun()
            if st.button(
                f"FREE 月{FREE_MONTHLY_LIMIT}件まで 新規会員登録",
                key="pro_entry_open_signup",
                width="stretch",
            ):
                st.session_state.pop("pro_gate_login_form_reset_toggle", None)
                st.session_state["_pro_entry_view"] = "signup"
                st.rerun()

        if returning:
            render_member_login_form("pro_gate_login_form", prefill_email=saved_free_email)
            st.markdown(
                '<div class="pro-entry-divider"><span>はじめての方</span></div>',
                unsafe_allow_html=True,
            )
            _newcomer_buttons(primary_guest=False)
        else:
            _render_pro_first_visit_intro()
            _newcomer_buttons(primary_guest=True)
            st.markdown(
                '<div class="pro-entry-divider"><span>登録済みの方</span></div>',
                unsafe_allow_html=True,
            )
            render_member_login_form("pro_gate_login_form", prefill_email=saved_free_email)

    # 最初の画面はここまで。規約だけはログイン前でも開けるよう最小限残す。
    st.caption(f"お問い合わせ：[{PRO_CONTACT_EMAIL}]({PRO_CONTACT_MAILTO})")
    render_legal_toggle("pro_legal_entry")


def init_session():
    defaults = {
        "is_pro": False, "pro_free_email": "",
        "_pro_free_cookie_email": "", "_pro_boot_restore_status": "",
        "pro_email": "",
        "pro_plan_label": "",
        "pro_membership_kind": "",
        "pro_billing_snapshot": None,
        "un_sync_email": "",
        "un_access_token": "",
        "un_refresh_token": "",
        "pro_email_confirmed": None,
        "_pro_email_confirmation_checked_token": "",
        "pro_pending_email_confirmation": "",
        "pro_pending_confirmation_notice": "",
        "pro_signup_plan_choice": "",
        "pro_signup_plan_email": "",
        "_pro_signup_plan_cookie": "",
        "pro_signup_standard_pending": False,
        "records": [],
        "saved_images": {},
        "keep_images": True,
        "processed_hashes": set(),
        "last_status": None,
        "zip_bytes": None,
        "zip_name": "",
        "excel_bytes": None,
        "excel_name": "",
        "detail_csv_bytes": None,
        "detail_csv_name": "",
        "export_dirty": False,
        "export_signature": "",
        "cam_key": 0,
        "up_key": 0,
        "pro_section": "input",
        "pro_menu_open": False,
        "ocr_status": None,
        "ocr_failed": [],
        "pro_multi": None,
        "pro_last_crop": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


init_session()
remember_utm()
count_usage_once("app_open")

# --- 再読み込み（ブラウザの更新）でもメンバーログインを続ける ---------------------
# UN と同じ仕組み: Cookie の refresh token からログインを戻す。
# Cookie が無い・使えない環境では何もせず、従来どおり画面下のログインから使える。
_restore_note = ""
if (
    not st.session_state.get("un_access_token")
    and not st.session_state.get("_un_restore_done")
):
    with st.spinner("ログイン状態を確認しています…"):
        # Cookie は 1 回だけ読み、ログインの復元と無料お試しの記憶の両方に使う
        capture_auth_fragment(SESSION_COOKIE)
        _cookie_snapshot = read_cookies()
        _restore_status, _restored = refresh_from_cookie(
            SESSION_COOKIE,
            lambda rt: un_auth_request("token?grant_type=refresh_token", {"refresh_token": rt}),
            cookies=_cookie_snapshot,
        )
        # 入口の「ログイン／新規登録」切り替えの既定を決める材料として残す
        # （Cookie があったのに戻れなかった人＝登録済みの人をログイン側に出すため）
        st.session_state["_pro_boot_restore_status"] = _restore_status
        if not st.session_state.get("pro_free_email"):
            _saved_free = normalize_email(read_text_cookie(_cookie_snapshot, FREE_COOKIE))
            if _saved_free:
                st.session_state["pro_free_email"] = _saved_free
                # 入口のログイン欄プリフィル・既定判定用に、Cookie 由来の値を別に残す
                st.session_state["_pro_free_cookie_email"] = _saved_free
        if not st.session_state.get("referral_code"):
            # 招待リンクから来たことを覚えている（確認メールのあとのログインでも使う）
            _saved_ref = read_text_cookie(_cookie_snapshot, REF_COOKIE)
            if is_valid_code(_saved_ref):
                st.session_state["referral_code"] = normalize_code(_saved_ref)
        if not st.session_state.get("_pro_signup_plan_cookie"):
            # 登録時に選んだプラン（確認メールのあとのログインでも使う）
            st.session_state["_pro_signup_plan_cookie"] = read_text_cookie(
                _cookie_snapshot, PLAN_COOKIE
            )
        if _restore_status == "ok":
            st.session_state["un_sync_email"] = _restored["email"]
            st.session_state["un_access_token"] = _restored["access_token"]
            st.session_state["un_refresh_token"] = _restored["refresh_token"]
            _confirmation_state = email_confirmation_state(_restored.get("user"))
            set_email_confirmation_state(
                _confirmation_state, _restored["access_token"]
            )
            if _confirmation_state is True:
                clear_pending_email_confirmation()
                apply_membership_state(_restored["email"])
            else:
                # 未確認／判定材料なしの復元セッションでは会員判定も進めない。
                st.session_state["is_pro"] = False
                st.session_state["pro_email"] = ""
                st.session_state["pro_plan_label"] = ""
                st.session_state["pro_membership_kind"] = ""
                remember_pending_email_confirmation(
                    _restored["email"],
                    "unconfirmed" if _confirmation_state is False else "unknown",
                )
    # ここまで来たら判定は確定（Cookie 待ちで st.rerun() になった場合は未確定のまま再試行）
    st.session_state["_un_restore_done"] = True
    if _restore_status == "ok":
        st.session_state["_pro_booting"] = True
        st.session_state.pop("_pro_login_note", None)
        forget_pending_deletes()
    elif _restore_status == "expired":
        # 描画がやり直されても消えないよう、案内は session_state に残す
        st.session_state["_pro_login_note"] = (
            "前回のログインの有効期限が切れました。画面下の「メンバーログイン」から、"
            "もう一度ログインしてください。"
        )
    elif _restore_status == "error":
        st.session_state["_pro_login_note"] = (
            "ログイン状態を確認できませんでした（通信エラー）。必要なら画面下からログインし直してください。"
        )
_restore_note = st.session_state.get("_pro_login_note", "")

# 「消す」予約があればここで実行し、ログイン中は Cookie を最新に保つ
render_pending_deletes()
# ログイン中は Cookie を最新の状態に保つ（再読み込みでログインが切れないように）
keep_session_cookie(
    SESSION_COOKIE,
    st.session_state.get("un_sync_email", ""),
    st.session_state.get("un_refresh_token", ""),
)

# 招待コードは確認メールをはさんでも消えないよう、ゲートより先に覚える。
remember_referral_code()

# 登録処理中に遅らせた Cookie 書き込みは、ゲート判定の前に実行する。
# ここで rerun が要求されても確認待ち状態は既に入っているので安全。
flush_deferred_cookie_writes()

# 確認リンクから戻ってきた（セッションなし）場合は、待ち画面を解いて
# ログイン入口へ進める。実際に使えるかどうかはログイン時の判定で決まる。
# ?verified=1 はアドレスバーに残り続けるため、解くのはセッションで
# 1 回だけにする（毎回解くと、その後の新規登録が確認待ち画面へ
# 移れず「送信中…」で固まる）。
if (
    verified_note()
    and not st.session_state.get("un_access_token")
    and not st.session_state.get("_pro_verified_pending_cleared")
):
    st.session_state["_pro_verified_pending_cleared"] = True
    clear_pending_email_confirmation()

# --- メール確認ゲート ---------------------------------------------------------
# セッションがあってもメール未確認（または確認状態を確かめられない）間は、
# 撮影・記録・友達紹介などのメインUIを一切出さない。メールアドレスを
# 覚えている（pro_free_email）だけでも使用権は渡さない。
if st.session_state.get("un_access_token"):
    _previous_confirmation_state = st.session_state.get("pro_email_confirmed")
    _confirmation_state = resolve_email_confirmation()
    if _confirmation_state is not True:
        remember_pending_email_confirmation(
            normalize_email(st.session_state.get("un_sync_email", "")),
            "unconfirmed" if _confirmation_state is False else "unknown",
        )
        render_email_confirmation_pending()
        st.stop()
    clear_pending_email_confirmation()
    if _previous_confirmation_state is not True and not st.session_state.get("is_pro"):
        apply_membership_state(
            normalize_email(st.session_state.get("un_sync_email", ""))
        )
        sync_existing_records_after_confirmation()
elif st.session_state.get("pro_pending_email_confirmation"):
    render_email_confirmation_pending()
    st.stop()

render_recovery_password_form(
    un_change_password,
    st.session_state.get("un_access_token", ""),
    "pro",
    auth_error_hint,
)
_recovery_note = pop_recovery_done_note("pro")
if _recovery_note:
    st.success(_recovery_note)

if st.session_state.pop("_pro_booting", False):
    with st.spinner("前回の明細を読み込んでいます…"):
        ensure_records_loaded()
else:
    ensure_records_loaded()

# --- 友達紹介（?ref= の招待コード／無料体験の残り） ------------------------------ #
# メール確認とログインが済んだ人だけ、招待の受付・確定へ進む。
refresh_referral_status()
maybe_claim_referral()
maybe_confirm_referral()
maybe_apply_pending_rewards()

# --- 登録時に Standard を選んだ人の案内 --------------------------------------
# メール確認とログインが済み、まだ Standard でない人だけを、決済の
# 最終確認（アカウント・設定）へ一度案内する。希望は登録したメール
# アドレスと一致するときだけ有効（別人の希望で決済へ進ませない）。
_signup_plan_email = normalize_email(st.session_state.get("un_sync_email", ""))
_signup_standard_pending = bool(
    _signup_plan_email
    and st.session_state.get("un_access_token")
    and not st.session_state.get("is_pro")
    and signup_plan_choice_for(_signup_plan_email) == "standard"
)
st.session_state["pro_signup_standard_pending"] = _signup_standard_pending
if _signup_standard_pending:
    if st.session_state.get("_pro_signup_plan_routed_for") != _signup_plan_email:
        st.session_state["_pro_signup_plan_routed_for"] = _signup_plan_email
        st.session_state["pro_section"] = "account"
elif (
    _signup_plan_email
    and st.session_state.get("is_pro")
    and signup_plan_choice_for(_signup_plan_email) == "standard"
):
    # すでに Standard（課金・特別枠・紹介特典など）なら希望は果たされた
    clear_signup_plan_choice(_signup_plan_email)

# --- 無料入口 ------------------------------------------------------------------
# 未ログインの人は、まずログイン／新規登録の入口へ。パスコード枠だけは
# メールアカウントとは別の認証なので、そのまま進める。
if not st.session_state.get("un_access_token") and not st.session_state.get("is_pro"):
    render_free_entry()
    st.stop()

if verified_note() and not st.session_state.get("un_access_token"):
    st.success(verified_note())


def build_excel_bytes(records: list) -> bytes:
    # 明細CSV（build_detail_csv）と列をそろえるため共通定義を使う。
    cols = DETAIL_CSV_COLUMNS
    df = pd.DataFrame(records)
    for col in cols:
        if col not in df.columns:
            df[col] = ""
    df = df[cols]

    if not df.empty:
        df["税込金額"] = pd.to_numeric(df["税込金額"], errors="coerce").fillna(0).astype(int)

    summary = (
        df.groupby("勘定科目", as_index=False)["税込金額"]
        .sum()
        .sort_values(by="税込金額", ascending=False)
        if not df.empty
        else pd.DataFrame(columns=["勘定科目", "税込金額"])
    )

    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="経費明細一覧")
        summary.to_excel(writer, index=False, sheet_name="勘定科目別集計")
    return out.getvalue()


def _is_pdf_name(name: str) -> bool:
    """PDF のファイル名か（PDF は画像同梱の対象外）。"""
    return str(name or "").lower().endswith(".pdf")


def build_journal_export(
    records: list, format_key: str, keep_images: bool, saved_images: dict, stamp: str
) -> dict:
    """会計ソフト用CSVの保存ファイルを作る（2026-12-22 ONLEE）。

    画像同梱がオンで、明細に紐づく画像があるときは、CSV と receipts/ の
    レシート画像を1つの ZIP にまとめる（明細の ZIP と同じ考え方）。
    画像は今の明細の「画像ファイル名」にある分だけ入れる（削除した行の画像は入れない）。
    それ以外は、これまでどおり CSV 1つ。
    返り値：bytes / name / mime / label / is_zip
    """
    _label, suffix, _builder = JOURNAL_CSV_FORMATS.get(
        format_key, JOURNAL_CSV_FORMATS["freee"]
    )
    csv_bytes = build_journal_csv(records or [], format_key)
    csv_name = f"shiwake_{suffix}_{stamp}.csv"
    wanted = [
        str(rec.get("画像ファイル名") or "")
        for rec in records or []
        if isinstance(rec, dict)
    ]
    images = [
        (name, saved_images[name])
        for name in dict.fromkeys(n for n in wanted if n)
        if name in (saved_images or {}) and not _is_pdf_name(name)
    ]
    if keep_images and images:
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr(csv_name, csv_bytes)
            for name, data in images:
                zf.writestr(f"receipts/{name}", data)
        return {
            "bytes": zbuf.getvalue(),
            "name": f"shiwake_{suffix}_{stamp}.zip",
            "mime": "application/zip",
            "label": "会計ソフト用CSV（ZIP）を共有・保存",
            "is_zip": True,
        }
    return {
        "bytes": csv_bytes,
        "name": csv_name,
        "mime": "text/csv",
        "label": "会計ソフト用CSVを共有・保存",
        "is_zip": False,
    }


def rebuild_export_files():
    records = st.session_state["records"]
    signature = records_signature(records)
    if not records:
        st.session_state["excel_bytes"] = None
        st.session_state["excel_name"] = ""
        st.session_state["detail_csv_bytes"] = None
        st.session_state["detail_csv_name"] = ""
        st.session_state["zip_bytes"] = None
        st.session_state["zip_name"] = ""
        st.session_state["export_dirty"] = False
        st.session_state["export_signature"] = signature
        return

    stamp = _file_stamp()
    # 書き出しは CSV に統一したため、Excel はもう作らない
    # （build_excel_bytes は互換のため関数だけ残す）。
    st.session_state["excel_bytes"] = None
    st.session_state["excel_name"] = ""
    st.session_state["detail_csv_bytes"] = build_detail_csv(records)
    st.session_state["detail_csv_name"] = f"kakutei_meisai_{stamp}.csv"

    if st.session_state["keep_images"] and any(
        not _is_pdf_name(name) for name in st.session_state["saved_images"]
    ):
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_STORED) as zf:
            # ZIP の中も CSV に統一（明細＋勘定科目別集計＋画像）。
            zf.writestr(
                st.session_state["detail_csv_name"],
                st.session_state["detail_csv_bytes"],
            )
            zf.writestr(
                f"kakutei_shuukei_{stamp}.csv", build_summary_csv(records)
            )
            for fname, img_bytes in st.session_state["saved_images"].items():
                if _is_pdf_name(fname):
                    continue
                zf.writestr(f"receipts/{fname}", img_bytes)
        st.session_state["zip_bytes"] = zbuf.getvalue()
        st.session_state["zip_name"] = f"kakutei_set_{stamp}.zip"
    else:
        st.session_state["zip_bytes"] = None
        st.session_state["zip_name"] = ""

    st.session_state["export_dirty"] = False
    st.session_state["export_signature"] = signature


def _commit_record_edits(previous: list, new_records: list) -> dict:
    """直した明細を画面に入れ、クラウド（un_transactions）へ差分を反映する。"""
    fill_tax_for_confirmed_rates(previous, new_records)
    try:
        sync_result = sync_edited_records(previous, new_records)
    except Exception as exc:
        sync_result = {
            "updated": 0,
            "added": 0,
            "deleted": 0,
            "failed": [str(exc)],
            "skipped": False,
            "hash_updates": {},
        }
    for old_hash, new_hash in (sync_result.get("hash_updates") or {}).items():
        for rec in new_records:
            if clean_text(rec.get("_row_hash")) == old_hash:
                rec["_row_hash"] = new_hash
                break

    st.session_state["records"] = new_records
    st.session_state["export_dirty"] = True
    rebuild_export_files()
    return sync_result


def _show_sync_result(sync_result: dict) -> None:
    if sync_result.get("skipped"):
        st.warning(
            "表の変更はこの画面には反映しましたが、UN未ログインのためクラウドには保存していません。"
            "ログインすると次回から同期されます。"
        )
        return
    parts = []
    if sync_result.get("updated"):
        parts.append(f"{sync_result['updated']} 件を更新")
    if sync_result.get("added"):
        parts.append(f"{sync_result['added']} 件を追加")
    if parts:
        st.success("UN（クラウド）へ" + "・".join(parts) + "しました。")
    if sync_result.get("deleted"):
        st.success(f"{sync_result['deleted']} 行を削除し、クラウドにも反映しました。")
    for message in sync_result.get("failed") or []:
        st.warning(f"クラウドに反映できませんでした: {message}")


# 表の選択欄は、押すと検索の入力欄が開き、スマホではキーボードと Safari の
# アドレスバーが選択肢に重なる。勘定科目・支払方法・税率は、行の鉛筆を押すと
# 表の下に出るボタンで選び、「完了」で閉じる（2026-12-28 ONLEE
# 「연필표시를 누르면 편집상자가 뜨고 완료를 누르면 사라짐」）。
EDIT_COLUMN = "編集"
EDIT_ICON = ":material/edit:"
# 勘定科目は「最近使った」を先に出し、残りは説明つきの組にたたむ
# （2026-12-28 ONLEE「과목을 그렇게 바꿔 줘」）。
RECENT_CATEGORY_LIMIT = 4
CATEGORY_GROUPS = (
    ("買う・直す", "文具・本・修理・仕入", ("消耗品費", "新聞図書費", "修繕費", "仕入高")),
    ("移動・送料", "電車・車・宅配", ("旅費交通費", "車両費", "荷造運賃")),
    ("会議・宣伝", "会食・社員・広告", ("会議費", "接待交際費", "福利厚生費", "広告宣伝費")),
    ("家賃・光熱・通信", "電気・ネット", ("地代家賃", "水道光熱費", "通信費")),
    ("手数料・税・他", "振込・印紙・保険",
     ("支払手数料", "租税公課", "保険料", "外注工賃", "雑費")),
)
ROW_PICKS = (
    ("支払方法", "支払方法", GUEST_TRIAL_PAYMENTS, "pick_payment"),
    ("税率(%)", "税率", TAX_RATE_LABELS, "pick_tax"),
)


def recent_categories(records: list, limit: int = RECENT_CATEGORY_LIMIT) -> list:
    """本人の明細から、登録が新しい順に使った勘定科目を返す（重複なし）。"""
    newest_first = sorted(
        enumerate(records),
        key=lambda item: (
            str(item[1].get("_created_at") or item[1].get("日付") or ""),
            item[0],
        ),
        reverse=True,
    )
    found = []
    for _, record in newest_first:
        category = clean_text(record.get("勘定科目"))
        if category in ACCOUNT_CATEGORIES and category not in found:
            found.append(category)
            if len(found) == limit:
                break
    return found


def _category_pills(label: str, options: tuple, key: str, index: int, current: str,
                    **kwargs) -> None:
    st.session_state[key] = current if current in options else None
    st.pills(
        label,
        options,
        key=key,
        on_change=_apply_row_pick,
        args=(index, "勘定科目", key),
        **kwargs,
    )


def _render_category_pick(records: list, index: int) -> None:
    current = clean_text(records[index].get("勘定科目"))
    st.markdown(f"勘定科目：**{current if current in ACCOUNT_CATEGORIES else '未選択'}**")
    recent = tuple(recent_categories(records))
    if recent:
        _category_pills("最近使った", recent, "pick_recent", index, current)
    with st.container(gap="xxsmall"):
        for number, (title, note, options) in enumerate(CATEGORY_GROUPS):
            # key に行番号を入れて、別の行を開いたときは閉じた状態にする。
            with st.expander(
                f"**{title}**　:gray[{note}]", key=f"pick_fold_{index}_{number}"
            ):
                _category_pills(
                    title, options, f"pick_group_{number}", index, current,
                    label_visibility="collapsed",
                )


def _open_row_picker() -> None:
    """表の鉛筆が押された行の選択欄を開く。"""
    click = st.session_state.get("pro_edit_click")
    if click:
        st.session_state["pick_row"] = int(click["row"])
        st.session_state["pick_open"] = True


def _close_row_picker() -> None:
    st.session_state["pick_open"] = False


def _apply_row_pick(index: int, column: str, key: str) -> None:
    """ボタンで選んだ値を1行に入れる。"""
    choice = st.session_state.get(key)
    previous = st.session_state.get("records") or []
    # 選んでいるボタンをもう一度押す（解除）では、値を消さない。
    if choice is None or not 0 <= index < len(previous):
        return
    new_records = [dict(rec) for rec in previous]
    new_records[index][column] = (
        coerce_tax_rate(choice) if column == "税率(%)" else choice
    )
    st.session_state["_pick_result"] = _commit_record_edits(previous, new_records)
    # 表に残った編集内容で、ボタンの値が上書きされないようにする。
    st.session_state.pop("detail_editor", None)


def render_row_picker() -> None:
    """鉛筆で選んだ行の、勘定科目・支払方法・税率をボタンで選ぶ欄。"""
    records = st.session_state.get("records") or []
    index = int(st.session_state.get("pick_row", 0))
    if not st.session_state.get("pick_open") or not 0 <= index < len(records):
        st.session_state.pop("_pick_result", None)
        return
    record = records[index]
    with st.container(key="pro_row_picker", border=True):
        st.markdown(f"**{index + 1}行目の勘定科目・支払方法・税率**")
        summary = " ・ ".join(
            text
            for text in (
                clean_text(record.get("日付")),
                clean_text(record.get("取引先・店名")) or "（取引先なし）",
                f"¥{parse_yen(record.get('税込金額')):,}",
            )
            if text
        )
        st.markdown(
            f'<div class="pro-pick-row">{html.escape(summary)}</div>',
            unsafe_allow_html=True,
        )
        _render_category_pick(records, index)
        for column, label, options, key in ROW_PICKS:
            value = (
                tax_rate_label(record.get(column))
                if column == "税率(%)"
                else clean_text(record.get(column))
            )
            st.session_state[key] = value if value in options else None
            st.pills(
                label,
                options,
                key=key,
                on_change=_apply_row_pick,
                args=(index, column, key),
            )
        result = st.session_state.pop("_pick_result", None)
        if result:
            _show_sync_result(result)
        st.button(
            "完了",
            key="pick_done",
            type="primary",
            width="stretch",
            on_click=_close_row_picker,
        )


def render_keep_images_toggle():
    """画像同梱の設定。登録（撮影）タブの撮影UIの上に置く。

    画像は撮影した時点でしか保持できないため、設定は撮影前に見える場所に置く。
    出力タブでは render_keep_images_status() で状態表示だけを行う。
    """
    keep_val = st.toggle(
        "画像もZIPに同梱する（撮影前にオン）",
        value=st.session_state["keep_images"],
        key="pro_keep_images",
        help="撮影・選択した画像を、明細と会計ソフト用CSVのそれぞれの ZIP にまとめて保存します。画像は撮影した時点で保持されるため、必要なときは撮影前にオンにしてください。画像はこの画面にだけ保持されます。PDFで選んだレシートはZIPに入りません。",
    )
    st.caption("PDFで選んだレシートは画像同梱の対象外です（明細とCSVには入ります）。")
    if keep_val != st.session_state["keep_images"]:
        st.session_state["keep_images"] = keep_val
        if not keep_val:
            st.session_state["saved_images"] = {}
        st.session_state["export_dirty"] = True


def render_keep_images_status():
    """出力タブ用：画像同梱の現在状態だけを表示する（設定は登録タブで行う）。"""
    if st.session_state["keep_images"]:
        st.caption("画像同梱：オン（設定はホームの「3 出力」）")
        missing = sum(
            1
            for rec in st.session_state["records"]
            if not is_split_followup((rec or {}).get("摘要・品目"))
            and (rec or {}).get("画像ファイル名") not in st.session_state["saved_images"]
        )
        if missing and in_android_app():
            st.warning(
                f"{missing} 件は画像がないため、ZIPに画像が入りません。画像はこの画面にだけ"
                "保持され、再読み込みすると消えます。同じレシートを撮り直すと付け直せます。"
            )
    else:
        st.caption("画像同梱：オフ（設定はホームの「3 出力」）")
        if st.session_state["records"]:
            _help_expander(
                "画像同梱について",
                "今回の画像は保存されていません。"
                "次回はホームの「3 出力」で「画像もZIPに同梱する」をオンにしてから撮影してください。",
            )


def _store_hints_from_records() -> dict:
    """この画面に溜まっている明細から「過去の分類」ヒントを作る（科目の学習）。"""
    return build_store_category_hints(st.session_state.get("records") or [])


def analyze_receipt(data_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """レシートを読み取る（抽出ルールは UN の一体型タブと共通 = un_receipt）。"""
    started = time.monotonic()
    try:
        parsed = analyze_receipt_bytes(
            get_secret("GEMINI_API_KEY"),
            data_bytes,
            mime_type=mime_type,
            model=PRIMARY_MODEL,
            store_hints=_store_hints_from_records(),
        )
    except Exception:
        count_usage("member_read_ng", time.monotonic() - started)
        raise
    count_usage("member_read_ok", time.monotonic() - started)
    return parsed


def _prepare_upload(uploaded_file):
    """アップロード済みファイルの解析前処理（種別判定・最適化・ハッシュ）。

    空ファイル・登録済みのときは last_status を置いて None を返す。
    登録（records への追加）はしないので、複数枚ぶんを先に揃えてから
    解析（A: 並列）と登録・同期（B: 一括）に渡せる。
    """
    raw_bytes = uploaded_file.getvalue()
    if not raw_bytes:
        st.session_state["last_status"] = ("error", f"{uploaded_file.name}: 空のファイルです。")
        return None

    digest = hashlib.sha256(raw_bytes).hexdigest()
    if digest in st.session_state["processed_hashes"]:
        st.session_state["last_status"] = ("warning", f"「{uploaded_file.name}」は登録済みです。")
        return None

    fname_lower = (uploaded_file.name or "").lower()
    ftype_lower = (uploaded_file.type or "").lower()

    if ftype_lower == "application/pdf" or fname_lower.endswith(".pdf"):
        payload_bytes = raw_bytes
        mime_type = "application/pdf"
        ext = "pdf"
    elif fname_lower.endswith(".heic") or "heic" in ftype_lower:
        payload_bytes = optimize_image(raw_bytes)
        mime_type = "image/jpeg" if payload_bytes != raw_bytes else "image/heic"
        ext = "jpg" if mime_type == "image/jpeg" else "heic"
    else:
        payload_bytes = optimize_image(raw_bytes)
        mime_type = "image/jpeg"
        ext = "jpg"

    return {
        "name": uploaded_file.name,
        "raw_bytes": raw_bytes,
        "digest": digest,
        "payload_bytes": payload_bytes,
        "mime_type": mime_type,
        "ext": ext,
    }


def _register_prepared(prep: dict, parsed: dict) -> list:
    """解析結果を画面レコードとして登録する（UN 同期は呼び出し側でまとめる）。

    税率が混ざるレシートは税率ごとの行にする。件数は1枚で1件のまま。
    戻り値は登録した行（二重登録で登録しなければ空リスト）。
    """
    item = normalize_receipt(parsed)

    seq = len(st.session_state["records"]) + 1
    # PDF で選んだレシートは画像同梱の対象外（ZIP には入れない。2026-12-22 ONLEE）。
    bundle_image = bool(st.session_state["keep_images"]) and prep["ext"] != "pdf"
    img_filename = (
        f"{item['date'].replace('-', '')}_{seq:03d}.{prep['ext']}"
        if bundle_image
        else ""
    )

    rows = [
        receipt_to_record(part, image_filename=img_filename)
        for part in split_receipt(parsed)
    ]
    whole = receipt_to_record(parsed)
    # 同じ日付・店名・金額が既にある場合は二重登録とみなして登録しない
    # （再撮影・再取込で同じ明細が2件になるのを防ぐ。2026-12-14 再検収）。
    # 本当に同額を同日に2回買った場合は、出力の表で手入力で追加できる。
    def _key(rec):
        return (
            normalize_date(rec.get("日付"), default=""),
            clean_text(rec.get("取引先・店名")).lower(),
            parse_yen(rec.get("税込金額")),
        )

    existing = {_key(rec) for rec in st.session_state["records"] if isinstance(rec, dict)}
    # 合計が同じ明細（分ける前の形）か、分けた行がすべてあれば二重登録。
    st.session_state["_pro_reattached"] = False
    if _key(whole) in existing or all(_key(row) in existing for row in rows):
        st.session_state["processed_hashes"].add(prep["digest"])
        # 画像はこの画面にだけ持つので、再読み込みすると明細は残り画像は消える。
        # 同じレシートを撮り直したら、画像を付け直して ZIP に戻す
        # （2026-12-31 ONLEE「ダウンロードしても写真がなく CSV だけ」）。
        matched = {_key(whole)} | {_key(row) for row in rows}
        lost = [
            rec
            for rec in st.session_state["records"]
            if isinstance(rec, dict)
            and _key(rec) in matched
            and rec.get("画像ファイル名") not in st.session_state["saved_images"]
        ]
        if bundle_image and lost and in_android_app():
            for rec in lost:
                rec["画像ファイル名"] = img_filename
            st.session_state["saved_images"][img_filename] = prep["payload_bytes"]
            st.session_state["export_dirty"] = True
            st.session_state["_pro_reattached"] = True
            st.session_state["last_status"] = (
                "success", "登録済みの明細に画像を付け直しました（件数は増えません）。"
            )
            return []
        st.session_state["last_status"] = (
            "warning",
            f"同じ明細（{whole['日付']} / {whole['取引先・店名']} / ¥{parse_yen(whole['税込金額']):,}）"
            "がすでにあるため、二重登録を避けて登録しませんでした。",
        )
        return []
    # 登録した日時（UTC）。月の無料枠を「いつ登録したか」で数えるために持つ。
    created_at = datetime.now(timezone.utc).isoformat()
    for row in rows:
        row["_row_hash"] = next_record_hash(
            st.session_state["records"], row["日付"], row["取引先・店名"], row["税込金額"]
        )
        row["_created_at"] = created_at
        st.session_state["records"].append(row)

    st.session_state["processed_hashes"].add(prep["digest"])
    if bundle_image:
        st.session_state["saved_images"][img_filename] = prep["payload_bytes"]

    st.session_state["export_dirty"] = True
    # 月の無料枠（日本時間の今月）に1件数える
    remember_monthly_use(1)
    # 友達紹介の確定条件は「最初のレシート登録」。受付済みならここで確定する
    maybe_confirm_referral()
    return rows


def _sync_rows_to_un(rows: list) -> str:
    """UN クラウドへの自動保存をまとめて 1 回で行い、ステータス用の注記を返す（B）。"""
    un_note = ""
    if rows and st.session_state.get("un_sync_email") and st.session_state.get("un_access_token"):
        try:
            synced = sync_records_to_un(rows)
            if synced > 0:
                un_note = " ／ クラウドへ自動保存しました（UNアプリにも反映されます）"
        except Exception as sync_exc:
            un_note = f"（UN同期スキップ: {sync_exc}）"
    return un_note


def _analyze_uploads_parallel(preps: list) -> list:
    """準備済みファイルの解析だけを並列化し、進み具合を画面に出す（A + D）。

    戻り値は analyze_receipts_parallel と同じ形（入力順・成否つき）。
    登録は呼び出し側がメインスレッドで順次行う。
    """
    items = [
        {"data_bytes": prep["payload_bytes"], "mime_type": prep["mime_type"]}
        for prep in preps
    ]
    bar = st.progress(0.0, text="読み取り中 0/" + str(len(items)) + " 件")
    status = st.empty()
    lines: list[str] = []

    def _on_progress(done_count, total, index, result):
        bar.progress(done_count / total, text=f"読み取り中 {done_count}/{total} 件")
        name = preps[index]["name"]
        if result.get("ok"):
            record = receipt_to_record(result["parsed"])
            review_mark = "（科目は要確認）" if record.get("要確認") else ""
            lines.append(
                f"✓ {name}：{record.get('取引先・店名') or '（店名なし）'} "
                f"¥{parse_yen(record.get('税込金額')):,}{review_mark}"
            )
        else:
            lines.append(f"✗ {name}：読み取りに失敗しました")
        status.markdown("\n\n".join(lines))

    results = analyze_receipts_parallel(
        get_secret("GEMINI_API_KEY"),
        items,
        model=PRIMARY_MODEL,
        on_progress=_on_progress,
        store_hints=_store_hints_from_records(),
    )
    ok = sum(1 for r in results if r and r.get("ok"))
    count_usage("member_batch_ok", times=ok)
    count_usage("member_batch_ng", times=len(results) - ok)
    bar.empty()
    status.empty()
    return results


def _remember_ocr_failure(prep: dict, busy: bool) -> None:
    """読み取りに失敗したファイルを、状態ゾーンで再試行できるよう保持する。

    保持するのは prep（最適化済みバイト列）そのもの。再試行は解析から
    やり直す。同じファイルが重なって溜まらないよう digest で寄せる。
    """
    failed = st.session_state.setdefault("ocr_failed", [])
    for entry in failed:
        if entry["prep"]["digest"] == prep["digest"]:
            entry["busy"] = busy
            return
    failed.append({"prep": prep, "busy": busy})


def _forget_ocr_failure(digest: str) -> None:
    """登録できたファイルは再試行リストから外す。"""
    failed = st.session_state.get("ocr_failed") or []
    st.session_state["ocr_failed"] = [
        entry for entry in failed if entry["prep"]["digest"] != digest
    ]


def _settle_ocr_batch(preps, results) -> None:
    """解析済みバッチを登録し、状態ゾーン（ocr_status / ocr_failed）を更新する。

    成功分は登録＋UN 同期（まとめて 1 回）。失敗分は ocr_failed に保持し、
    状態ゾーンから再試行できるようにする。混雑エラーも赤いボックスには
    せず、状態ゾーンの「混み合っています」状態として出す（render_status_zone）。
    """
    rows_to_sync = []
    successes = []  # レシート1枚ごとの行のリスト
    for prep, result in zip(preps, results):
        if not result.get("ok"):
            _remember_ocr_failure(prep, ocr_error_is_busy(result.get("error")))
            continue
        try:
            rows = _register_prepared(prep, result["parsed"])
        except Exception:
            _remember_ocr_failure(prep, busy=False)
            continue
        _forget_ocr_failure(prep["digest"])
        if not rows:
            continue  # 二重登録として登録しなかった分
        rows_to_sync.extend(rows)
        successes.append(rows)
    un_note = _sync_rows_to_un(rows_to_sync)
    status = {"ok": len(successes), "detail": ""}
    if len(successes) == 1 and len(preps) == 1:
        status["detail"] = _registered_detail(successes[0], un_note)
    elif successes:
        total_amount = sum(parse_yen(r["税込金額"]) for r in rows_to_sync)
        detail = f"合計 ¥{total_amount:,}{un_note}"
        split_count = sum(1 for rows in successes if len(rows) > 1)
        if split_count:
            detail += f" ／ うち {split_count} 件は税率ごとに行を分けました"
        review_count = sum(1 for rows in successes if any(r.get("要確認") for r in rows))
        if review_count:
            detail += f" ／ うち {review_count} 件は科目が要確認です（出力で直せます）"
        rate_count = sum(1 for rows in successes if any(_tax_rate_note(r) for r in rows))
        if rate_count:
            detail += f" ／ うち {rate_count} 件は税率が要確認です（出力で直せます）"
        status["detail"] = detail
    st.session_state["ocr_status"] = status


def _registered_detail(rows: list, un_note: str) -> str:
    """レシート1枚を登録したときのお知らせ。"""
    first = rows[0]
    review_note = (
        "（科目は要確認：出力で直せます）" if any(r.get("要確認") for r in rows) else ""
    )
    review_note += _tax_rate_note(first)
    total = sum(parse_yen(r["税込金額"]) for r in rows)
    note = split_note(rows)
    category = "" if note else f" / {first['勘定科目']}"
    detail = f"{first['日付']} / {first['取引先・店名']}{category} / ¥{total:,}{review_note}{un_note}"
    return f"{detail} ／ {note}" if note else detail


def _retry_ocr_failed() -> None:
    """状態ゾーンに残した失敗分を、無料枠の範囲でもう一度読み取る。"""
    entries = st.session_state.get("ocr_failed") or []
    if not entries:
        return
    targets = []
    reserved = monthly_used()
    limit = current_monthly_limit()
    for entry in entries:
        if is_monthly_limit_reached(reserved, limit):
            break
        reserved += 1  # 試す分だけ今月の枠を数える（逐次版の判定に合わせる）
        targets.append(entry["prep"])
    if not targets:
        st.session_state["last_status"] = (
            "warning",
            monthly_limit_message(),
        )
        return
    results = _analyze_uploads_parallel(targets)
    _settle_ocr_batch(targets, results)
    st.rerun()



# ==========================================
# 撮った写真からレシートを切り出す（1枚／まとめ撮り）
# ==========================================
def _crop_prep(name: str, crop: bytes, digest: str = "") -> dict:
    """切り出したレシート画像を、読み取り・保存に回す形にする。"""
    return {
        "name": name,
        "raw_bytes": crop,
        "digest": digest or hashlib.sha256(crop).hexdigest(),
        "payload_bytes": crop,
        "mime_type": "image/jpeg",
        "ext": "jpg",
    }


def _scan_upload(uploaded_file):
    """まだ登録していない写真なら、レシートの位置を調べる。無ければ None。"""
    name = (uploaded_file.name or "").lower()
    if name.endswith((".pdf", ".png")):
        return None
    raw = uploaded_file.getvalue()
    if hashlib.sha256(raw).hexdigest() in st.session_state["processed_hashes"]:
        return None
    with st.spinner("レシートの位置を確認中…"):
        # AI の枠探しは、まず Android アプリの画面だけで使う（2026-12-31 ONLEE
        # 「開発中のアプリに反映して見せて」。ウェブの動きは変えない）。
        return scan_photo(raw, locate=_locate_receipts if in_android_app() else None)


def _cropped_prep(uploaded_file, scan):
    """余白を落とした1枚の prep。見つからなければ写真そのまま。"""
    if scan is None or scan.count != 1:
        return _prepare_upload(uploaded_file)
    digest = hashlib.sha256(uploaded_file.getvalue()).hexdigest()
    st.session_state["pro_last_crop"] = scan.crops[0]
    return _crop_prep(uploaded_file.name, scan.crops[0], digest)


def _single_photo_prep(uploaded_file):
    """撮った（または1枚だけ選んだ）写真の準備。

    レシートが2枚以上写っていれば、読み取る前に枠と件数を見せる
    （pro_multi に置いて None を返す）。
    """
    st.session_state["pro_multi"] = None
    st.session_state["pro_last_crop"] = None
    scan = _scan_upload(uploaded_file)
    if scan is None or scan.count == 1:
        return _cropped_prep(uploaded_file, scan)
    whole = _prepare_upload(uploaded_file)
    if whole is not None:
        st.session_state["pro_multi"] = {
            "crops": scan.crops,
            "preview": scan.preview,
            "whole": whole,
        }
    return None


def render_multi_receipts() -> None:
    """まとめ撮りの確認：見つけた枠を見せて、押したら1枚ずつ読み取る。

    読み取りは1枚につき今月の1件なので、押すまでは数えない。
    """
    pending = st.session_state.get("pro_multi")
    if not pending:
        return
    crops = pending["crops"]
    todo = [
        (number, crop)
        for number, crop in enumerate(crops, start=1)
        if hashlib.sha256(crop).hexdigest() not in st.session_state["processed_hashes"]
    ]
    remaining = max(current_monthly_limit() - monthly_used(), 0)
    count = min(len(todo), remaining)
    with st.container(key="pro_multi_zone"):
        st.markdown(f"**レシートを {len(crops)} 枚見つけました**")
        st.image(pending["preview"], width="stretch")
        st.caption(
            f"枠1つが1件です（今月の残り {remaining:,} 件）。枠のないレシートがあるときは、"
            "濃い色の上に少し離して並べて撮り直してください。"
        )
        if not todo:
            st.caption("この写真のレシートは、すべて登録済みです。")
        elif remaining < len(todo):
            st.warning(
                f"今月の残りは {remaining} 件のため、番号の小さい順に {remaining} 枚だけ読み取ります。"
            )
        if st.button(
            f"{count} 枚を読み取る",
            key="pro_multi_read",
            type="primary",
            width="stretch",
            disabled=count == 0,
        ):
            preps = [_crop_prep(f"レシート{number}", crop) for number, crop in todo[:count]]
            st.session_state["pro_multi"] = None
            results = _analyze_uploads_parallel(preps)
            _settle_ocr_batch(preps, results)
            st.rerun()
        if st.button("写真全体を1枚のレシートとして読み取る", key="pro_multi_whole", width="stretch"):
            st.session_state["pro_multi"] = None
            try:
                _register_one_prep(pending["whole"])
            except Exception as exc:
                _remember_ocr_failure(pending["whole"], ocr_error_is_busy(exc))
                st.session_state["ocr_status"] = {"ok": 0, "detail": ""}
            st.rerun()
        if st.button("取り消す（撮り直す）", key="pro_multi_cancel", width="stretch"):
            st.session_state["pro_multi"] = None
            st.rerun()


def render_status_zone() -> None:
    """撮影ブロックと「出力」ボタンの間にある状態ゾーン（カード）。

    今月の登録件数・残りと、読み取りの処理状態を1枚のカードに集約する
    （以前は件数だけ撮影ブロックの上にキャプションで出していた）。
    読み取りの完了件数と失敗分もここに出す。混雑（503 等）も
    エラーボックスにはせず、このゾーンの状態として出す。失敗した
    ファイルは保持してあり、ここのボタンから再試行できる。
    """
    status = st.session_state.get("ocr_status") or {}
    failed = st.session_state.get("ocr_failed") or []
    # 税率で分けた行は1枚のレシートとして数える。
    total = sum(
        1
        for rec in st.session_state["records"]
        if not is_split_followup((rec or {}).get("摘要・品目"))
    )
    used = monthly_used()
    # 段階ラベルは全段階ともブロックの外（上）にそろえる
    st.markdown(_step_label(2, "読み取り"), unsafe_allow_html=True)
    with st.container(key="pro_status_zone"):
        limit = current_monthly_limit()
        remaining = max(limit - used, 0)
        # プラン名は上のバッジ（◆ Standard / ◆ FREE）で出すため、
        # 状態カードでは繰り返さない。
        # 項目ごとに1行ずつ縦に並べる（左ラベル・右値）
        rows = [("今月の使用量", f"{used} / {limit:,} 件（残り {remaining:,} 件）")]
        if total != used:
            rows.append(("累計登録", f"{total} 件"))
        rows_html = "".join(
            '<div class="pro-status-row">'
            f'<span class="pro-status-label">{html.escape(label)}</span>'
            f'<span class="pro-status-value">{html.escape(value)}</span>'
            "</div>"
            for label, value in rows
        )
        st.markdown(
            f'<div class="pro-status-rows">{rows_html}</div>',
            unsafe_allow_html=True,
        )
        # 今月の使用量を細いバーで見せる（FREE n/300・Standard n/1,000 とも）。
        # 上限に近づいたら色を変えて、残りが少ないことが伝わるようにする。
        pct = min(used / limit, 1.0) * 100 if limit else 0
        width = max(pct, 2.0) if used > 0 else 0.0
        fill_class = "pro-usage-bar-fill is-near" if pct >= 90 else "pro-usage-bar-fill"
        st.markdown(
            f'<div class="pro-usage-bar" role="progressbar" '
            f'aria-valuenow="{used}" aria-valuemin="0" '
            f'aria-valuemax="{limit}" '
            f'aria-label="今月の使用量">'
            f'<div class="{fill_class}" style="width: {width:.1f}%"></div>'
            f"</div>",
            unsafe_allow_html=True,
        )
        if total == 0:
            st.caption("まだレシートがありません。上の「撮影」から1枚目を登録しましょう。")
        if st.session_state.get("pro_last_crop"):
            st.image(
                st.session_state["pro_last_crop"],
                width=120,
                caption="余白を落とした画像",
            )
        if st.session_state.get("records_load_error"):
            st.error(st.session_state["records_load_error"])
        if st.button("クラウドの明細を読み込み直す", key="pro_reload_records"):
            ensure_records_loaded(force=True)
            st.rerun()
        if status.get("ok"):
            st.markdown(f"**読み取り完了：{status['ok']} 件を登録しました**")
            if status.get("detail"):
                st.caption(status["detail"])
        if failed:
            names = "、".join(entry["prep"]["name"] for entry in failed[:5])
            if len(failed) > 5:
                names += f" ほか {len(failed) - 5} 件"
            if any(entry["busy"] for entry in failed):
                st.markdown(
                    "**混み合っています。少し待ってからもう一度お試しください。**"
                )
            else:
                st.markdown(
                    "**読み取れなかったものがあります。"
                    "画像を確認して、もう一度お試しください。**"
                )
            st.caption(f"対象：{names}")
            if st.button("もう一度読み取る", key="pro_ocr_retry", width="stretch"):
                _retry_ocr_failed()


def _register_one_prep(prep: dict) -> None:
    """準備済み1件を読み取って登録し、状態ゾーンに結果を置く（失敗は例外）。"""
    parsed = analyze_receipt(prep["payload_bytes"], mime_type=prep["mime_type"])
    rows = _register_prepared(prep, parsed)
    if not rows:
        st.session_state["ocr_status"] = {
            "ok": 0,
            "detail": "登録済みの明細に画像を付け直しました（件数は増えません）。"
            if st.session_state.get("_pro_reattached")
            else "同じ明細がすでにあるため、二重登録を避けて登録しませんでした。",
        }
        return
    un_note = _sync_rows_to_un(rows)
    st.session_state["ocr_status"] = {
        "ok": 1,
        "detail": _registered_detail(rows, un_note),
    }


def register_file(uploaded_file):
    prep = _prepare_upload(uploaded_file)
    if prep is None:
        return
    _register_one_prep(prep)


# ==========================================
# ヒーロー（静かな導入）＋ メインの作業台
# ==========================================
logged_email = st.session_state.get("un_sync_email", "")
logged_in = bool(logged_email and st.session_state.get("un_access_token"))
total_records = len(st.session_state["records"])
used_this_month = monthly_used()

if st.session_state["is_pro"]:
    _plan_label = st.session_state.get("pro_plan_label") or "Standard有効中"
    # バーのバッジが「◆ Standard」を出すため、本文の先頭の
    # 「Standard有効中」は落として枠の種類だけ残す（重複表示防止）。
    # アカウント画面のステータス行は _plan_label をそのまま使う。
    status_text = _plan_label
    for _prefix in ("レシー撮る Standard有効中", "Standard有効中", "Standard"):
        if status_text.startswith(_prefix):
            status_text = status_text[len(_prefix):].strip(" ・") or "有効中"
            break
    status_badge = '<span class="un-member-badge">◆ Standard</span>' if logged_in else ""
elif logged_in:
    # バッジ（◆ FREE）と重複させない。本文は使用量・残りだけにする。
    status_text = monthly_status_text(
        used_this_month, FREE_MONTHLY_LIMIT, " ・ クラウド同期中"
    ).removeprefix("FREE ")
    status_badge = '<span class="un-member-badge">◆ FREE</span>'
else:
    status_text = monthly_status_text(used_this_month, FREE_MONTHLY_LIMIT, " ・ メール登録済み")
    status_badge = ""



def _apply_aria_labels() -> None:
    """主要ボタンの読み上げ名を付ける（検収36: メニュー・招待・出力・アップロード）。"""
    components.html(
        """
        <script>
        (function() {
          const doc = (window.parent && window.parent.document) || document;
          const set = (sel, label) => {
            const el = doc.querySelector(sel);
            if (el && !el.getAttribute("aria-label")) el.setAttribute("aria-label", label);
          };
          set(".st-key-pro_menu_toggle button", "メニューを開く・閉じる");
          set(".st-key-pro_top_invite button", "友達を招待する");
          set(".st-key-pro_goto_export button", "出力画面へ進む");
          doc.querySelectorAll('[data-testid="stFileUploader"] button').forEach((b) => {
            if (!b.getAttribute("aria-label")) {
              const zone = b.closest('[data-testid="stFileUploader"]');
              const label = zone ? (zone.getAttribute("aria-label") || "") : "";
              b.setAttribute("aria-label", label || "ファイルを選択する");
            }
          });
        })();
        </script>
        """,
        height=0,
    )
    components.html(page_language_script(), height=0)


def _drawer_outside_tap() -> None:
    """ドロワーの外側タップで閉じられるようにする。

    幕（body::after）の上をタップしたら、メニューボタンを押したことに
    して閉じる。ドロワー内と上部バーのタップでは閉じない。
    """
    components.html(
        """
        <script>
        (function() {
            const doc = (window.parent && window.parent.document) || document;
            if (doc.documentElement.dataset.pro_menuOutsideTap) return;
            doc.documentElement.dataset.pro_menuOutsideTap = "1";
            doc.addEventListener("click", function(event) {
                if (!doc.querySelector(".st-key-pro_menu")) return;
                if (event.target.closest(".st-key-pro_menu")) return;
                if (event.target.closest(".st-key-pro_topbar")) return;
                const btn = doc.querySelector(".st-key-pro_menu_toggle button");
                if (btn) btn.click();
            }, true);
        })();
        </script>
        """,
        height=0,
    )

# 上部バー（1行だけ）：左にメニュー（2本線）、真ん中にロゴ、右に「招待」。
# 招待パネルはこのバーのすぐ下に開く（内容は友達紹介セクションと共通）。
# ドロワーが開いている間は「招待」を出さない（ドロワーと競合させない）。
_apply_aria_labels()
_menu_open = bool(st.session_state.get("pro_menu_open"))
with st.container(key="pro_topbar"):
    _menu_col, _brand_col, _invite_col = st.columns(
        [1, 3, 1.5], vertical_alignment="center"
    )
    if _menu_col.button("メニュー", key="pro_menu_toggle", width="stretch"):
        _opening = not st.session_state.get("pro_menu_open", False)
        st.session_state["pro_menu_open"] = _opening
        if _opening:
            # ドロワーと招待パネルが重ならないよう、開くときは招待を閉じる
            st.session_state["pro_invite_open"] = False
        st.rerun()
    _brand_col.markdown(
        _pro_logo_html(
            "horizontal",
            "pro-logo-topbar",
            '<div class="pro-topbar-brand">レシー撮る</div>',
        ),
        unsafe_allow_html=True,
    )
    if logged_in and not _menu_open:
        if _invite_col.button("招待", key="pro_top_invite", width="stretch"):
            st.session_state["pro_invite_open"] = not st.session_state.get(
                "pro_invite_open", False
            )
            st.rerun()
if logged_in and st.session_state.get("pro_invite_open"):
    render_referral_section()

# メニューは左からかぶさるドロワー（_PRO_THEME_CSS で .st-key-pro_menu
# を position: fixed にして本文の上に重ねる。本文は押し下げない）。
# 行を選ぶとそのセクションへ移動してドロワーは閉じる。閉じるだけなら
# メニューボタンの再押下か、ドロワー外タップで足りるため、
# ドロワー内に「閉じる」行は置かない。
# 出力へはメイン画面の撮影ブロック下の「出力」ボタンを基本の動線に
# する（ドロワーの行には入れない）。
if st.session_state.get("pro_menu_open"):
    _drawer_outside_tap()
    with st.container(key="pro_menu"):
        if st.button("ホーム", key="pro_menu_input", width="stretch"):
            st.session_state["pro_section"] = "input"
            st.session_state["pro_menu_open"] = False
            st.rerun()
        if logged_in:
            if st.button("友達紹介", key="pro_menu_referral", width="stretch"):
                st.session_state["pro_section"] = "referral"
                st.session_state["pro_menu_open"] = False
                st.rerun()
        if st.button("アカウント・設定", key="pro_menu_account", width="stretch"):
            st.session_state["pro_section"] = "account"
            st.session_state["pro_menu_open"] = False
            st.rerun()
        # お問い合わせ（2026-12-22 ONLEE）：押すとメールが開く。
        with st.container(key="pro_menu_contact"):
            st.link_button("お問い合わせ", PRO_CONTACT_MAILTO, width="stretch")
        # UN（金持ちのキャッシュフロー）の案内はアカウント設定画面ではなく、
        # ドロワーの一番下に置く（margin-top:auto で最下部に寄せる）。
        if SHOW_UN_IN_RESHITORU:
            with st.container(key="pro_menu_un"):
                st.markdown(
                    """
                    <div class="pro-spotlight">
                      <div class="pro-spotlight-kicker">UN | 金持ちのキャッシュフロー</div>
                      <div class="pro-spotlight-copy">撮った経費がそのまま手残り・納税リザーブ・資産スコア（UN）に変わります。</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                st.link_button(
                    "UN | 金持ちのキャッシュフローを開く",
                    get_secret("UN_APP_URL") or DEFAULT_UN_APP_URL,
                    width="stretch",
                )

if logged_in:
    if st.session_state.get("pro_section", "input") != "account":
        # ログイン後のメインでは大きなヒーローカードは出さない（上部バーの
        # ブランド名と重複し、撮影ブロックと「出力」ボタンを画面外へ押し出すため）。
        # 会員状態だけを1行のピルに圧縮して、上部バーのすぐ下に出す。
        st.markdown(
            f"""
            <div class="pro-status pro-status-main">{status_badge}<span class="pro-status-text">{html.escape(status_text)}</span></div>
            """,
            unsafe_allow_html=True,
        )
    # アカウント画面は詳細ステータス行（プラン＋メール）があるため、
    # バッジ付きのバーもヒーローも出さない（Standard表示の重複防止）。
else:
    st.markdown(
        f"""
        <div class="pro-hero">
          {_pro_logo_html("horizontal", "pro-logo-horizontal", f'<div class="pro-brand">{PRO_BRAND_KICKER}</div><div class="pro-title">レシー撮る</div>')}
          <div class="pro-sub">レシートを撮るだけで経費データに。確定申告の準備がぐっとラクに。</div>
          <div class="pro-status">{status_badge}<span class="pro-status-text">{html.escape(status_text)}</span></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

_claim_note = st.session_state.get("referral_claim_note")
if _claim_note:
    _level, _text = _claim_note
    if _level == "success":
        st.success(_text)
    elif _level == "warning":
        st.warning(_text)
    else:
        st.info(_text)

# セクションは左ドロワー（上のブロック）で切り替える。ドロワーが
# 開いていても、今いるセクションはそのまま下に表示され続ける。
_section = st.session_state.get("pro_section", "input")

if _section == "input":
    allowed = not is_monthly_limit_reached(used_this_month, current_monthly_limit())
    # 今月の件数・残りは状態ゾーンのカードに集約した（render_status_zone）。
    warn_threshold = WARN_LIMIT_WITH_IMAGES if st.session_state["keep_images"] else WARN_LIMIT_TEXT_ONLY
    if total_records >= warn_threshold:
        st.warning(f"現在 {total_records} 件登録されています。「3 出力」から保存してください。")
    if not allowed:
        st.warning(monthly_limit_message())

    else:
        st.markdown(_step_label(1, "撮影"), unsafe_allow_html=True)

        apply_camera_capture_preference()

        # 撮影と画像・PDF選択は縦に積んだ全幅ボタンのままにする
        # （並べるとタッチターゲットが小さくなる。1画面への収まりは
        # ヒーロー圧縮と余白の削減で確保する）。
        cam_file = st.file_uploader(
            "撮影",
            type=["jpg", "jpeg", "png", "webp", "heic"],
            accept_multiple_files=False,
            key=f"cam_up_{st.session_state['cam_key']}",
            label_visibility="collapsed",
        )
        if cam_file is not None:
            raw_check = cam_file.getvalue()
            if raw_check:
                f_digest = hashlib.sha256(raw_check).hexdigest()
                if f_digest not in st.session_state["processed_hashes"]:
                    prep = _single_photo_prep(cam_file)
                    if prep is not None:
                        with st.spinner(f"解析中: {cam_file.name}"):
                            try:
                                _register_one_prep(prep)
                            except Exception as exc:
                                # 失敗分は保持して状態ゾーンで再試行できるようにする
                                # （API の生応答は出さない。混雑かどうかだけ覚える）
                                _remember_ocr_failure(
                                    prep, ocr_error_is_busy(exc)
                                )
                                st.session_state["ocr_status"] = {
                                    "ok": 0,
                                    "detail": "",
                                }
            st.session_state["cam_key"] += 1
            st.rerun()

        picked_files = st.file_uploader(
            "画像・PDFを選択",
            type=["jpg", "jpeg", "png", "webp", "heic", "pdf"],
            accept_multiple_files=True,
            key=f"up_{st.session_state['up_key']}",
            label_visibility="collapsed",
        )
        if picked_files:
            attempted = False
            preps = []
            limit_hit = False
            reserved = monthly_used()
            several = []  # 複数のレシートが写っていた写真の名前
            if len(picked_files) > 1:
                st.session_state["pro_multi"] = None
                st.session_state["pro_last_crop"] = None
            for f in picked_files:
                raw_check = f.getvalue()
                if not raw_check:
                    continue
                f_digest = hashlib.sha256(raw_check).hexdigest()
                if f_digest in st.session_state["processed_hashes"]:
                    continue
                if is_monthly_limit_reached(reserved, current_monthly_limit()):
                    limit_hit = True
                    attempted = True
                    break
                if len(picked_files) == 1:
                    prep = _single_photo_prep(f)
                    # 複数枚の確認待ちになったときも、アップローダは空にする。
                    attempted = True
                else:
                    scan = _scan_upload(f)
                    if scan is not None and scan.count > 1:
                        # 黙って1件にまとめないよう、この写真は読み取らない。
                        several.append(f.name)
                        attempted = True
                        continue
                    prep = _cropped_prep(f, scan)
                if prep is None:
                    continue
                attempted = True
                reserved += 1  # 登録できた分だけ無料枠を数える（上限の判定を逐次版に合わせる）
                preps.append(prep)
            if preps:
                # 解析だけ並列（A）→ 登録は順次、UN 同期はまとめて 1 回（B）。
                # 進み具合はその場で出し（D）、結果は状態ゾーンに集約する。
                results = _analyze_uploads_parallel(preps)
                _settle_ocr_batch(preps, results)
                if limit_hit:
                    st.session_state["last_status"] = (
                        "warning",
                        monthly_limit_message(),
                    )
            elif limit_hit:
                st.session_state["last_status"] = (
                    "warning",
                    monthly_limit_message(),
                )
            if several:
                st.session_state["last_status"] = (
                    "warning",
                    f"「{'、'.join(several[:3])}」には複数のレシートが写っています。"
                    "この写真は1枚だけ選び直してください。",
                )
            if attempted:
                # 失敗してもアップローダを空にする（同じファイルの無限再解析を防ぐ）
                st.session_state["up_key"] += 1
                st.rerun()

        st.caption(
            "レシートの周りの余白は自動で落とします。何枚かまとめて撮るときは、"
            "濃い色の上に少し離して並べてください。"
        )
        render_multi_receipts()

    # 状態ゾーン（撮影ブロックの下、「出力」ボタンの上）
    render_status_zone()

    if st.session_state["last_status"]:
        level, text = st.session_state["last_status"]
        if level == "success":
            st.success(text)
        elif level == "warning":
            st.warning(text)
        else:
            st.error(text)

# メイン画面の基本動線：撮影ブロック（＋結果表示）の下から出力へ進む。
# 段階ラベルは「1 撮影」「2 状態」と同じ形でボタンの上に置き、
# ボタンの文字は「出力」だけにする。
if _section != "export":
    _close_row_picker()

if _section == "input":
    st.markdown(_step_label(3, "出力"), unsafe_allow_html=True)
    render_keep_images_toggle()
    _no_records = not st.session_state["records"]
    if _no_records:
        st.caption("レシートを登録すると出力できます。")
    if st.button(
        "出力", key="pro_goto_export", width="stretch", disabled=_no_records
    ):
        st.session_state["pro_section"] = "export"
        st.rerun()

if _section == "export":
    if not st.session_state["records"]:
        st.markdown(
            '<div class="pro-export-summary">'
            '<span><span class="lbl">件数</span><span class="val">0</span></span>'
            '<span><span class="lbl">合計</span><span class="val">¥0</span></span>'
            "</div>",
            unsafe_allow_html=True,
        )
        render_keep_images_status()
        st.info("データがありません。ホームでレシートを撮ると、ここに出力できます。")
    else:
        visible_records = [
            {key: value for key, value in rec.items() if not str(key).startswith("_")}
            for rec in st.session_state["records"]
            if isinstance(rec, dict)
        ]
        df_view = pd.DataFrame(visible_records)
        # 初期表示で日付・金額・勘定科目が切れずに読めるよう主要列を前へ。
        _view_cols = [
            c
            for c in [
                "日付", "取引先・店名", "税込金額", "勘定科目", "支払方法",
                "税率(%)", "消費税額", "インボイス番号", "摘要・品目", "画像ファイル名",
            ]
            if c in df_view.columns
        ] + [c for c in df_view.columns if c not in {
            "日付", "取引先・店名", "税込金額", "勘定科目", "支払方法",
            "税率(%)", "消費税額", "インボイス番号", "摘要・品目", "画像ファイル名",
        }]
        df_view = df_view[_view_cols]
        # 復元レコード（消費税額="" 等）と撮影直後レコード（数値）が混ざると
        # 列の型が混在し、data_editor が型不一致でエラーになる
        # （2026-12-13 実機：1枚撮影→出力でエラー）。表示前に型をそろえる。
        # 税率は選択肢の表示にする（読めない値は「要確認」。0% にしない）。
        if "税率(%)" in df_view.columns:
            df_view["税率(%)"] = df_view["税率(%)"].map(tax_rate_label)
        for _col in ["税込金額", "消費税額"]:
            if _col in df_view.columns:
                df_view[_col] = (
                    pd.to_numeric(df_view[_col], errors="coerce").fillna(0).astype(int)
                )
        for _col in df_view.columns:
            if _col not in ("税込金額", "税率(%)", "消費税額", "要確認"):
                df_view[_col] = df_view[_col].fillna("").astype(str)
        # data_editor の選択列は空文字を「値なし」として灰色の「None」で描く
        # （Streamlit の仕様）。旧データの空欄は表示上「未選択」にし、
        # 保存するときは空に戻す（2026-12-14 再検収）。
        if "支払方法" in df_view.columns:
            df_view["支払方法"] = df_view["支払方法"].map(
                lambda v: clean_text(v) or PAYMENT_UNSET_LABEL
            )
        if "要確認" in df_view.columns:
            df_view["要確認"] = df_view["要確認"].fillna(False).astype(bool)
        # 行ごとの鉛筆（表示だけ。明細には保存しない）。
        df_view.insert(0, EDIT_COLUMN, EDIT_ICON)
        sum_amount = int(pd.to_numeric(df_view["税込金額"], errors="coerce").fillna(0).sum())
        st.markdown(
            '<div class="pro-export-summary">'
            f'<span><span class="lbl">件数</span><span class="val">{len(df_view)}</span></span>'
            f'<span><span class="lbl">合計</span><span class="val">¥{sum_amount:,}</span></span>'
            "</div>",
            unsafe_allow_html=True,
        )

        edited = st.data_editor(
            df_view,
            num_rows="dynamic",
            width="stretch",
            key="detail_editor",
            column_config={
                EDIT_COLUMN: st.column_config.ButtonColumn(
                    EDIT_COLUMN,
                    width=56,
                    pinned=True,
                    key="pro_edit_click",
                    on_click=_open_row_picker,
                ),
                # 見出し・日付が初期表示で切れないようピクセル幅で固定する。
                "日付": st.column_config.TextColumn("日付", width=112),
                "税込金額": st.column_config.NumberColumn(
                    "税込金額", format="¥%,d", width=112
                ),
                "勘定科目": st.column_config.SelectboxColumn(
                    "勘定科目", options=list(ACCOUNT_CATEGORIES), width=140,
                    disabled=True,
                ),
                "取引先・店名": st.column_config.TextColumn("取引先・店名", width=190),
                "税率(%)": st.column_config.SelectboxColumn(
                    "税率(%)", options=list(TAX_RATE_LABELS), width=110, disabled=True
                ),
                "消費税額": st.column_config.NumberColumn("消費税額", format="¥%,d", width=100),
                "支払方法": st.column_config.SelectboxColumn(
                    "支払方法",
                    options=[
                        PAYMENT_UNSET_LABEL, "現金", "クレジットカード",
                        "電子マネー・QR", "振込", "不明",
                    ],
                    width=150,
                    disabled=True,
                ),
                "摘要・品目": st.column_config.TextColumn("摘要・品目", width=190),
                "インボイス番号": st.column_config.TextColumn("登録番号（インボイス）", width=170),
                "画像ファイル名": st.column_config.TextColumn("画像ファイル名", width=170),
            },
        )
        _help_expander(
            "表の編集について",
            "表を直接編集すると、内容は UN（クラウド）にも自動で反映されます。"
            "行を削除するとクラウド側の明細も削除されます。最下行は追加用の空行です。"
            "勘定科目・支払方法・税率は、行の鉛筆を押すと出るボタンで選びます。",
        )
        if not edited.equals(df_view):
            previous = st.session_state["records"]
            new_records = edited.drop(columns=[EDIT_COLUMN]).to_dict(orient="records")
            for _rec in new_records:
                if clean_text(_rec.get("支払方法")) == PAYMENT_UNSET_LABEL:
                    _rec["支払方法"] = ""
                if "税率(%)" in _rec:
                    _rec["税率(%)"] = coerce_tax_rate(_rec["税率(%)"])
            # 行番号ではなく内容で対応付ける（途中の行削除で後ろの行が
            # 削除行のハッシュを引き継ぎ、クラウドで別の行が消えるのを防ぐ）。
            assign_edited_record_hashes(previous, new_records)
            sync_result = _commit_record_edits(previous, new_records)
            if len(new_records) != len(previous):
                # 行が減ると選んでいた行がずれるので閉じる。足した行には
                # 鉛筆がまだ無いので、表を描き直す。
                if len(new_records) < len(previous):
                    _close_row_picker()
                st.session_state["_edit_result"] = sync_result
                st.rerun()
            _show_sync_result(sync_result)

        edit_result = st.session_state.pop("_edit_result", None)
        if edit_result:
            _show_sync_result(edit_result)
        render_row_picker()

        # 画像同梱の設定は登録タブに移したため、ここでは状態表示だけ。
        render_keep_images_status()

        current_signature = records_signature(st.session_state["records"])
        if (
            st.session_state["export_dirty"]
            or st.session_state.get("export_signature") != current_signature
            or (
                st.session_state["detail_csv_bytes"] is None
                and st.session_state["zip_bytes"] is None
            )
        ):
            rebuild_export_files()

        # 保存は「共有・保存」（Web Share API）だけにする。
        # st.download_button は iPhone のアプリ内ブラウザ等で「○○で開く」
        # 画面へ遷移して戻れなくなるため使わない（2026-12-10 実機確認）。
        # 非対応環境では JS 側で隠れる。6MB 超は描画されない。
        # 画像同梱がオンなら ZIP、オフなら明細CSV（書き出しは CSV に統一。
        # ZIP の中も明細CSV＋集計CSV＋画像で、Excel は入れない）。
        if st.session_state["keep_images"] and st.session_state["zip_bytes"]:
            _share_html = build_share_button(
                st.session_state["zip_bytes"],
                st.session_state["zip_name"],
                "application/zip",
                label="明細（ZIP）を共有・保存",
                android_app=in_android_app(),
            )
        elif st.session_state["detail_csv_bytes"]:
            _share_html = build_share_button(
                st.session_state["detail_csv_bytes"],
                st.session_state["detail_csv_name"],
                "text/csv",
                label="明細CSVを共有・保存",
            )
        else:
            _share_html = ""
        zip_shown = bool(
            st.session_state["keep_images"] and st.session_state["zip_bytes"]
        )
        with st.container(key="pro_save_group"):
            if _share_html:
                components.html(_share_html, height=54)
            if zip_shown or st.session_state["detail_csv_bytes"]:
                _help_expander(
                    "保存方法について", ios_download_note(zip_file=zip_shown)
                )

        # 会計ソフト向け仕訳CSV（freee / マネーフォワード / 弥生会計）。
        # 明細CSV は人が見る表、こちらは会計ソフトへそのまま取り込むための
        # 仕訳データ。変換ルールは un_receipt 側（公式形式に準拠）。
        st.markdown("**会計ソフト用CSV（仕訳）**")
        _help_expander(
            "会計ソフト用CSVについて",
            "お使いの会計ソフトを選ぶと、そのソフトの仕訳インポート形式で"
            "「会計ソフト用CSVを共有・保存」から保存できます。相手勘定科目は支払方法から自動で入れています"
            "（現金→現金／クレジットカード→未払金／振込→普通預金など）。"
            "画像同梱がオンのときは、CSVとレシート画像（receipts フォルダ）を1つのZIPにまとめます。"
            "会計ソフトへはZIPの中のCSVを取り込んでください。",
        )
        journal_format = st.radio(
            "会計ソフト",
            options=list(JOURNAL_CSV_FORMATS.keys()),
            format_func=lambda key: JOURNAL_CSV_FORMATS[key][0],
            horizontal=True,
            key="journal_csv_format",
        )
        _journal_reason = journal_block_reason(
            st.session_state["records"], journal_format
        )
        if _journal_reason:
            st.warning(_journal_reason)
        else:
            # 画像同梱がオンなら、明細と同じく会計ソフト用CSVもレシート画像と
            # ZIP にまとめる（レシートの保存を基本にする。2026-12-22 ONLEE）。
            # 画像は大きいので、明細・形式・画像が変わったときだけ作り直す。
            _journal_cache_key = (
                records_signature(st.session_state["records"]),
                journal_format,
                bool(st.session_state["keep_images"]),
                tuple(sorted((st.session_state["saved_images"] or {}).keys())),
            )
            _journal_export = st.session_state.get("_journal_export_cache") or {}
            if _journal_export.get("key") != _journal_cache_key:
                _journal_export = build_journal_export(
                    st.session_state["records"],
                    journal_format,
                    bool(st.session_state["keep_images"]),
                    st.session_state["saved_images"] or {},
                    _file_stamp(),
                )
                _journal_export["key"] = _journal_cache_key
                st.session_state["_journal_export_cache"] = _journal_export
            _csv_share_html = build_share_button(
                _journal_export["bytes"],
                _journal_export["name"],
                _journal_export["mime"],
                label=_journal_export["label"],
                android_app=in_android_app(),
            )
            # 「保存方法について」は上の保存ブロックに1つだけ置く（重複させない）
            if _csv_share_html:
                components.html(_csv_share_html, height=54)

        st.caption(
            "この画面の表示だけをクリアします（クラウドの明細は消えません。"
            "明細を消すときは上の表で行を削除してください）。"
        )
        _clear_confirmed = st.checkbox(
            "表示をクリアすることを確認しました", key="pro_clear_confirmed"
        )
        if st.button(
            "データクリア", width="stretch", disabled=not _clear_confirmed
        ):
            st.session_state["records"] = []
            st.session_state["saved_images"] = {}
            st.session_state["processed_hashes"] = set()
            st.session_state["zip_bytes"] = None
            st.session_state["zip_name"] = ""
            st.session_state["excel_bytes"] = None
            st.session_state["excel_name"] = ""
            st.session_state["detail_csv_bytes"] = None
            st.session_state["detail_csv_name"] = ""
            st.session_state["export_dirty"] = False
            st.session_state["ocr_status"] = None
            st.session_state["ocr_failed"] = []
            st.session_state["pro_multi"] = None
            st.session_state["pro_last_crop"] = None
            st.session_state["last_status"] = ("warning", "クリアしました。")
            st.rerun()

    # 出力セクションからメインへ戻る動線（表記は「ホーム」に統一）
    if st.button("ホーム", key="pro_back_to_input", width="stretch"):
        st.session_state["pro_section"] = "input"
        st.rerun()

# ==========================================
# 友達紹介セクション（メニューから開く。ログイン中の人だけ）
# ==========================================
if _section == "referral" and logged_in:
    render_referral_section()

    if st.button("ホーム", key="pro_referral_back", width="stretch"):
        st.session_state["pro_section"] = "input"
        st.rerun()

# ==========================================
# アカウント・設定セクション（メニューから開く）
# ステータス行・契約管理・ログインはこちらに寄せる。UN の案内は
# ドロワー（アカウント・設定ボタンの下）へ移し、ここには置かない
# （開いたらすぐ設定内容が見えるように）。
# ==========================================
if _section == "account":
    if logged_in:
        if st.session_state["is_pro"]:
            status_line = _plan_label
        else:
            status_line = monthly_status_text(used_this_month, FREE_MONTHLY_LIMIT)
        st.markdown(
            f'<div class="account-line">{html.escape(status_line)} ・ '
            f'<span class="un-email">{safe_email_html(logged_email)}</span> ・ クラウド同期中</div>',
            unsafe_allow_html=True,
        )
    elif st.session_state.get("pro_free_email"):
        st.markdown(
            f'<div class="account-line">{html.escape(monthly_status_text(used_this_month, FREE_MONTHLY_LIMIT))} ・ '
            f'<span class="un-email">{safe_email_html(st.session_state["pro_free_email"])}</span>'
            ' ・ メール確認後にログインするとクラウドに保存</div>',
            unsafe_allow_html=True,
        )

    if logged_in:
        # アカウント・設定は直接開く（Kim 指示）。折りたたんだままだと
        # もう1回タップが必要になるため、常に展開して出す。
        with st.expander(
            "アカウント管理・プラン変更 / ログアウト",
            expanded=True,
        ):
            if not st.session_state["is_pro"]:
                if in_android_app():
                    st.caption(f"今はFREE（月{FREE_MONTHLY_LIMIT}件まで）です。")
                else:
                    if st.session_state.get("pro_signup_standard_pending"):
                        st.info(
                            "新規登録時にStandardを選択いただきました。"
                            "内容をご確認のうえ、お申し込みへお進みください。"
                            f"今はFREE（月{FREE_MONTHLY_LIMIT}件まで）のままです。"
                        )
                    render_checkout_offer(
                        st,
                        stripe_module=stripe,
                        api_key=get_secret("STRIPE_SECRET_KEY"),
                        app=APP_RESHITORU,
                        email=logged_email,
                        app_url=pro_app_url(),
                        get_secret=get_secret,
                        key_prefix="pro_billing",
                        title=f"レシー撮る Standard（月{PAID_MONTHLY_LIMIT:,}件まで）",
                    )
                    if st.session_state.get("pro_signup_standard_pending"):
                        if st.button(
                            "あとで検討する（FREEで使う）",
                            key="pro_signup_standard_dismiss",
                            width="stretch",
                        ):
                            clear_signup_plan_choice(logged_email)
                            st.session_state["pro_section"] = "input"
                            st.rerun()
                if st.button("登録完了後にステータスを更新する", width="stretch"):
                    ok, plan_label, msg, kind = verify_email_subscription(logged_email)
                    if ok:
                        clear_signup_plan_choice(logged_email)
                        st.session_state["is_pro"] = True
                        st.session_state["pro_email"] = logged_email
                        st.session_state["pro_plan_label"] = plan_label
                        st.session_state["pro_membership_kind"] = kind
                        st.session_state["last_status"] = ("success", msg)
                        st.rerun()
                    else:
                        st.info(msg)
            else:
                kind = st.session_state.get("pro_membership_kind", "")
                if kind and kind != MEMBERSHIP_STRIPE:
                    # Stripe で決済していない枠には請求管理リンクを出さない。
                    # 枠の名前（特別枠など）は上のステータス行に既に出ているため、
                    # ここでは繰り返さず決済不要のことだけを伝える（重複表示防止）。
                    if not in_android_app():
                        st.caption("Stripe決済は不要です。")
                else:
                    render_cancellation_controls(
                        st,
                        stripe_module=stripe,
                        api_key=get_secret("STRIPE_SECRET_KEY"),
                        subscription=current_pro_billing_snapshot(logged_email),
                        key_prefix="pro_billing",
                        on_cancelled=lambda _decision: st.session_state.__setitem__(
                            "pro_billing_snapshot", None
                        ),
                    )
                    portal_url = get_secret("STRIPE_PORTAL_URL")
                    if portal_url and not in_android_app():
                        st.caption("お支払い方法の変更はこちら")
                        st.caption(f"→ [Stripe ご契約管理ページを開く ↗]({portal_url})")

            st.markdown("**パスワード変更**")
            fix_auth_autocomplete()
            _pro_new_pw = st.text_input("新しいパスワード（8文字以上）", type="password", key="pro_new_pw")
            _pro_new_pw2 = st.text_input("新しいパスワード（確認用）", type="password", key="pro_new_pw2")
            _pro_pw_ready = (
                len(str(_pro_new_pw or "")) >= 8 and _pro_new_pw == _pro_new_pw2
            )
            if _pro_new_pw and len(str(_pro_new_pw)) < 8:
                st.caption("パスワードは8文字以上で設定してください。")
            elif _pro_new_pw2 and _pro_new_pw != _pro_new_pw2:
                st.caption("確認用パスワードが一致していません。")
            _pro_pw_submit = st.button(
                "パスワードを変更する", width="stretch",
                disabled=not _pro_pw_ready, key="pro_pw_change_submit",
            )
            if _pro_pw_submit:
                if len(str(_pro_new_pw or "")) < 8:
                    st.warning("パスワードは8文字以上で設定してください。")
                elif _pro_new_pw != _pro_new_pw2:
                    st.warning("確認用パスワードが一致していません。")
                else:
                    try:
                        un_change_password(st.session_state.get("un_access_token", ""), _pro_new_pw)
                        st.success("パスワードを変更しました。次回からは新しいパスワードでログインしてください。")
                    except Exception as exc:
                        st.error(f"変更できませんでした：{auth_error_hint(exc)}")

            st.markdown("**メールアドレス変更**")
            _pro_new_email = st.text_input(
                "新しいメールアドレス", placeholder="example@gmail.com",
                key="pro_new_email",
            )
            _pro_email_submit = st.button(
                "確認メールを送る", width="stretch",
                disabled="@" not in str(_pro_new_email or ""),
                key="pro_email_change_submit",
            )
            if _pro_email_submit:
                if "@" not in str(_pro_new_email or ""):
                    st.warning("正しいメールアドレスを入力してください。")
                else:
                    try:
                        un_change_email(
                            st.session_state.get("un_access_token", ""),
                            _pro_new_email,
                        )
                        st.success(
                            "新しいメールアドレス宛てに確認メールを送りました。"
                            "リンクを開くと変更が完了します。"
                        )
                    except Exception as exc:
                        st.error(f"変更できませんでした：{auth_error_hint(exc)}")

            st.markdown("**ご案内メール**")
            st.caption(
                "現在の設定：受け取る（保存済み）"
                if st.session_state.get("pro_marketing_opt_in", False)
                else "現在の設定：受け取らない（保存済み）"
            )
            _marketing_now = st.toggle(
                "使い方や新機能のご案内メールを受け取る",
                value=bool(st.session_state.get("pro_marketing_opt_in", False)),
                key="pro_marketing_toggle",
            )
            if _marketing_now != bool(
                st.session_state.get("pro_marketing_opt_in", False)
            ):
                try:
                    un_set_marketing_opt_in(
                        st.session_state.get("un_access_token", ""), _marketing_now
                    )
                    st.session_state["pro_marketing_opt_in"] = _marketing_now
                    st.success(
                        "ご案内メールを受け取る設定にしました。"
                        if _marketing_now
                        else "ご案内メールの配信を停止しました。"
                    )
                except Exception as exc:
                    st.error(f"設定できませんでした：{auth_error_hint(exc)}")

            st.markdown("**退会**")
            st.caption(
                "退会をご希望の場合は、下のボタンからメールでお申し込みください。"
                "アカウントと紐づくデータを削除します。有料プランの方は、"
                "先に解約をお願いします。"
            )
            st.link_button(
                "退会を申し込む（メール）",
                "mailto:info@onleeone.com?subject="
                + urllib.parse.quote("レシー撮る 退会申込")
                + "&body="
                + urllib.parse.quote(
                    f"登録メールアドレス：{logged_email}\n退会を希望します。"
                ),
                width="stretch",
            )

            render_legal_toggle("pro_legal_account")

            if st.button("ログアウトする", width="stretch"):
                clear_un_login_state()
                st.session_state["last_status"] = ("warning", "ログアウトしました。")
                st.rerun()
    else:
        if _restore_note:
            st.info(_restore_note)
        with st.expander(
            "すでにアカウントをお持ちの方はこちら（ログイン）",
            expanded=is_monthly_limit_reached(used_this_month, FREE_MONTHLY_LIMIT),
        ):
            st.caption("ログインすると、データがクラウドに同期されます。Standardの方は月1,000件まで読み取れます。")
            fix_auth_autocomplete()
            t_in, t_up = st.tabs(["メンバーログイン", "新規アカウント作成"])
            with t_in:
                render_member_login_form("pro_un_login_form")

            with t_up:
                account_signup_plan = render_signup_plan_choice(
                    "pro_account_signup_plan"
                )
                with st.form("pro_un_signup_form"):
                    s_mail = st.text_input("メールアドレス", placeholder="example@gmail.com", key="pro_su_mail")
                    s_pw = st.text_input("パスワード（8文字以上）", type="password", key="pro_su_pw")
                    s_pw2 = st.text_input("パスワード（確認用）", type="password", key="pro_su_pw2")
                    s_terms_agreed = st.checkbox(
                        TERMS_CONSENT_LABEL, value=False, key="pro_su_terms_agreed"
                    )
                    s_marketing_opt_in = st.checkbox(
                        MARKETING_EMAIL_CONSENT_LABEL,
                        value=False,
                        key="pro_su_marketing_opt_in",
                    )
                    _acct_sending = time.time() - float(
                        st.session_state.get("_pro_signup_submitting_at", 0) or 0
                    ) < 60
                    pro_signup_submitted = st.form_submit_button(
                        "送信中…" if _acct_sending else "アカウントを作成する",
                        width="stretch",
                        disabled=_acct_sending,
                    )
                if pro_signup_submitted:
                    if "@" not in s_mail or "." not in s_mail:
                        st.warning("正しいメールアドレスを入力してください。")
                    elif len(s_pw) < 8:
                        st.warning("パスワードは8文字以上で設定してください。")
                    elif s_pw != s_pw2:
                        st.warning("確認用パスワードが一致していません。")
                    elif signup_consent_error(s_terms_agreed):
                        st.warning(signup_consent_error(s_terms_agreed))
                    elif (
                        (st.session_state.get("_pro_signup_last_attempt") or {}).get(
                            "email"
                        )
                        == normalize_email(s_mail)
                        and time.time()
                        - float(
                            (st.session_state.get("_pro_signup_last_attempt") or {}).get(
                                "at", 0
                            )
                            or 0
                        )
                        < 60
                    ):
                        remember_pending_email_confirmation(
                            normalize_email(s_mail), "signup"
                        )
                        st.rerun()
                    else:
                        st.session_state["_pro_signup_last_attempt"] = {
                            "email": normalize_email(s_mail),
                            "at": time.time(),
                        }
                        st.session_state["_pro_signup_submitting_at"] = time.time()
                        # 入口登録と同じく、処理中は Cookie 描画を遅らせる
                        st.session_state["_pro_defer_cookie_writes"] = True
                        if s_marketing_opt_in:
                            register_free_lead(normalize_email(s_mail))
                        with st.spinner("アカウントを作成しています…"):
                            try:
                                res = un_auth_request(
                                    signup_endpoint(),
                                    {
                                        "email": normalize_email(s_mail),
                                        "password": s_pw,
                                        "data": signup_consent_metadata(
                                            s_terms_agreed, s_marketing_opt_in
                                        ),
                                    },
                                )
                                handle_signup_response(
                                    normalize_email(s_mail),
                                    res or {},
                                    account_signup_plan,
                                )
                                st.rerun()
                            except Exception as exc:
                                if is_already_registered_error(exc):
                                    remember_signup_plan_choice(
                                        normalize_email(s_mail), account_signup_plan
                                    )
                                    remember_pending_email_confirmation(
                                        normalize_email(s_mail), "signup"
                                    )
                                    st.rerun()
                                if is_rate_limit_error(exc):
                                    remember_signup_plan_choice(
                                        normalize_email(s_mail), account_signup_plan
                                    )
                                    remember_pending_email_confirmation(
                                        normalize_email(s_mail), "rate_limit"
                                    )
                                    st.rerun()
                                st.session_state.pop(
                                    "_pro_signup_submitting_at", None
                                )
                                st.session_state.pop(
                                    "_pro_signup_last_attempt", None
                                )
                                st.session_state.pop(
                                    "_pro_defer_cookie_writes", None
                                )
                                st.error(f"登録できませんでした：{auth_error_hint(exc)}")
            if not in_android_app():
                st.caption("Standardはログイン後、アカウント・設定から申し込めます。")

            render_legal_toggle("pro_legal_checkout")

            valid_codes = get_valid_passcodes()
            if valid_codes:
                entered_code = st.text_input("招待パスコード", type="password", key="unlock_code_input")
                if st.button("パスコードを有効化", width="stretch"):
                    if entered_code.strip() in valid_codes:
                        st.session_state["is_pro"] = True
                        st.session_state["pro_plan_label"] = "Standard有効中（パスコード認証）"
                        st.session_state["pro_membership_kind"] = MEMBERSHIP_PASSCODE
                        st.session_state["last_status"] = ("success", "Standardを有効化しました。")
                        st.rerun()
                    else:
                        st.error("パスコードが一致しません。")

    if st.button("ホーム", key="pro_account_back", width="stretch"):
        st.session_state["pro_section"] = "input"
        st.rerun()
