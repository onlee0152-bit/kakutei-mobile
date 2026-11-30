import hashlib
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import pandas as pd
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image, ImageOps

st.set_page_config(
    page_title="UN｜金持ちのキャッシュフロー",
    page_icon="🌊",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    [data-testid="stHeader"],
    [data-testid="stToolbar"],
    #MainMenu,
    footer {
        display: none !important;
    }
    .block-container {
        padding-top: 1.2rem !important;
        padding-bottom: 2.0rem !important;
    }
    .un-header {
        background: #1e293b;
        color: #f8fafc;
        padding: 18px 20px;
        border-radius: 16px;
        margin-bottom: 16px;
    }
    .un-brand {
        font-size: 0.82rem;
        letter-spacing: 0.14em;
        color: #cbd5e1;
        margin-bottom: 4px;
    }
    .un-title {
        font-size: 1.35rem;
        font-weight: 700;
        margin: 0;
    }
    .un-sub {
        font-size: 0.88rem;
        color: #94a3b8;
        margin-top: 4px;
    }
    .un-badge-row {
        display: flex;
        justify-content: space-between;
        align-items: center;
        background: #f5f3ef;
        border: 1px solid #e2ddd5;
        border-radius: 12px;
        padding: 12px 16px;
        margin-bottom: 16px;
    }
    .un-stage {
        font-weight: 700;
        color: #1f2937;
        font-size: 0.96rem;
    }
    .un-wallet {
        font-weight: 700;
        color: #0f172a;
        background: #ffffff;
        border: 1px solid #d6d3cd;
        padding: 4px 12px;
        border-radius: 999px;
        font-size: 0.92rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

PRIMARY_MODEL = "gemini-3.1-flash-lite"

INVEST_CATEGORIES = {"広告宣伝費", "外注工賃", "新聞図書費"}
WATCH_CATEGORIES = {"接待交際費", "会議費", "雑費"}

ACCOUNT_CATEGORIES = [
    "消耗品費", "旅費交通費", "接待交際費", "会議費", "通信費",
    "水道光熱費", "地代家賃", "新聞図書費", "広告宣伝費", "車両費",
    "支払手数料", "外注工賃", "修繕費", "租税公課", "雑費",
]


def get_secret(key: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(key, default)).strip()
    except Exception:
        return default


# ==========================================
# Supabase REST API ヘルパー（追加パッケージ不要）
# ==========================================
def sb_request(method: str, path: str, params: dict = None, payload=None, prefer: str = ""):
    base_url = get_secret("SUPABASE_URL").rstrip("/")
    api_key = get_secret("SUPABASE_KEY")
    if not base_url or not api_key:
        raise RuntimeError("SUPABASE_URL または SUPABASE_KEY が Secrets に設定されていません。")

    url = f"{base_url}/rest/v1/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    headers = {
        "apikey": api_key,
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else []
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Supabase通信エラー ({e.code}): {err_body}")


def load_user_data(email: str):
    email_clean = email.strip().lower()
    users = sb_request("GET", "un_users", {"user_email": f"eq.{email_clean}", "select": "*"})
    if not users:
        sb_request(
            "POST",
            "un_users",
            payload={
                "user_email": email_clean,
                "opening_balance": 500000,
                "tax_reserve_rate": 20,
                "un_balance": 0,
                "current_stage": "Stage 1：整頓開始",
            },
            prefer="return=representation",
        )
        user_row = {
            "opening_balance": 500000,
            "tax_reserve_rate": 20,
            "un_balance": 0,
            "current_stage": "Stage 1：整頓開始",
        }
    else:
        user_row = users[0]

    txs = sb_request(
        "GET",
        "un_transactions",
        {"user_email": f"eq.{email_clean}", "order": "tx_date.desc,id.desc", "select": "*"},
    )
    logs = sb_request(
        "GET",
        "un_wallet_logs",
        {"user_email": f"eq.{email_clean}", "order": "created_at.desc", "limit": "50", "select": "*"},
    )
    return user_row, txs, logs


def update_user_profile(email: str, opening_balance: int, tax_reserve_rate: int, un_balance: int, stage: str):
    sb_request(
        "PATCH",
        "un_users",
        {"user_email": f"eq.{email.strip().lower()}"},
        payload={
            "opening_balance": int(opening_balance),
            "tax_reserve_rate": int(tax_reserve_rate),
            "un_balance": int(un_balance),
            "current_stage": stage,
            "updated_at": datetime.utcnow().isoformat() + "Z",
        },
    )


def save_transactions_to_db(email: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    res = sb_request(
        "POST",
        "un_transactions",
        {"on_conflict": "user_email,row_hash"},
        payload=rows,
        prefer="resolution=ignore-duplicates,return=representation",
    )
    return len(res) if isinstance(res, list) else 0


def award_un_db(email: str, amount: int, reason: str):
    email_clean = email.strip().lower()
    sb_request(
        "POST",
        "un_wallet_logs",
        payload={"user_email": email_clean, "delta_un": int(amount), "reason": reason},
    )
    st.session_state["un_balance"] = int(st.session_state.get("un_balance", 0)) + int(amount)
    update_user_profile(
        email_clean,
        st.session_state["opening_balance"],
        st.session_state["tax_reserve_rate"],
        st.session_state["un_balance"],
        st.session_state.get("current_stage", "Stage 1：整頓開始"),
    )


def map_cf_attribute(category: str, flow_type: str) -> str:
    if flow_type == "入金":
        return "入金・売上"
    if category in INVEST_CATEGORIES:
        return "未来への投資"
    if category in WATCH_CATEGORIES:
        return "見直し余地"
    return "事業・生活維持"


def make_row_hash(date_str: str, flow_type: str, store: str, amount: int) -> str:
    raw = f"{str(date_str).strip()}|{flow_type}|{str(store).strip().lower()}|{int(amount)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def optimize_image(file_bytes: bytes, max_px: int = 1400, quality: int = 80) -> bytes:
    try:
        img = Image.open(io.BytesIO(file_bytes))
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


def parse_smartpay_screenshot(img_bytes: bytes) -> list[dict]:
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY が Secrets に設定されていません。")

    client = genai.Client(api_key=api_key)
    today_year = datetime.now().year
    prompt = (
        "これはPayPay、クレジットカード、モバイルPASMO、銀行アプリなどの利用履歴スクリーンショットです。\n"
        "画面に表示されている決済・入出金の履歴をすべて抽出し、JSON配列（items）で返してください。\n"
        f"- date: YYYY-MM-DD形式（年の記載がなければ {today_year} 年として補完）\n"
        "- flow_type: 出金（支払い・購入）なら '出金'、入金（チャージ返金・振込受取等）なら '入金'\n"
        "- partner: 店舗名・サービス名・振込元\n"
        f"- category: 出金の場合は次から1つ選択: {', '.join(ACCOUNT_CATEGORIES)}。入金の場合は '売上・入金'\n"
        "- amount: 金額（正の整数）\n"
        "- memo: 決済手段や補足があれば簡潔に"
    )
    schema = {
        "type": "OBJECT",
        "properties": {
            "items": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "date": {"type": "STRING"},
                        "flow_type": {"type": "STRING"},
                        "partner": {"type": "STRING"},
                        "category": {"type": "STRING"},
                        "amount": {"type": "INTEGER"},
                        "memo": {"type": "STRING"},
                    },
                    "required": ["date", "flow_type", "partner", "category", "amount", "memo"],
                },
            }
        },
        "required": ["items"],
    }

    res = client.models.generate_content(
        model=PRIMARY_MODEL,
        contents=[types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"), prompt],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.1,
        ),
    )
    raw = (res.text or "").strip()
    if raw.startswith("```"):
        raw = "\n".join(ln for ln in raw.splitlines() if not ln.strip().startswith("```")).strip()
    return json.loads(raw).get("items", [])


