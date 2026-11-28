const imageTypes: Record<string, string> = {
  "image/jpeg": "jpg",
  "image/png": "png",
  "image/gif": "gif",
  "image/webp": "webp",
}
const maxBytes = 8 * 1024 * 1024

export default defineEventHandler(async (event) => {
  const user = await requireUser(event)
  if (!user.canEdit && !user.canCreate) {
    throw createError({ statusCode: 403, statusMessage: "Нет права добавлять картинки" })
  }

  const parts = await readMultipartFormData(event)
  const file = parts?.find((part) => part.name === "file" && part.data?.length)
  if (!file) throw createError({ statusCode: 400, statusMessage: "Файл не передан" })
  if (file.data.length > maxBytes) {
    throw createError({ statusCode: 400, statusMessage: "Картинка больше 8 МБ" })
  }

  const contentType = imageContentType(file.type, file.data)
  const extension = imageTypes[contentType]
  if (!extension) throw createError({ statusCode: 400, statusMessage: "Нужна картинка JPEG, PNG, GIF или WebP" })

  const url = await uploadWikiImage(file.data, contentType, extension)
  return { url }
})

function imageContentType(declared: string | undefined, data: Buffer) {
  const normalized = String(declared || "").split(";")[0].trim().toLowerCase()
  if (imageTypes[normalized]) return normalized
  if (data.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))) return "image/png"
  if (data[0] === 0xff && data[1] === 0xd8 && data[2] === 0xff) return "image/jpeg"
  if (data.subarray(0, 6).toString("ascii") === "GIF87a" || data.subarray(0, 6).toString("ascii") === "GIF89a") return "image/gif"
  if (data.subarray(0, 4).toString("ascii") === "RIFF" && data.subarray(8, 12).toString("ascii") === "WEBP") return "image/webp"
  return ""
}
