export default defineEventHandler(async (event) => {
  const actor = await requireUser(event)
  requireAdmin(actor)
  const id = getRouterParam(event, "id")
  if (!id || !/^\d+$/.test(id)) {
    throw createError({ statusCode: 400, statusMessage: "Некорректный id пользователя" })
  }
  const body = await readBody(event)
  if (typeof body?.canEdit !== "boolean" || typeof body?.canDelete !== "boolean" || typeof body?.canCreate !== "boolean") {
    throw createError({ statusCode: 400, statusMessage: "Укажите права canEdit, canDelete и canCreate" })
  }

  const result = await usePool().query(
    `UPDATE users
     SET can_edit = $2, can_delete = $3, can_create = $4
     WHERE id = $1 AND is_admin = false
     RETURNING id, username, is_admin, can_edit, can_delete, can_create`,
    [id, body.canEdit, body.canDelete, body.canCreate],
  )
  const row = result.rows[0]
  if (!row) {
    throw createError({ statusCode: 404, statusMessage: "Пользователь не найден или это главный пользователь" })
  }
  return {
    id: Number(row.id),
    username: row.username,
    isAdmin: false,
    canEdit: Boolean(row.can_edit),
    canDelete: Boolean(row.can_delete),
    canCreate: Boolean(row.can_create),
  }
})
