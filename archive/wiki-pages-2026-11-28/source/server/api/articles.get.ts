const sortColumns = {
  title: "title",
  created: "COALESCE(created, 0)",
  edited: "COALESCE(edited, 0)",
  views: "COALESCE(views, 0)",
}

export default defineEventHandler(async (event) => {
  const query = getQuery(event)
  const requested = String(query.sort || "")
  const sort = requested in sortColumns ? requested as keyof typeof sortColumns : "created"
  const dir = String(query.dir || "")
  const descending = dir === "desc" || (dir !== "asc" && sort !== "title")
  const direction = descending ? "DESC" : "ASC"
  const order = sort === "title"
    ? `title ${direction}, id ASC`
    : `${sortColumns[sort]} ${direction}, title ASC, id ASC`

  const pool = usePool()
  const result = await pool.query(
    `SELECT id, group_id, title, views, created, edited
     FROM articles
     ORDER BY ${order}`,
  )
  return result.rows
})