def build_cf_excel(df_all: pd.DataFrame, monthly_df: pd.DataFrame) -> bytes:
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df_all.to_excel(writer, index=False, sheet_name="入出金統合明細")
        monthly_df.to_excel(writer, index=False, sheet_name="月次キャッシュフロー")
    return out.getvalue()


# ==========================================
# ヘッダー＆ユーザーログイン（メール識別）
# ==========================================
st.markdown(
    """
    <div class="un-header">
      <div class="un-brand">UN — PREPARE THE VESSEL. LET THE FLOW BEGIN.</div>
      <div class="un-title">金持ちのキャッシュフロー</div>
      <div class="un-sub">クラウド自動保存＆リアルタイム・ダッシュボード</div>
    </div>
    """,
    unsafe_allow_html=True,
)

if "user_email" not in st.session_state:
    st.session_state["user_email"] = ""

if not st.session_state["user_email"]:
    st.markdown("#### ダッシュボードを開く")
    st.caption("メールアドレスを入力すると、クラウドに保存された過去データとUN紙幣を自動で読み込みます。")
    with st.form("login_form"):
        email_input = st.text_input("メールアドレス", placeholder="example@gmail.com")
        if st.form_submit_button("自分のダッシュボードを開く", use_container_width=True):
            if "@" in email_input and "." in email_input:
                st.session_state["user_email"] = email_input.strip().lower()
                st.rerun()
            else:
                st.warning("正しいメールアドレスを入力してください。")
    st.stop()

