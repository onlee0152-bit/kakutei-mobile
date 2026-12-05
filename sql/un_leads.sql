-- ============================================================
-- 撮るだけ確定申告 Pro — 無料お試しのメール登録（un_leads）
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（プロジェクト: un-database）
-- 何度実行しても安全（create ... if not exists / create or replace）。
--
-- 目的:
--   無料でもメールアドレスを登録してもらう。auth/v1/signup は
--   ・メール確認が必要な設定では、確認がすむまでセッションが返らない
--   ・確認メールの送信制限に当たると、ユーザー自体が作られない
--   ことがあるため、登録の成否に関係なくメールを残せる場所を用意する。
--
--   un_leads は anon / authenticated から直接は読めない（RLS + revoke）。
--   書き込みは下の security definer 関数だけ。
--   一覧は SQL Editor か、管理用の service_role キーでだけ見える。
-- ============================================================

create table if not exists public.un_leads (
  email         text primary key,
  source        text not null default 'pro_free',
  first_seen_at timestamptz not null default now(),
  last_seen_at  timestamptz not null default now(),
  open_count    integer not null default 1
);

comment on table public.un_leads is
  '無料お試しなどで集めたメールアドレス（DM・ご案内の宛先）。アプリからは読めない。';

alter table public.un_leads enable row level security;
revoke all on public.un_leads from anon, authenticated;

-- ------------------------------------------------------------
-- 登録 RPC: メールアドレスを 1 件だけ足す（未ログインでも呼べる）
--   ・形式をサーバー側でも確認する
--   ・同じメールは重複させず、回数と最終日時だけ更新する
--   ・画面には何も返さない（メールの存在を他人に確かめられないように）
-- ------------------------------------------------------------
create or replace function public.un_register_lead(p_email text, p_source text default 'pro_free')
returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  em text := lower(btrim(coalesce(p_email, '')));
  src text := coalesce(nullif(btrim(p_source), ''), 'pro_free');
begin
  if em = '' or length(em) > 254
     or em !~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$' then
    raise exception 'invalid email';
  end if;
  if length(src) > 40 then
    src := left(src, 40);
  end if;

  insert into public.un_leads (email, source)
  values (em, src)
  on conflict (email) do update
     set last_seen_at = now(),
         open_count = public.un_leads.open_count + 1,
         source = excluded.source;
end $$;

revoke all on function public.un_register_lead(text, text) from public;
grant execute on function public.un_register_lead(text, text) to anon, authenticated;

notify pgrst, 'reload schema';

-- ------------------------------------------------------------
-- 確認（SQL Editor で）
-- ------------------------------------------------------------
-- select count(*) from public.un_leads;
-- select email, source, first_seen_at, open_count
--   from public.un_leads order by first_seen_at desc limit 20;
--
-- メール送信の宛先に使うとき（BCC でまとめて送る例）
-- select string_agg(email, ',') from public.un_leads where source = 'pro_free';
