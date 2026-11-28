export default defineEventHandler(async (event) => {
  await requireUser(event)
  const id = articleId(event)
  const result = await usePool().query(
    `SELECT id, title, source, views, created, edited, editor_system AS "editorSystem"
     FROM articles WHERE id = $1`,
    [id],
  )
  const article = result.rows[0]
  if (!article) throw createError({ statusCode: 404, statusMessage: "Статья не найдена" })
  return article
})

function articleId(event: Parameters<typeof getRouterParam>[0]) {
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id статьи" })
  }
  return id
}