current_email = st.session_state["user_email"]

try:
    user_row, tx_rows, wallet_logs = load_user_data(current_email)
except Exception as exc:
    st.error(f"データベース接続エラー: {exc}")
    if st.button("別のメールアドレスでやり直す"):
        st.session_state["user_email"] = ""
        st.rerun()
    st.stop()

st.session_state["opening_balance"] = int(user_row.get("opening_balance", 500000))
st.session_state["tax_reserve_rate"] = int(user_row.get("tax_reserve_rate", 20))
st.session_state["un_balance"] = int(user_row.get("un_balance", 0))

# --- 集計・計算 ---
if tx_rows:
    df_all = pd.DataFrame(
        [
            {
                "ID": r["id"],
                "日付": str(r["tx_date"])[:10],
                "区分": r["flow_type"],
                "取引先・内容": r["partner"],
                "勘定科目": r["category"],
                "CF属性": r["cf_attribute"],
                "金額": int(r["amount"]),
                "メモ": r["memo"],
            }
            for r in tx_rows
        ]
    )
    df_all["年月"] = df_all["日付"].str.slice(0, 7)
    total_in = int(df_all.loc[df_all["区分"] == "入金", "金額"].sum())
    total_out = int(df_all.loc[df_all["区分"] == "出金", "金額"].sum())
    invest_out = int(df_all.loc[(df_all["区分"] == "出金") & (df_all["CF属性"] == "未来への投資"), "金額"].sum())
    watch_out = int(df_all.loc[(df_all["区分"] == "出金") & (df_all["CF属性"] == "見直し余地"), "金額"].sum())
    months_count = max(1, df_all["年月"].nunique())
else:
    df_all = pd.DataFrame()
    total_in = total_out = invest_out = watch_out = 0
    months_count = 1

net_cf = total_in - total_out
current_cash = st.session_state["opening_balance"] + net_cf
avg_monthly_out = (total_out / months_count) if total_out > 0 else 0
runway_months = (current_cash / avg_monthly_out) if avg_monthly_out > 0 else 0.0
retention_rate = ((net_cf + invest_out) / total_in * 100.0) if total_in > 0 else 0.0
watch_ratio = (watch_out / total_out * 100.0) if total_out > 0 else 0.0

score = sum(
    [
        (total_in > 0) and (total_out > 0),
        (retention_rate >= 10.0) and (watch_ratio < 20.0),
        runway_months >= 3.0,
    ]
)
if score == 3:
    stage_label = "Stage 3：循環（好機待機）"
elif score == 2:
    stage_label = "Stage 2：流れの安定"
else:
    stage_label = "Stage 1：整頓開始"

st.session_state["current_stage"] = stage_label

st.markdown(
    f"""
    <div class="un-badge-row">
      <div class="un-stage">{stage_label}</div>
      <div class="un-wallet">UN紙幣：{st.session_state['un_balance']:,} UN</div>
    </div>
    """,
    unsafe_allow_html=True,
)

col_u1, col_u2 = st.columns([3, 1])
col_u1.caption(f"ログイン中：{current_email}（クラウド自動保存ON）")
if col_u2.button("切替", use_container_width=True):
    st.session_state["user_email"] = ""
    st.rerun()

tab_dash, tab_import, tab_vessels, tab_data, tab_admin = st.tabs(
    ["流れ", "取り込み", "3つの器", f"明細 ({len(tx_rows)})", "UNモニター"]
)

