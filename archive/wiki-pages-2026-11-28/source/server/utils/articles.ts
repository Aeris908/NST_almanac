let ready: Promise<void> | null = null

export function ensureArticleSchema() {
  ready ||= migrateArticles()
  return ready
}

async function migrateArticles() {
  const pool = usePool()
  await pool.query(`ALTER TABLE articles ADD COLUMN IF NOT EXISTS editor_system integer NOT NULL DEFAULT 0`)
  await pool.query(`CREATE SEQUENCE IF NOT EXISTS site_article_id_seq`)
  const seq = await pool.query(`SELECT last_value, is_called FROM site_article_id_seq`)
  const max = await pool.query(`SELECT COALESCE(MAX(id), 0)::bigint AS max_id FROM articles`)
  const floor = 1_000_000_000
  const last = Number(seq.rows[0].last_value)
  const next = seq.rows[0].is_called ? last + 1 : last
  const target = Math.max(next, Number(max.rows[0].max_id) + 1, floor)
  if (target !== next) {
    await pool.query(`SELECT setval('site_article_id_seq', $1, false)`, [target])
  }
}

export function readArticleText(body: { title?: unknown, source?: unknown }) {
  const title = String(body?.title || "").trim()
  const source = body?.source
  if (!title || title.length > 500) {
    throw createError({ statusCode: 400, statusMessage: "Укажите название не длиннее 500 символов" })
  }
  if (typeof source !== "string" || source.length > 2_000_000) {
    throw createError({ statusCode: 400, statusMessage: "Текст статьи пустой или слишком большой" })
  }
  return { title, source }
}
