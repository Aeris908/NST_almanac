type VkOembed = { html?: string }
type VkResponse = { response?: VkOembed, error?: { error_code?: number, error_msg?: string } }

const playerPattern = /\[\[video(-?\d+_\d+)\|[^\]]*player/gi
const allowedHost = /(^|\.)((?:youtube|youtube-nocookie|vk|vkvideo)\.com|vk\.ru)$/i

function videoIds(source: string) {
  return [...new Set([...source.matchAll(playerPattern)].map((match) => match[1]))]
}

function embedSrc(html: string) {
  const raw = html.match(/<iframe\b[^>]*\ssrc=["']([^"']+)["']/i)?.[1] || ""
  if (!raw) return ""
  try {
    const url = new URL(raw)
    if (url.protocol !== "https:" || !allowedHost.test(url.hostname)) return ""
    return url.toString()
  } catch {
    return ""
  }
}

async function requestEmbed(id: string, token: string) {
  const body = new FormData()
  body.set("url", `https://vk.ru/video${id}`)
  body.set("v", "5.131")
  const response = await fetch("https://api.vk.ru/method/video.getOembed", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body,
  })
  const json = await response.json() as VkResponse
  if (json.error) {
    if (json.error.error_code === 104 || json.error.error_code === 204) return null
    console.error(`video.getOembed: ${json.error.error_code} ${json.error.error_msg}`)
    return undefined
  }
  const src = embedSrc(json.response?.html || "")
  return src || null
}

export async function resolveVideoEmbeds(source: string) {
  const ids = videoIds(source)
  const videos: Record<string, string> = {}
  if (!ids.length) return videos

  const token = useRuntimeConfig().vkServiceToken || process.env.VK_SERVICE_TOKEN || ""
  if (!token) return videos

  const pool = usePool()
  await pool.query(`
    CREATE TABLE IF NOT EXISTS video_embeds (
      video_id text PRIMARY KEY,
      src text,
      unavailable boolean NOT NULL DEFAULT false
    )
  `)
  const cached = await pool.query(
    "SELECT video_id, src FROM video_embeds WHERE video_id = ANY($1::text[])",
    [ids],
  )
  const saved = new Set<string>()
  for (const row of cached.rows) {
    if (!row.src) continue
    saved.add(row.video_id)
    videos[row.video_id] = row.src
  }

  for (const id of ids) {
    if (saved.has(id)) continue
    const src = await requestEmbed(id, token)
    if (src === undefined) continue
    await pool.query(
      `INSERT INTO video_embeds (video_id, src, unavailable)
       VALUES ($1, $2, $3)
       ON CONFLICT (video_id) DO UPDATE
       SET src = EXCLUDED.src, unavailable = EXCLUDED.unavailable`,
      [id, src, src === null],
    )
    if (src) videos[id] = src
  }
  return videos
}