# ==========================================
# タブ1：流れ（ダッシュボード）
# ==========================================
with tab_dash:
    c1, c2, c3 = st.columns(3)
    c1.metric("純キャッシュフロー", f"¥{net_cf:+,}")
    c2.metric("現金余白 (Runway)", f"{runway_months:.1f} ヶ月" if avg_monthly_out > 0 else "—")
    c3.metric("残存・投資率", f"{retention_rate:.1f}%" if total_in > 0 else "—")

    st.caption(f"現在手元残高目安：¥{current_cash:,}（期首残高 ¥{st.session_state['opening_balance']:,} ＋ 純CF ¥{net_cf:+,}）")

    if df_all.empty:
        st.info("「取り込み」タブからExcelやスマート決済スクショを登録すると、ここに自動で推移が描かれます。")
    else:
        monthly_in = df_all[df_all["区分"] == "入金"].groupby("年月")["金額"].sum()
        monthly_out = df_all[df_all["区分"] == "出金"].groupby("年月")["金額"].sum()
        months = sorted(df_all["年月"].unique())
        m_rows = []
        running_bal = st.session_state["opening_balance"]
        for m in months:
            inc = int(monthly_in.get(m, 0))
            out = int(monthly_out.get(m, 0))
            diff = inc - out
            running_bal += diff
            m_rows.append({"年月": m, "入金": inc, "出金": out, "純CF": diff, "月末残高": running_bal})
        monthly_df = pd.DataFrame(m_rows)

        st.markdown("#### 月次キャッシュフロー推移")
        st.bar_chart(monthly_df.set_index("年月")[["入金", "出金"]])
        st.dataframe(monthly_df, use_container_width=True, hide_index=True)

        st.markdown("#### 支出の質（お金の行き先）")
        out_df = df_all[df_all["区分"] == "出金"]
        if not out_df.empty:
            attr_df = out_df.groupby("CF属性", as_index=False)["金額"].sum()
            st.bar_chart(attr_df.set_index("CF属性")["金額"])
            st.dataframe(attr_df, use_container_width=True, hide_index=True)

