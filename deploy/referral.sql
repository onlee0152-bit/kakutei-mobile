-- ============================================================
-- 友達紹介（招待）— Supabase のテーブルと RPC
-- ------------------------------------------------------------
-- 実行場所: Supabase Dashboard > SQL Editor（プロジェクト: un-database）
-- 実行順  : このファイルを上から順に、そのまま 1 回実行する
-- 何度実行しても安全（if not exists / create or replace）
--
-- 役割:
--   * 招待コード（1アカウント1つ）を発行する
--   * 招待リンク（?ref=CODE）から登録した人と、招待した人の両方に
--     UN の無料体験を1ヶ月（30日）ずつ付ける（合計は最大90日）
--   * 自分自身の招待・同じ人の二重利用・お互いの招待（A↔B）は付けない
--
-- この SQL を実行しなくてもアプリは動きます。その場合、招待の画面は
-- 「ただいま準備中」と表示され、無料体験は付与されません（1日10件の無料枠は
-- これまで通り動きます）。実行後は再読み込みだけで有効になります。
-- ============================================================

-- ------------------------------------------------------------
-- 1) テーブル（アプリからは直接読めない。RPC だけが触る）
-- ------------------------------------------------------------
create table if not exists public.un_referral_codes (
  code       text primary key,
  email      text not null unique,
  created_at timestamptz not null default now()
);

create table if not exists public.un_referrals (
  invitee_email text primary key,
  inviter_email text not null,
  code          text not null,
  created_at    timestamptz not null default now()
);

create table if not exists public.un_trials (
  email         text primary key,
  trial_ends_at timestamptz,
  invite_count  integer not null default 0,
  updated_at    timestamptz not null default now()
);

alter table public.un_referral_codes enable row level security;
alter table public.un_referrals     enable row level security;
alter table public.un_trials        enable row level security;

-- policy を作らない = anon / authenticated からは直接読めない。
-- 参照・更新は下の security definer 関数だけ。
revoke all on public.un_referral_codes from anon, authenticated;
revoke all on public.un_referrals     from anon, authenticated;
revoke all on public.un_trials        from anon, authenticated;

create index if not exists un_referrals_inviter_idx
  on public.un_referrals (inviter_email);

-- ------------------------------------------------------------
-- 2) 招待コードの発行（紛らわしい 0/O/1/I を除いた 8 文字）
-- ------------------------------------------------------------
create or replace function public.un_referral_new_code()
returns text
language plpgsql
security definer
set search_path = public
as $$
declare
  alphabet  text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  candidate text;
  i         int;
  attempt   int;
begin
  for attempt in 1..12 loop
    candidate := '';
    for i in 1..8 loop
      candidate := candidate || substr(alphabet, 1 + floor(random() * length(alphabet))::int, 1);
    end loop;
    if not exists (select 1 from public.un_referral_codes c where c.code = candidate) then
      return candidate;
    end if;
  end loop;
  raise exception 'could not allocate referral code';
end $$;

revoke all on function public.un_referral_new_code() from public;
revoke all on function public.un_referral_new_code() from anon, authenticated;

-- ------------------------------------------------------------
-- 3) 自分の招待コード・体験の残り（ログイン中の本人だけ）
--    初回に呼ばれたときにコードを1つ発行する。
-- ------------------------------------------------------------
create or replace function public.un_referral_status()
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me      text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  my_code text;
  trial   public.un_trials%rowtype;
begin
  if me = '' then
    raise exception 'login required';
  end if;

  select code into my_code from public.un_referral_codes c where c.email = me;
  if my_code is null then
    begin
      insert into public.un_referral_codes (code, email)
      values (public.un_referral_new_code(), me);
      select code into my_code from public.un_referral_codes c where c.email = me;
    exception when unique_violation then
      -- 同時に2回呼ばれた（もう片方が先に作った）
      select code into my_code from public.un_referral_codes c where c.email = me;
    end;
  end if;

  select * into trial from public.un_trials t where t.email = me;

  return jsonb_build_object(
    'code', my_code,
    'trial_ends_at', trial.trial_ends_at,
    'invite_count', coalesce(trial.invite_count, 0),
    'invited_by', (select r.inviter_email from public.un_referrals r where r.invitee_email = me)
  );
