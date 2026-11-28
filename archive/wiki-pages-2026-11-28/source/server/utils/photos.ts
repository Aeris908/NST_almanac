type VkSize = { url?: string, width?: number, height?: number }
type VkPhoto = { id: number, owner_id: number, sizes?: VkSize[] }
type VkResponse = { response?: VkPhoto[], error?: { error_code?: number, error_msg?: string } }

const photoIdPattern = /\[\[photo(-?\d+_\d+)/g

function photoIds(source: string) {
  return [...new Set([...source.matchAll(photoIdPattern)].map((match) => match[1]))]
}

function largestUrl(sizes: VkSize[] = []) {
  const ready = sizes.filter((size) => size.url && size.width && size.height)
  if (!ready.length) return sizes.find((size) => size.url)?.url || ""
  ready.sort((left, right) => (right.width! * right.height!) - (left.width! * left.height!))
  return ready[0].url || ""
}

async function requestPhotos(ids: string[], token: string): Promise<Map<string, string | null>> {
  const found = new Map<string, string | null>()
  if (!ids.length) return found

  const body = new FormData()
  body.set("photos", ids.join(","))
  body.set("photo_sizes", "1")
  body.set("v", "5.131")
  const response = await fetch("https://api.vk.ru/method/photos.getById", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body,
  })
  const json = await response.json() as VkResponse
  if (json.error?.error_code === 200 && ids.length > 1) {
    const middle = Math.ceil(ids.length / 2)
    const left = await requestPhotos(ids.slice(0, middle), token)
    const right = await requestPhotos(ids.slice(middle), token)
    return new Map([...left, ...right])
  }
  if (json.error) {
    if (json.error.error_code === 200) {
      for (const id of ids) found.set(id, null)
    } else {
      console.error(`photos.getById: ${json.error.error_code} ${json.error.error_msg}`)
    }
    return found
  }

  for (const photo of json.response || []) {
    const url = largestUrl(photo.sizes)
    if (url) found.set(`${photo.owner_id}_${photo.id}`, url)
  }
  for (const id of ids) {
    if (!found.has(id)) found.set(id, null)
  }
  return found
}

export async function resolvePhotoUrls(source: string) {
  const ids = photoIds(source)
  const photos: Record<string, string> = {}
  if (!ids.length) return photos

  const token = useRuntimeConfig().vkServiceToken || process.env.VK_SERVICE_TOKEN || ""
  if (!token) return photos

  const pool = usePool()
  await pool.query(`
    CREATE TABLE IF NOT EXISTS photo_files (
      photo_id text PRIMARY KEY,
      url text,
      unavailable boolean NOT NULL DEFAULT false
    )
  `)
  const cached = await pool.query(
    "SELECT photo_id, url, unavailable FROM photo_files WHERE photo_id = ANY($1::text[])",
    [ids],
  )
  const saved = new Set<string>()
  for (const row of cached.rows) {
    if (!row.url) continue
    saved.add(row.photo_id)
    photos[row.photo_id] = row.url
  }

  const missing = ids.filter((id) => !saved.has(id))
  for (let index = 0; index < missing.length; index += 100) {
    const chunk = missing.slice(index, index + 100)
    const resolved = await requestPhotos(chunk, token)
    for (const [id, url] of resolved) {
      await pool.query(
        `INSERT INTO photo_files (photo_id, url, unavailable)
         VALUES ($1, $2, $3)
         ON CONFLICT (photo_id) DO UPDATE
         SET url = EXCLUDED.url, unavailable = EXCLUDED.unavailable`,
        [id, url, url === null],
      )
      if (url) photos[id] = url
    }
  }
  return photos
}
