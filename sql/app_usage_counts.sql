-- ============================================================
-- レシー撮る — 利用状況の日ごとの回数（app_daily_counts）
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（アプリと同じプロジェクト）
-- 何度実行しても安全。
--
-- 数えるのは「日付・出来事の名前・回数・秒の合計」だけ。
-- メールアドレス、IP、端末の識別子、写真、レシートの中身は保存しない。
--
-- 数字の見方: Table Editor で app_daily_funnel を開く（新しい日が上）。
-- ============================================================

create table if not exists public.app_daily_counts (
  day     date    not null,
  event   text    not null,
  n       bigint  not null default 0,
  seconds numeric not null default 0,
  primary key (day, event)
);

comment on table public.app_daily_counts is
  '利用状況の日ごとの回数（個人を特定する情報なし）。アプリからは読めない。';

alter table public.app_daily_counts enable row level security;
revoke all on public.app_daily_counts from anon, authenticated;

create or replace function public.app_count(p_event text, p_seconds numeric default 0, p_times integer default 1)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
  if p_event is null or p_event not in (
    'app_open', 'trial_open', 'trial_sample', 'trial_read_ok', 'trial_read_ng',
    'trial_limit', 'trial_export', 'member_read_ok', 'member_read_ng',
    'member_batch_ok', 'member_batch_ng', 'signup'
  ) then
    return;
  end if;
  insert into public.app_daily_counts (day, event, n, seconds)
  values (
    (now() at time zone 'Asia/Tokyo')::date,
    p_event,
    least(greatest(coalesce(p_times, 1), 1), 100),
    least(greatest(coalesce(p_seconds, 0), 0), 600)
  )
  on conflict (day, event) do update
     set n = public.app_daily_counts.n + excluded.n,
         seconds = public.app_daily_counts.seconds + excluded.seconds;
end $$;

revoke all on function public.app_count(text, numeric, integer) from public;
grant execute on function public.app_count(text, numeric, integer) to anon, authenticated;

create or replace view public.app_daily_funnel with (security_invoker = true) as
select
  day as "日付",
  coalesce(sum(n) filter (where event = 'app_open'), 0)       as "アプリを開いた",
  coalesce(sum(n) filter (where event = 'trial_open'), 0)     as "体験を開いた",
  coalesce(sum(n) filter (where event = 'trial_sample'), 0)   as "体験サンプル",
  coalesce(sum(n) filter (where event in ('trial_read_ok', 'trial_read_ng')), 0) as "体験で撮影",
  coalesce(sum(n) filter (where event = 'trial_read_ok'), 0)  as "体験 読取成功",
  coalesce(sum(n) filter (where event = 'trial_read_ng'), 0)  as "体験 読取失敗",
  round(
    sum(seconds) filter (where event in ('trial_read_ok', 'trial_read_ng'))
      / nullif(sum(n) filter (where event in ('trial_read_ok', 'trial_read_ng')), 0), 1
  ) as "体験 平均秒",
  coalesce(sum(n) filter (where event = 'trial_limit'), 0)    as "体験 回数切れ",
  coalesce(sum(n) filter (where event = 'trial_export'), 0)   as "体験 CSV保存",
  coalesce(sum(n) filter (where event = 'signup'), 0)         as "新規登録",
  coalesce(sum(n) filter (where event in ('member_read_ok', 'member_batch_ok')), 0) as "会員 読取成功",
  coalesce(sum(n) filter (where event in ('member_read_ng', 'member_batch_ng')), 0) as "会員 読取失敗",
  round(
    sum(seconds) filter (where event in ('member_read_ok', 'member_read_ng'))
      / nullif(sum(n) filter (where event in ('member_read_ok', 'member_read_ng')), 0), 1
  ) as "会員 平均秒(1枚ずつ)"
from public.app_daily_counts
group by day
order by day desc;

revoke all on public.app_daily_funnel from anon, authenticated;

notify pgrst, 'reload schema';
