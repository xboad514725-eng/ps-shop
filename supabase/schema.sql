-- ============================================================
-- نظام شاشات البلايستيشن - مخطط قاعدة البيانات على Supabase
-- المرحلة الجاية: نسخة احتياطية + تقارير من الموبايل من بره البيت.
-- السيرفر المحلي (SQLite) هو المصدر الأساسي، وده نسخة مرآة.
-- شغّل الملف ده في Supabase → SQL Editor (مرة واحدة).
-- ============================================================

create table if not exists public.screens (
  num             int primary key,
  name            text not null,
  tier            text,
  price_per_hour  numeric(10,2) not null default 20,
  is_active       boolean not null default true,
  created_at      timestamptz not null default now()
);

create table if not exists public.sessions (
  id              bigint generated always as identity primary key,
  local_id        bigint,                       -- رقم الجلسة على السيرفر المحلي
  screen          int not null references public.screens(num),
  start_ts        timestamptz not null,
  end_ts          timestamptz not null,         -- النهاية المحجوزة
  booked_minutes  numeric(10,2) not null check (booked_minutes > 0),
  price_per_hour  numeric(10,2) not null check (price_per_hour >= 0),
  price           numeric(10,2) not null check (price >= 0),
  status          text not null check (status in ('active','done','stopped')),
  stopped_ts      timestamptz,
  note            text,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (local_id)
);

create index if not exists sessions_start_idx  on public.sessions (start_ts desc);
create index if not exists sessions_screen_idx on public.sessions (screen, status);

create table if not exists public.settings (
  key         text primary key,
  value       jsonb not null,
  updated_at  timestamptz not null default now()
);

-- ملخص يومي جاهز للتقارير
create or replace view public.daily_report as
select
  (start_ts at time zone 'Africa/Cairo')::date as day,
  count(*)                                    as sessions,
  sum(price)                                  as revenue,
  round(avg(booked_minutes), 1)               as avg_minutes
from public.sessions
group by 1;

-- تحديث updated_at تلقائيًا
create or replace function public.touch_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end $$;

drop trigger if exists sessions_touch on public.sessions;
create trigger sessions_touch before update on public.sessions
for each row execute function public.touch_updated_at();

-- ============================================================
-- الأمان: مفيش وصول مباشر من المتصفح.
-- RLS مقفول على anon و authenticated، والمفتاح الوحيد اللي بيكتب
-- هو service_role (بيتحط في السيرفر المحلي بس، ومينفعش يتحط في الصفحة).
-- ============================================================
alter table public.screens  enable row level security;
alter table public.sessions enable row level security;
alter table public.settings enable row level security;

revoke all on public.screens, public.sessions, public.settings from anon, authenticated;
revoke all on public.daily_report from anon, authenticated;

-- لو حبيت بعدين تدّي صاحب المحل قراءة بس من تطبيق تاني:
-- create policy "owner reads sessions" on public.sessions
--   for select to authenticated using (auth.jwt() ->> 'email' = 'OWNER_EMAIL');

insert into public.screens (num, name, tier, price_per_hour) values
  (1, 'شاشة 1', 'PS5', 30),
  (2, 'شاشة 2', 'PS5', 30),
  (3, 'شاشة 3', 'PS5', 30),
  (4, 'شاشة 4', 'PS4', 20),
  (5, 'شاشة 5', 'PS4', 20),
  (6, 'شاشة 6', 'PS4', 20),
  (7, 'شاشة 7', 'PS4', 20)
on conflict (num) do nothing;

insert into public.settings (key, value) values
  ('shop_name', '"محل بلايستيشن"'::jsonb),
  ('currency',  '"جنيه"'::jsonb)
on conflict (key) do nothing;
