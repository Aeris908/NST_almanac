export type User = {
  id: number
  username: string
  isAdmin: boolean
  canEdit: boolean
  canDelete: boolean
  canCreate: boolean
}

export type ArticleSummary = {
  id: number
  title: string
  views: number
  created: number | null
  edited: number | null
}

export type ArticleDraft = ArticleSummary & {
  source: string
  editorSystem: number
}

type ErrorBody = { statusMessage?: string, message?: string }

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  })
  const data = await response.json().catch(() => ({})) as T & ErrorBody
  if (!response.ok) {
    throw new Error(data.statusMessage || data.message || "Ошибка запроса")
  }
  return data
}
