export default defineEventHandler(async (event) => {
  const user = await requireUser(event)
  requireDelete(user)
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id статьи" })
  }
  const result = await usePool().query("DELETE FROM articles WHERE id = $1", [id])
  if (!result.rowCount) throw createError({ statusCode: 404, statusMessage: "Статья не найдена" })
  return { ok: true }
})
