import { reactive } from "vue"
import { api, type User } from "./api"

export const session = reactive({
  ready: false,
  user: null as User | null,
})

export async function refreshSession() {
  try {
    const data = await api<{ user: User | null }>("/api/auth/me")
    session.user = data.user
  } finally {
    session.ready = true
  }
}

export async function login(username: string, password: string) {
  const data = await api<{ user: User }>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  })
  session.user = data.user
  session.ready = true
}

export async function register(username: string, password: string) {
  const data = await api<{ user: User }>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  })
  session.user = data.user
  session.ready = true
}

export async function logout() {
  await api("/api/auth/logout", { method: "POST" })
  session.user = null
}
