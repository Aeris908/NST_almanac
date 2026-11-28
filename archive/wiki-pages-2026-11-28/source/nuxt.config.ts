export default defineNuxtConfig({
  ssr: false,
  devtools: { enabled: false },
  css: ["~/assets/main.css"],
  runtimeConfig: {
    databaseUrl: process.env.DATABASE_URL || "",
    vkServiceToken: process.env.VK_SERVICE_TOKEN || "",
    adminUsername: process.env.ADMIN_USERNAME || "admin",
    adminPassword: process.env.ADMIN_PASSWORD || "",
    webshieldAccessKeyId: process.env.WEBSHIELD_ACCESS_KEY_ID || "",
    webshieldSecretAccessKey: process.env.WEBSHIELD_SECRET_ACCESS_KEY || "",
    webshieldBucket: process.env.WEBSHIELD_BUCKET || "",
  },
})
