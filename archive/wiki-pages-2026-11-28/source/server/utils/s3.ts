import { randomUUID } from "node:crypto"
import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3"

const endpoint = "https://s3.webshield.pro"
let client: S3Client | null = null

function storageSettings() {
  const config = useRuntimeConfig()
  const bucket = String(config.webshieldBucket || "").trim()
  const accessKeyId = String(config.webshieldAccessKeyId || "")
  const secretAccessKey = String(config.webshieldSecretAccessKey || "")
  if (!bucket || !accessKeyId || !secretAccessKey) {
    throw createError({ statusCode: 500, statusMessage: "Хранилище картинок не настроено" })
  }
  return { bucket, accessKeyId, secretAccessKey }
}

function s3() {
  if (client) return client
  const { accessKeyId, secretAccessKey } = storageSettings()
  client = new S3Client({
    endpoint,
    region: "ru-1",
    forcePathStyle: true,
    credentials: { accessKeyId, secretAccessKey },
  })
  return client
}

export async function uploadWikiImage(body: Buffer, contentType: string, extension: string) {
  const { bucket } = storageSettings()
  const key = `wiki/${randomUUID()}.${extension}`
  await s3().send(new PutObjectCommand({
    Bucket: bucket,
    Key: key,
    Body: body,
    ContentType: contentType,
  }))
  const encodedKey = key.split("/").map((part) => encodeURIComponent(part)).join("/")
  return `${endpoint}/${encodeURIComponent(bucket)}/${encodedKey}`
}
