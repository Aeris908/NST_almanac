export default defineEventHandler(async (event) => {
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id статьи" })
  }

  await ensureArticleSchema()
  const pool = usePool()
  const result = await pool.query(
    `SELECT id, group_id, title, source, view_url, views, created, edited,
            creator_id, editor_id, editor_system AS "editorSystem"
     FROM articles
     WHERE id = $1`,
    [id],
  )
  const article = result.rows[0]
  if (!article) {
    throw createError({ statusCode: 404, statusMessage: "Статья не найдена" })
  }
  const source = article.source || ""
  const [photos, videos] = await Promise.all([
    resolvePhotoUrls(source),
    resolveVideoEmbeds(source),
  ])
  return { ...article, photos, videos }
})