# ==========================================
# タブ2：取り込み・記録（すべてSupabaseへ自動保存）
# ==========================================
with tab_import:
    st.markdown("#### ① 第1弾（確定申告 Pro）Excelの一括合体")
    excel_files = st.file_uploader("Excelファイル (.xlsx) を複数選択", type=["xlsx"], accept_multiple_files=True)
    if excel_files and st.button("クラウドへ一括保存する", use_container_width=True):
        rows_to_save = []
        for f in excel_files:
            try:
                xls = pd.ExcelFile(f)
                sheet = "経費明細一覧" if "経費明細一覧" in xls.sheet_names else xls.sheet_names[0]
                df = pd.read_excel(xls, sheet_name=sheet)
                for _, row in df.iterrows():
                    date_val = str(row.get("日付", datetime.now().strftime("%Y-%m-%d"))).strip()[:10]
                    partner = str(row.get("取引先・店名", row.get("取引先・内容", ""))).strip()
                    cat = str(row.get("勘定科目", "雑費")).strip()
                    amt = int(pd.to_numeric(row.get("税込金額", row.get("金額", 0)), errors="coerce") or 0)
                    memo = str(row.get("摘要・品目", row.get("メモ", ""))).strip()
                    flow_type = str(row.get("区分", "出金")).strip()
                    if flow_type not in ("入金", "出金"):
                        flow_type = "出金"
                    if amt > 0:
                        rows_to_save.append(
                            {
                                "user_email": current_email,
                                "row_hash": make_row_hash(date_val, flow_type, partner, amt),
                                "tx_date": date_val,
                                "flow_type": flow_type,
                                "partner": partner,
                                "category": cat,
                                "cf_attribute": map_cf_attribute(cat, flow_type),
                                "amount": amt,
                                "memo": memo,
                                "source": "excel_import",
                            }
                        )
            except Exception as exc:
                st.error(f"{f.name} の読込エラー: {exc}")

        added = save_transactions_to_db(current_email, rows_to_save)
        if added > 0:
            award_un_db(current_email, 200, f"Excelクラウド保存（{added}件）")
            st.success(f"{added} 件をクラウドに保存しました！ +200 UN 獲得")
            st.rerun()
        else:
            st.info("新規データはありませんでした（重複は自動スキップされます）。")

    st.divider()

    st.markdown("#### ② スマート決済（PayPay・クレカ・PASMO）スクショ読取")
    shot_file = st.file_uploader("利用履歴スクショを選択", type=["jpg", "jpeg", "png", "webp"])
    if shot_file is not None and st.button("スクショから抽出してクラウド保存", use_container_width=True):
        with st.spinner("履歴を解析してクラウド保存中..."):
            try:
                items = parse_smartpay_screenshot(optimize_image(shot_file.getvalue()))
                rows_to_save = []
                for it in items:
                    amt = int(it.get("amount", 0) or 0)
                    if amt <= 0:
                        continue
                    d_str = str(it.get("date", datetime.now().strftime("%Y-%m-%d")))[:10]
                    ft = it.get("flow_type", "出金")
                    pt = str(it.get("partner", ""))
                    cat = str(it.get("category", "雑費"))
                    rows_to_save.append(
                        {
                            "user_email": current_email,
                            "row_hash": make_row_hash(d_str, ft, pt, amt),
                            "tx_date": d_str,
                            "flow_type": ft,
                            "partner": pt,
                            "category": cat,
                            "cf_attribute": map_cf_attribute(cat, ft),
                            "amount": amt,
                            "memo": str(it.get("memo", "スクショ")),
                            "source": "screenshot",
                        }
                    )
                added = save_transactions_to_db(current_email, rows_to_save)
                if added > 0:
                    award_un_db(current_email, 150, f"スマート決済スクショ保存（{added}件）")
                    st.success(f"{added} 件をクラウドに保存しました！ +150 UN 獲得")
                    st.rerun()
                else:
                    st.warning("新規で保存できる履歴が見つかりませんでした。")
            except Exception as exc:
                st.error(f"解析エラー: {exc}")

    st.divider()

    st.markdown("#### ③ 入金（売上・報酬）の記録")
    with st.form("income_form", clear_on_submit=True):
        c_d, c_a = st.columns(2)
        in_date = c_d.date_input("入金日", value=datetime.now().date())
        in_amt = c_a.number_input("入金額（円）", min_value=0, step=10000, value=0)
        in_partner = st.text_input("入金元・案件名", placeholder="例：〇〇株式会社 売上振込")
        in_cat = st.selectbox("区分", ["事業売上", "配当・資産収入", "その他入金"])
        in_memo = st.text_input("メモ（任意）")
        if st.form_submit_button("入金をクラウド保存する", use_container_width=True):
            if in_amt > 0:
                d_str = in_date.strftime("%Y-%m-%d")
                pt = in_partner or in_cat
                added = save_transactions_to_db(
                    current_email,
                    [
                        {
                            "user_email": current_email,
                            "row_hash": make_row_hash(d_str, "入金", pt, int(in_amt)),
                            "tx_date": d_str,
                            "flow_type": "入金",
                            "partner": pt,
                            "category": in_cat,
                            "cf_attribute": "入金・売上",
                            "amount": int(in_amt),
                            "memo": in_memo,
                            "source": "manual",
                        }
                    ],
                )
                if added > 0:
                    award_un_db(current_email, 100, f"入金記録（¥{int(in_amt):,}）")
                    st.success(f"入金 ¥{int(in_amt):,} を保存しました！ +100 UN 獲得")
                    st.rerun()
                else:
                    st.warning("同じ内容の入金がすでに登録されています。")

    st.divider()
    st.markdown("#### ④ 期首残高（スタート時の手元現金）")
    new_bal = st.number_input("口座＋現金の合計（円）", min_value=0, step=50000, value=st.session_state["opening_balance"])
    if st.button("期首残高を保存", use_container_width=True):
        update_user_profile(
            current_email,
            int(new_bal),
            st.session_state["tax_reserve_rate"],
            st.session_state["un_balance"],
            stage_label,
        )
        st.success("期首残高をクラウドに保存しました。")
        st.rerun()

