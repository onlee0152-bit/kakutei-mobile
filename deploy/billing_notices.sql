-- ============================================================
-- 課金前通知（pre-charge notice）の送信記録
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（プロジェクト: un-database）
-- 実行順  : このファイルを上から順に、そのまま 1 回実行する
-- 何度実行しても安全（if not exists）
--
-- 役割:
--   * 日次ジョブ（billing_notices.py）が notice_id ごとに 1 行だけ記録し、
--     同じ通知を二度送らないための claim（送信権確保）に使う
--   * status: claimed（送信中）→ sent（送信済み）/ failed（失敗・翌日再送）
--   * アプリからは直接読めない。Cron ジョブが service_role キーで触る
--     （service_role キーは Render の Cron ジョブ環境変数だけに入れる）
--
-- この SQL を実行しないと、日次ジョブは記録先が無くエラーで止まります
-- （重複送信を避けるため、記録できない場合は送信しない設計）。
-- ============================================================

create table if not exists public.un_billing_notices (
  notice_id       text primary key,
  app             text not null,
  kind            text not null,  -- cancellation_deadline / charge_reminder / charge_reminder_final（UN D-3）
  email           text not null,
  subscription_id text not null default '',
  scheduled_at    timestamptz not null,
  charge_at       timestamptz not null,
  status          text not null default 'claimed',  -- claimed / sent / failed
  claimed_at      timestamptz not null default now(),
  sent_at         timestamptz,
  error           text
);

create index if not exists un_billing_notices_charge_at_idx
  on public.un_billing_notices (charge_at);

-- アプリ（anon / authenticated）からは一切触れない。
alter table public.un_billing_notices enable row level security;
revoke all on public.un_billing_notices from anon, authenticated;
