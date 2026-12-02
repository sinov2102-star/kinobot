-- KinoBot database schema
-- PostgreSQL 17 / Supabase
-- Version: 1.0.0
-- IMPORTANT:
-- 1) Review this file before running it in the Supabase SQL Editor.
-- 2) RLS is enabled on every public table. No client policies are added yet,
--    so anon/authenticated clients cannot read or write rows by default.
-- 3) Keep the Supabase secret/service-role key on the trusted server only.

begin;

-- 1. users
create table public.users (
  id uuid primary key default gen_random_uuid(),
  telegram_id bigint not null unique,
  username text,
  first_name text,
  last_name text,
  language_code text not null default 'uz' check (language_code in ('uz','ru')),
  is_blocked boolean not null default false,
  joined_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 2. user_settings
create table public.user_settings (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references public.users(id) on delete cascade,
  notifications_enabled boolean not null default true,
  new_movies_notifications boolean not null default true,
  premium_reminders_enabled boolean not null default true,
  preferred_quality text not null default 'auto' check (preferred_quality in ('auto','360p','480p','720p','1080p')),
  settings jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 3. user_stats
create table public.user_stats (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references public.users(id) on delete cascade,
  movies_watched integer not null default 0 check (movies_watched >= 0),
  episodes_watched integer not null default 0 check (episodes_watched >= 0),
  minutes_watched bigint not null default 0 check (minutes_watched >= 0),
  ai_requests_total integer not null default 0 check (ai_requests_total >= 0),
  last_active_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 4. categories
create table public.categories (
  id uuid primary key default gen_random_uuid(),
  name_uz text not null,
  name_ru text not null,
  slug text not null unique,
  description_uz text,
  description_ru text,
  sort_order integer not null default 0,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 5. admins
create table public.admins (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null unique references public.users(id) on delete cascade,
  role text not null default 'admin' check (role in ('owner','admin','moderator','content_manager')),
  permissions jsonb not null default '{}'::jsonb,
  added_by uuid references public.users(id) on delete set null,
  is_active boolean not null default true,
  created_at timestamptz not null default now()
);

-- 6. movies
create table public.movies (
  id uuid primary key default gen_random_uuid(),
  title_uz text not null,
  title_ru text not null,
  original_title text,
  slug text unique,
  synopsis_uz text,
  synopsis_ru text,
  content_type text not null check (content_type in ('movie','series','anime','cartoon','documentary')),
  release_date date,
  release_year integer check (release_year is null or release_year between 1888 and 2200),
  country text,
  duration_minutes integer check (duration_minutes is null or duration_minutes > 0),
  age_rating text,
  audio_languages text[] not null default '{}',
  subtitle_languages text[] not null default '{}',
  poster_media_id uuid,
  backdrop_media_id uuid,
  average_rating numeric(3,2) not null default 0 check (average_rating between 0 and 10),
  ratings_count integer not null default 0 check (ratings_count >= 0),
  is_premium boolean not null default false,
  status text not null default 'draft' check (status in ('draft','published','archived')),
  published_at timestamptz,
  created_by uuid references public.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 7. movie_categories
create table public.movie_categories (
  movie_id uuid not null references public.movies(id) on delete cascade,
  category_id uuid not null references public.categories(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (movie_id, category_id)
);

-- 8. movie_credits
create table public.movie_credits (
  id uuid primary key default gen_random_uuid(),
  movie_id uuid not null references public.movies(id) on delete cascade,
  person_name text not null,
  role text not null check (role in ('actor','director','writer','producer','other')),
  character_name text,
  sort_order integer not null default 0,
  created_at timestamptz not null default now()
);

-- 9. seasons
create table public.seasons (
  id uuid primary key default gen_random_uuid(),
  movie_id uuid not null references public.movies(id) on delete cascade,
  season_number integer not null check (season_number > 0),
  title_uz text,
  title_ru text,
  description_uz text,
  description_ru text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (movie_id, season_number)
);

-- 10. episodes
create table public.episodes (
  id uuid primary key default gen_random_uuid(),
  season_id uuid not null references public.seasons(id) on delete cascade,
  episode_number integer not null check (episode_number > 0),
  title_uz text not null,
  title_ru text not null,
  description_uz text,
  description_ru text,
  duration_minutes integer check (duration_minutes is null or duration_minutes > 0),
  release_date date,
  status text not null default 'draft' check (status in ('draft','published','archived')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (season_id, episode_number)
);

-- 11. watch_history
create table public.watch_history (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  movie_id uuid references public.movies(id) on delete cascade,
  episode_id uuid references public.episodes(id) on delete cascade,
  progress_seconds integer not null default 0 check (progress_seconds >= 0),
  completed boolean not null default false,
  last_watched_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  check (movie_id is not null or episode_id is not null)
);

-- 12. favorites
create table public.favorites (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  movie_id uuid not null references public.movies(id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (user_id, movie_id)
);

-- 13. watch_later
create table public.watch_later (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  movie_id uuid not null references public.movies(id) on delete cascade,
  created_at timestamptz not null default now(),
  unique (user_id, movie_id)
);

-- 14. movie_reviews
create table public.movie_reviews (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  movie_id uuid not null references public.movies(id) on delete cascade,
  rating numeric(3,1) not null check (rating between 1 and 10),
  review_text text,
  is_visible boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, movie_id)
);

-- 15. media_files
create table public.media_files (
  id uuid primary key default gen_random_uuid(),
  movie_id uuid references public.movies(id) on delete cascade,
  episode_id uuid references public.episodes(id) on delete cascade,
  storage_bucket text,
  storage_path text,
  telegram_file_id text,
  telegram_file_unique_id text,
  media_kind text not null check (media_kind in ('video','poster','backdrop','thumbnail','subtitle','other')),
  mime_type text,
  file_size_bytes bigint check (file_size_bytes is null or file_size_bytes >= 0),
  is_primary boolean not null default false,
  created_at timestamptz not null default now(),
  check (movie_id is not null or episode_id is not null),
  unique (storage_bucket, storage_path)
);

-- 16. media_variants
create table public.media_variants (
  id uuid primary key default gen_random_uuid(),
  media_file_id uuid not null references public.media_files(id) on delete cascade,
  quality text not null check (quality in ('240p','360p','480p','720p','1080p','1440p','2160p','original')),
  storage_bucket text,
  storage_path text,
  telegram_file_id text,
  file_size_bytes bigint check (file_size_bytes is null or file_size_bytes >= 0),
  bitrate_kbps integer check (bitrate_kbps is null or bitrate_kbps > 0),
  created_at timestamptz not null default now(),
  unique (media_file_id, quality),
  unique (storage_bucket, storage_path)
);

-- 17. subscription_plans
create table public.subscription_plans (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  name_uz text not null,
  name_ru text not null,
  price_uzs integer not null default 0 check (price_uzs >= 0),
  price_stars integer not null default 0 check (price_stars >= 0),
  duration_days integer not null default 30 check (duration_days > 0),
  benefits jsonb not null default '{}'::jsonb,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 18. subscriptions
create table public.subscriptions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  plan_id uuid not null references public.subscription_plans(id) on delete restrict,
  status text not null default 'pending' check (status in ('pending','active','expired','cancelled','refunded')),
  starts_at timestamptz,
  ends_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (ends_at is null or starts_at is null or ends_at > starts_at)
);

-- 19. payments
create table public.payments (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete restrict,
  subscription_id uuid references public.subscriptions(id) on delete set null,
  provider text not null check (provider in ('telegram_stars','uzs_provider','manual')),
  provider_payment_id text,
  currency text not null check (currency in ('UZS','XTR')),
  amount numeric(14,2) not null check (amount >= 0),
  status text not null default 'pending' check (status in ('pending','paid','failed','refunded','cancelled')),
  paid_at timestamptz,
  raw_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (provider, provider_payment_id)
);

-- 20. admin_audit_logs
create table public.admin_audit_logs (
  id uuid primary key default gen_random_uuid(),
  admin_user_id uuid references public.users(id) on delete set null,
  action text not null,
  target_type text,
  target_id text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

-- 21. ai_usage
create table public.ai_usage (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.users(id) on delete cascade,
  usage_date date not null default current_date,
  request_count integer not null default 0 check (request_count >= 0),
  recommendation_history jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, usage_date)
);

-- 22. notifications
create table public.notifications (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references public.users(id) on delete cascade,
  notification_type text not null,
  title_uz text,
  title_ru text,
  body_uz text,
  body_ru text,
  payload jsonb not null default '{}'::jsonb,
  status text not null default 'queued' check (status in ('queued','sent','failed','read')),
  scheduled_at timestamptz,
  sent_at timestamptz,
  created_at timestamptz not null default now()
);

-- 23. ads
create table public.ads (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  content text,
  target_url text,
  placement text not null default 'main_menu',
  is_active boolean not null default true,
  starts_at timestamptz,
  ends_at timestamptz,
  impressions bigint not null default 0 check (impressions >= 0),
  clicks bigint not null default 0 check (clicks >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 24. referrals
create table public.referrals (
  id uuid primary key default gen_random_uuid(),
  referrer_user_id uuid not null references public.users(id) on delete cascade,
  referred_user_id uuid not null unique references public.users(id) on delete cascade,
  status text not null default 'pending' check (status in ('pending','qualified','rewarded','rejected')),
  qualified_at timestamptz,
  rewarded_at timestamptz,
  created_at timestamptz not null default now(),
  check (referrer_user_id <> referred_user_id)
);

-- Foreign keys for media references (declared after media_files exists).
alter table public.movies
  add constraint movies_poster_media_fk foreign key (poster_media_id)
  references public.media_files(id) on delete set null;
alter table public.movies
  add constraint movies_backdrop_media_fk foreign key (backdrop_media_id)
  references public.media_files(id) on delete set null;

-- Helpful indexes
create index users_telegram_id_idx on public.users(telegram_id);
create index movies_status_type_idx on public.movies(status, content_type);
create index movies_title_uz_idx on public.movies using gin (to_tsvector('simple', coalesce(title_uz,'')));
create index movies_title_ru_idx on public.movies using gin (to_tsvector('simple', coalesce(title_ru,'')));
create index movie_credits_movie_role_idx on public.movie_credits(movie_id, role);
create index seasons_movie_idx on public.seasons(movie_id, season_number);
create index episodes_season_idx on public.episodes(season_id, episode_number);
create index watch_history_user_recent_idx on public.watch_history(user_id, last_watched_at desc);
create index favorites_user_idx on public.favorites(user_id);
create index watch_later_user_idx on public.watch_later(user_id);
create index reviews_movie_idx on public.movie_reviews(movie_id, created_at desc);
create index subscriptions_user_status_idx on public.subscriptions(user_id, status, ends_at desc);
create index payments_user_created_idx on public.payments(user_id, created_at desc);
create index notifications_queue_idx on public.notifications(status, scheduled_at);
create index referrals_referrer_idx on public.referrals(referrer_user_id, status);

-- updated_at trigger helper
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

do $$
declare
  table_name text;
begin
  foreach table_name in array array[
    'users','user_settings','user_stats','categories','movies','seasons',
    'episodes','movie_reviews','subscription_plans','subscriptions',
    'ai_usage','ads'
  ]
  loop
    execute format(
      'create trigger set_updated_at before update on public.%I for each row execute function public.set_updated_at()',
      table_name
    );
  end loop;
end;
$$;

-- Secure every public table by default. Add narrowly scoped policies later
-- only after the bot's authentication and ownership model is implemented.
do $$
declare
  table_name text;
begin
  foreach table_name in array array[
    'users','user_settings','user_stats','categories','admins','movies',
    'movie_categories','movie_credits','seasons','episodes','watch_history',
    'favorites','watch_later','movie_reviews','media_files','media_variants',
    'subscription_plans','subscriptions','payments','admin_audit_logs',
    'ai_usage','notifications','ads','referrals'
  ]
  loop
    execute format('alter table public.%I enable row level security', table_name);
  end loop;
end;
$$;

commit;

-- Supabase Data API note:
-- New public-schema tables may need to be explicitly exposed in the
-- Dashboard's Data API settings. RLS and API exposure are separate controls.
