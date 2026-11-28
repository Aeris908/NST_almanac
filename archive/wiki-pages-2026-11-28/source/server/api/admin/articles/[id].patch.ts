export default defineEventHandler(async (event) => {
  const user = await requireUser(event)
  requireEdit(user)
  const id = articleId(event)
  const body = await readBody(event)
  const title = String(body?.title || "").trim()
  const source = body?.source
  if (!title || title.length > 500) {
    throw createError({ statusCode: 400, statusMessage: "Укажите название не длиннее 500 символов" })
  }
  if (typeof source !== "string" || source.length > 2_000_000) {
    throw createError({ statusCode: 400, statusMessage: "Текст статьи пустой или слишком большой" })
  }

  const pool = usePool()
  const client = await pool.connect()
  try {
    await client.query("BEGIN")
    const updated = await client.query(
      `UPDATE articles
       SET title = $2, source = $3, edited = $4
       WHERE id = $1
       RETURNING id, title, edited`,
      [id, title, source, Math.floor(Date.now() / 1000)],
    )
    if (!updated.rows[0]) {
      throw createError({ statusCode: 404, statusMessage: "Статья не найдена" })
    }
    await client.query(
      `INSERT INTO article_history (article_id, length, edited_at, editor_name)
       VALUES ($1, $2, $3, $4)`,
      [id, source.length, updated.rows[0].edited, user.username],
    )
    await client.query("COMMIT")
    return updated.rows[0]
  } catch (error) {
    await client.query("ROLLBACK")
    throw error
  } finally {
    client.release()
  }
})

function articleId(event: Parameters<typeof getRouterParam>[0]) {
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id статьи" })
  }
  return id
}
