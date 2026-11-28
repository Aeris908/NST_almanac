CREATE TABLE IF NOT EXISTS articles (
  id bigint PRIMARY KEY,
  group_id bigint NOT NULL,
  title text NOT NULL,
  source text NOT NULL DEFAULT '',
  view_url text,
  views integer NOT NULL DEFAULT 0,
  created integer,
  edited integer,
  creator_id bigint,
  editor_id bigint,
  who_can_edit integer,
  who_can_view integer,
  current_user_can_edit integer,
  current_user_can_edit_access integer,
  editor_system integer NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS article_history (
  id bigserial PRIMARY KEY,
  article_id bigint NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
  length integer,
  edited_at integer NOT NULL,
  editor_id bigint,
  editor_name text
);

CREATE INDEX IF NOT EXISTS article_history_article_id_idx
  ON article_history (article_id, edited_at DESC);

CREATE TABLE IF NOT EXISTS photo_files (
  photo_id text PRIMARY KEY,
  url text,
  unavailable boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS users (
  id bigserial PRIMARY KEY,
  username text NOT NULL,
  password_hash text NOT NULL,
  is_admin boolean NOT NULL DEFAULT false,
  can_edit boolean NOT NULL DEFAULT false,
  can_delete boolean NOT NULL DEFAULT false,
  can_create boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_idx
  ON users (lower(username));

CREATE TABLE IF NOT EXISTS sessions (
  token_hash text PRIMARY KEY,
  user_id bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at timestamptz NOT NULL
);
