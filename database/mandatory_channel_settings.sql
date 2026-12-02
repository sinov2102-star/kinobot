-- KinoBot mandatory sponsor channel settings
-- Run once in Supabase SQL Editor.
create table if not exists public.bot_settings (
  key text primary key,
  value jsonb not null default 'null'::jsonb,
  updated_at timestamptz not null default now()
);
alter table public.bot_settings enable row level security;