end $$;

revoke all on function public.un_referral_status() from public;
revoke all on function public.un_referral_status() from anon;
grant execute on function public.un_referral_status() to authenticated;

-- ------------------------------------------------------------
-- 4) 招待コードを使う（呼び出した本人＝被招待者）
--    両方に30日ずつ付与。合計は「今日から90日」を超えない。
-- ------------------------------------------------------------
create or replace function public.un_referral_claim(p_code text)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
  me        text := lower(btrim(coalesce(auth.jwt() ->> 'email', '')));
  clean     text := upper(regexp_replace(coalesce(p_code, ''), '[^A-Za-z0-9]', '', 'g'));
  inviter   text;
  existing  text;
  crossed   boolean;
  now_ts    timestamptz := now();
  my_end    timestamptz;
  inv_end   timestamptz;
  inv_count int;
begin
  if me = '' then
    raise exception 'login required';
  end if;

  if length(clean) < 4 or length(clean) > 16 then
    return jsonb_build_object('ok', false, 'reason', 'invalid_code');
  end if;

  select c.email into inviter from public.un_referral_codes c where c.code = clean;
  if inviter is null then
    return jsonb_build_object('ok', false, 'reason', 'invalid_code');
  end if;
  inviter := lower(inviter);

  if inviter = me then
    return jsonb_build_object('ok', false, 'reason', 'self_referral');
  end if;

  select r.inviter_email into existing from public.un_referrals r where r.invitee_email = me;
  if existing is not null then
    return jsonb_build_object('ok', false, 'reason', 'already_claimed', 'inviter_email', existing);
  end if;

  -- お互いのリンクを使い合う（A→B と B→A）のは付けない
  select exists(
    select 1 from public.un_referrals r
     where r.invitee_email = inviter and r.inviter_email = me
  ) into crossed;
  if crossed then
    return jsonb_build_object('ok', false, 'reason', 'mutual');
  end if;

  insert into public.un_referrals (invitee_email, inviter_email, code)
  values (me, inviter, clean);

  -- 被招待者（本人）
  select t.trial_ends_at into my_end from public.un_trials t where t.email = me for update;
  my_end := least(greatest(now_ts, coalesce(my_end, now_ts)) + interval '30 days',
                  now_ts + interval '90 days');
  insert into public.un_trials (email, trial_ends_at, invite_count, updated_at)
  values (me, my_end, 0, now_ts)
  on conflict (email) do update
     set trial_ends_at = excluded.trial_ends_at,
         updated_at = now_ts;

  -- 招待した人
  select t.trial_ends_at into inv_end from public.un_trials t where t.email = inviter for update;
  inv_end := least(greatest(now_ts, coalesce(inv_end, now_ts)) + interval '30 days',
                   now_ts + interval '90 days');
  insert into public.un_trials (email, trial_ends_at, invite_count, updated_at)
  values (inviter, inv_end, 1, now_ts)
  on conflict (email) do update
     set trial_ends_at = excluded.trial_ends_at,
         invite_count  = public.un_trials.invite_count + 1,
         updated_at    = now_ts;
  select t.invite_count into inv_count from public.un_trials t where t.email = inviter;

  return jsonb_build_object(
    'ok', true,
    'reason', 'ok',
    'trial_ends_at', my_end,
    'inviter_trial_ends_at', inv_end,
    'invite_count', coalesce(inv_count, 1)
  );
end $$;

revoke all on function public.un_referral_claim(text) from public;
revoke all on function public.un_referral_claim(text) from anon;
grant execute on function public.un_referral_claim(text) to authenticated;

-- ------------------------------------------------------------
-- 5) PostgREST のスキーマキャッシュ更新
-- ------------------------------------------------------------
notify pgrst, 'reload schema';

-- ------------------------------------------------------------
-- 6) 動作確認（任意。SQL Editor で実行）
-- ------------------------------------------------------------
-- select proname from pg_proc
--  where pronamespace = 'public'::regnamespace
--    and proname in ('un_referral_status', 'un_referral_claim', 'un_referral_new_code');
-- select code, email, created_at from public.un_referral_codes order by created_at desc;
-- select * from public.un_referrals order by created_at desc;
-- select email, trial_ends_at, invite_count from public.un_trials order by updated_at desc;
