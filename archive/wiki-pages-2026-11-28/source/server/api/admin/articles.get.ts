export default defineEventHandler(async (event) => {
  await requireUser(event)
  const result = await usePool().query(
    `SELECT id, title, views, created, edited
     FROM articles
     ORDER BY created DESC NULLS LAST, id DESC`,
  )
  return result.rows
})
