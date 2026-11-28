export default defineEventHandler(async (event) => {
  const user = await requireUser(event)
  requireAdmin(user)
  const result = await usePool().query(
    `SELECT id, username, is_admin, can_edit, can_delete, can_create, created_at
     FROM users
     ORDER BY is_admin DESC, lower(username)`,
  )
  return result.rows.map((row) => ({
    id: Number(row.id),
    username: row.username,
    isAdmin: Boolean(row.is_admin),
    canEdit: Boolean(row.is_admin || row.can_edit),
    canDelete: Boolean(row.is_admin || row.can_delete),
    canCreate: Boolean(row.is_admin || row.can_create),
    createdAt: row.created_at,
  }))
})
