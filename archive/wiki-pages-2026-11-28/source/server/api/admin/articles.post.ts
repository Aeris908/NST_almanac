export default defineEventHandler(async (event) => {
  const user = await requireUser(event)
  requireCreate(user)
  await ensureArticleSchema()
  const { title, source } = readArticleText(await readBody(event))
  const now = Math.floor(Date.now() / 1000)

  const pool = usePool()
  const client = await pool.connect()
  try {
    await client.query("BEGIN")
    const group = await client.query(
      "SELECT group_id FROM articles WHERE group_id IS NOT NULL ORDER BY id LIMIT 1",
    )
    const groupId = group.rows[0]?.group_id ?? 66162180
    const idResult = await client.query(`SELECT nextval('site_article_id_seq') AS id`)
    const id = idResult.rows[0].id
    const inserted = await client.query(
      `INSERT INTO articles (id, group_id, title, source, views, created, edited, editor_system)
       VALUES ($1, $2, $3, $4, 0, $5, $5, 1)
       RETURNING id, title, source, views, created, edited, editor_system AS "editorSystem"`,
      [id, groupId, title, source, now],
    )
    await client.query(
      `INSERT INTO article_history (article_id, length, edited_at, editor_name)
       VALUES ($1, $2, $3, $4)`,
      [id, source.length, now, user.username],
    )
    await client.query("COMMIT")
    return inserted.rows[0]
  } catch (error) {
    await client.query("ROLLBACK")
    throw error
  } finally {
    client.release()
  }
})
