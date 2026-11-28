import { createHash, randomBytes, scrypt, timingSafeEqual } from "node:crypto"
import { promisify } from "node:util"
import type { H3Event } from "h3"

const scryptAsync = promisify(scrypt)
const cookieName = "wiki_session"
const sessionDays = 14

export type AuthUser = {
  id: number
  username: string
  isAdmin: boolean
  canEdit: boolean
  canDelete: boolean
  canCreate: boolean
}

let ready: Promise<void> | null = null

function mapUser(row: {
  id: number | string
  username: string
  is_admin: boolean
  can_edit: boolean
  can_delete: boolean
  can_create: boolean
}): AuthUser {
  const isAdmin = Boolean(row.is_admin)
  return {
    id: Number(row.id),
    username: row.username,
    isAdmin,
    canEdit: isAdmin || Boolean(row.can_edit),
    canDelete: isAdmin || Boolean(row.can_delete),
    canCreate: isAdmin || Boolean(row.can_create),
  }
}

async function hashPassword(password: string) {
  const salt = randomBytes(16).toString("hex")
  const hash = await scryptAsync(password, salt, 32) as Buffer
  return `scrypt$${salt}$${hash.toString("hex")}`
}

async function verifyPassword(password: string, stored: string) {
  const [algo, salt, hex] = stored.split("$")
  if (algo !== "scrypt" || !salt || !hex) return false
  const hash = await scryptAsync(password, salt, 32) as Buffer
  const expected = Buffer.from(hex, "hex")
  if (hash.length !== expected.length) return false
  return timingSafeEqual(hash, expected)
}

function tokenHash(token: string) {
  return createHash("sha256").update(token).digest("hex")
}

export function prepareAuth() {
  ready ||= (async () => {
    const pool = usePool()
    await pool.query(`
      CREATE TABLE IF NOT EXISTS users (
        id bigserial PRIMARY KEY,
        username text NOT NULL,
        password_hash text NOT NULL,
        is_admin boolean NOT NULL DEFAULT false,
        can_edit boolean NOT NULL DEFAULT false,
        can_delete boolean NOT NULL DEFAULT false,
        can_create boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now()
      )
    `)
    await pool.query(`ALTER TABLE users ADD COLUMN IF NOT EXISTS can_create boolean NOT NULL DEFAULT false`)
    await ensureArticleSchema()
    await pool.query(`
      CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_idx
      ON users (lower(username))
    `)
    await pool.query(`
      CREATE TABLE IF NOT EXISTS sessions (
        token_hash text PRIMARY KEY,
        user_id bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at timestamptz NOT NULL
      )
    `)
    await pool.query("DELETE FROM sessions WHERE expires_at <= now()")

    const config = useRuntimeConfig()
    const username = String(config.adminUsername || "admin").trim()
    const password = String(config.adminPassword || "")
    if (!username || !password) return
    const passwordHash = await hashPassword(password)
    await pool.query(
      `INSERT INTO users (username, password_hash, is_admin, can_edit, can_delete)
       SELECT $1, $2, true, true, true
       WHERE NOT EXISTS (SELECT 1 FROM users WHERE is_admin)`,
      [username, passwordHash],
    )
  })()
  return ready
}

export function readUsername(value: unknown) {
  const username = String(value || "").trim()
  if (!/^[\p{L}\p{N}_-]{3,32}$/u.test(username)) {
    throw createError({ statusCode: 400, statusMessage: "Логин: 3–32 символа, буквы, цифры, _ и -" })
  }
  return username
}

export function readPassword(value: unknown) {
  const password = String(value || "")
  if (password.length < 8 || password.length > 200) {
    throw createError({ statusCode: 400, statusMessage: "Пароль должен быть не короче 8 символов" })
  }
  return password
}

async function startSession(event: H3Event, userId: number) {
  const token = randomBytes(32).toString("hex")
  await usePool().query(
    `INSERT INTO sessions (token_hash, user_id, expires_at)
     VALUES ($1, $2, now() + ($3 * interval '1 day'))`,
    [tokenHash(token), userId, sessionDays],
  )
  setCookie(event, cookieName, token, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24 * sessionDays,
  })
}

async function userById(id: number) {
  const result = await usePool().query(
    "SELECT id, username, is_admin, can_edit, can_delete, can_create FROM users WHERE id = $1",
    [id],
  )
  return result.rows[0] ? mapUser(result.rows[0]) : null
}

export async function registerUser(event: H3Event, username: string, password: string) {
  await prepareAuth()
  const passwordHash = await hashPassword(password)
  try {
    const result = await usePool().query(
      `INSERT INTO users (username, password_hash)
       VALUES ($1, $2)
       RETURNING id`,
      [username, passwordHash],
    )
    await startSession(event, Number(result.rows[0].id))
    return userById(Number(result.rows[0].id))
  } catch (error) {
    if (typeof error === "object" && error && "code" in error && error.code === "23505") {
      throw createError({ statusCode: 409, statusMessage: "Такой логин уже занят" })
    }
    throw error
  }
}

export async function loginUser(event: H3Event, username: string, password: string) {
  await prepareAuth()
  const result = await usePool().query(
    "SELECT id, password_hash FROM users WHERE lower(username) = lower($1)",
    [username],
  )
  const row = result.rows[0]
  const matches = row ? await verifyPassword(password, row.password_hash) : false
  if (!row || !matches) {
    throw createError({ statusCode: 401, statusMessage: "Неверный логин или пароль" })
  }
  await startSession(event, Number(row.id))
  return userById(Number(row.id))
}

export async function logoutUser(event: H3Event) {
  await prepareAuth()
  const token = getCookie(event, cookieName)
  if (token) {
    await usePool().query("DELETE FROM sessions WHERE token_hash = $1", [tokenHash(token)])
  }
  deleteCookie(event, cookieName, { path: "/" })
}

export async function currentUser(event: H3Event) {
  await prepareAuth()
  const token = getCookie(event, cookieName)
  if (!token) return null
  const result = await usePool().query(
    `SELECT u.id, u.username, u.is_admin, u.can_edit, u.can_delete, u.can_create
     FROM sessions s
     JOIN users u ON u.id = s.user_id
     WHERE s.token_hash = $1 AND s.expires_at > now()`,
    [tokenHash(token)],
  )
  return result.rows[0] ? mapUser(result.rows[0]) : null
}

export async function requireUser(event: H3Event) {
  const user = await currentUser(event)
  if (!user) throw createError({ statusCode: 401, statusMessage: "Нужно войти" })
  return user
}

export function requireEdit(user: AuthUser) {
  if (!user.canEdit) throw createError({ statusCode: 403, statusMessage: "Нет права редактировать статьи" })
}

export function requireCreate(user: AuthUser) {
  if (!user.canCreate) throw createError({ statusCode: 403, statusMessage: "Нет права создавать статьи" })
}

export function requireDelete(user: AuthUser) {
  if (!user.canDelete) throw createError({ statusCode: 403, statusMessage: "Нет права удалять статьи" })
}

export function requireAdmin(user: AuthUser) {
  if (!user.isAdmin) throw createError({ statusCode: 403, statusMessage: "Это может делать только главный пользователь" })
}