# ==========================================
# タブ3：3つの器
# ==========================================
with tab_vessels:
    st.markdown("#### 混ぜないための自動配分（3つの器）")
    base_profit = max(0, net_cf)
    tax_rate = st.slider("納税リザーブ率（%）", 0, 40, st.session_state["tax_reserve_rate"])
    tax_reserve = int(base_profit * (tax_rate / 100.0))
    free_cash = max(0, base_profit - tax_reserve)

    st.metric("最優先：納税リザーブ（手をつけないお金）", f"¥{tax_reserve:,}")
    st.caption(f"残りの自由配分キャッシュ：¥{free_cash:,}")

    v1, v2, v3 = st.columns(3)
    w_guard = v1.number_input("守り（手元現金）%", 0, 100, 34)
    w_grow = v2.number_input("攻め（事業投資）%", 0, 100, 33)
    w_asset = v3.number_input("育てる（長期資産）%", 0, 100, 33)
    w_sum = max(1, w_guard + w_grow + w_asset)

    v_guard = int(free_cash * (w_guard / w_sum))
    v_grow = int(free_cash * (w_grow / w_sum))
    v_asset = free_cash - v_guard - v_grow

    st.dataframe(
        pd.DataFrame(
            [
                {"器": "器A：守り（手元現金・好機待機）", "比率": f"{w_guard/w_sum*100:.1f}%", "目安額": f"¥{v_guard:,}"},
                {"器": "器B：攻め（事業・自己投資）", "比率": f"{w_grow/w_sum*100:.1f}%", "目安額": f"¥{v_grow:,}"},
                {"器": "器C：育てる（長期資産・積立）", "比率": f"{w_asset/w_sum*100:.1f}%", "目安額": f"¥{v_asset:,}"},
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )

# ==========================================
# タブ4：明細・出力・UN履歴
# ==========================================
with tab_data:
    if df_all.empty:
        st.info("まだ明細がありません。")
    else:
        st.dataframe(df_all.drop(columns=["ID", "年月"]), use_container_width=True, hide_index=True)

        monthly_in = df_all[df_all["区分"] == "入金"].groupby("年月")["金額"].sum()
        monthly_out = df_all[df_all["区分"] == "出金"].groupby("年月")["金額"].sum()
        months = sorted(df_all["年月"].unique())
        m_rows = []
        running_bal = st.session_state["opening_balance"]
        for m in months:
            inc = int(monthly_in.get(m, 0))
            out = int(monthly_out.get(m, 0))
            running_bal += (inc - out)
            m_rows.append({"年月": m, "入金": inc, "出金": out, "純CF": inc - out, "月末残高": running_bal})

        excel_bytes = build_cf_excel(df_all.drop(columns=["ID", "年月"]), pd.DataFrame(m_rows))
        st.download_button(
            label="統合キャッシュフロー Excel ダウンロード (.xlsx)",
            data=excel_bytes,
            file_name=f"un_cashflow_{datetime.now().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )

    st.divider()
    st.markdown("#### デジタル紙幣「UN」獲得履歴")
    if wallet_logs:
        log_df = pd.DataFrame(
            [{"日時": str(r["created_at"])[:16].replace("T", " "), "内容": r["reason"], "獲得UN": f"+{int(r['delta_un']):,} UN"} for r in wallet_logs]
        )
        st.dataframe(log_df, use_container_width=True, hide_index=True)
    else:
        st.caption("データを取り込むとUN紙幣が貯まります。")

# ==========================================
# タブ5：UN 運営モニター（管理者専用・匿名統計）
# ==========================================
with tab_admin:
    st.markdown("#### UN 運営・匿名データモニター")
    admin_pw = get_secret("ADMIN_PASSWORD", "un2026")
    entered_pw = st.text_input("管理者パスワード", type="password")
    if entered_pw == admin_pw:
        all_users = sb_request("GET", "un_users", {"select": "un_balance,current_stage"})
        all_txs = sb_request("GET", "un_transactions", {"select": "tx_date,flow_type,category,cf_attribute,amount,source"})

        m1, m2, m3 = st.columns(3)
        m1.metric("総ユーザー数", f"{len(all_users):,} 名")
        m2.metric("総データ蓄積数", f"{len(all_txs):,} 件")
        m3.metric("総UN紙幣発行量", f"{sum(int(u.get('un_balance', 0)) for u in all_users):,} UN")

        if all_txs:
            adf = pd.DataFrame(all_txs)
            adf["amount"] = pd.to_numeric(adf["amount"], errors="coerce").fillna(0).astype(int)
            out_adf = adf[adf["flow_type"] == "出金"]
            if not out_adf.empty:
                st.markdown("##### 匿名トレンド：カテゴリ別 支出総額")
                cat_sum = out_adf.groupby("category", as_index=False)["amount"].sum().sort_values("amount", ascending=False)
                st.bar_chart(cat_sum.set_index("category")["amount"])
                st.dataframe(cat_sum, use_container_width=True, hide_index=True)
    elif entered_pw:
        st.error("パスワードが違います。")
