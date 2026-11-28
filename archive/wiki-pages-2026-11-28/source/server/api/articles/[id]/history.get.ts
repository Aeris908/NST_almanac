export default defineEventHandler(async (event) => {
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id статьи" })
  }

  const pool = usePool()
  const result = await pool.query(
    `SELECT length, edited_at, editor_id, editor_name
     FROM article_history
     WHERE article_id = $1
     ORDER BY edited_at DESC, id DESC`,
    [id],
  )
  return result.rows
})
