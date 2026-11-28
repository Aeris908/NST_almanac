import { spawn } from "node:child_process"
import { mkdtempSync, readFileSync, rmSync } from "node:fs"
import { tmpdir, homedir } from "node:os"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..")
const npm = process.platform === "win32" ? "npm.cmd" : "npm"

function readEnv(path) {
  const values = new Map()
  for (const line of readFileSync(path, "utf8").split(/\r?\n/)) {
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith("#")) continue
    const index = trimmed.indexOf("=")
    if (index <= 0) continue
    values.set(trimmed.slice(0, index), trimmed.slice(index + 1).trim().replace(/^"|"$/g, ""))
  }
  return values
}

function expandHome(path) {
  if (path === "~") return homedir()
  if (path.startsWith("~/") || path.startsWith("~\\")) return join(homedir(), path.slice(2))
  return path
}

function run(command, args, { cwd, env, input, ok } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd,
      env,
      windowsHide: true,
      stdio: [input == null ? "inherit" : "pipe", "inherit", "inherit"],
    })
    if (input != null) {
      child.stdin.write(input)
      child.stdin.end()
    }
    child.on("error", reject)
    child.on("exit", (code) => {
      if (ok ? ok(code) : code === 0) resolve(code ?? 0)
      else reject(new Error(`${command} завершился с кодом ${code}`))
    })
  })
}

const env = readEnv(join(root, ".env"))
const host = env.get("DEPLOY_HOST")
const user = env.get("DEPLOY_USER")
const key = expandHome(env.get("DEPLOY_SSH_KEY") || "")
const site = env.get("DEPLOY_URL") || ""
if (!host || !user || !key) {
  console.error("В .env нужны DEPLOY_HOST, DEPLOY_USER и DEPLOY_SSH_KEY")
  process.exit(1)
}

const sshArgs = ["-i", key, "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new"]
const buildDir = mkdtempSync(join(tmpdir(), "wiki-deploy-"))
const appArchive = join(tmpdir(), "wiki-app.tgz")
const adminArchive = join(tmpdir(), "wiki-admin.tgz")

try {
  console.log("Собираю сайт и админку…")
  await run("robocopy", [
    root,
    buildDir,
    "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP",
    "/XD", "node_modules", ".nuxt", ".output", ".git", "legacy-site",
    "/XF", "*.har", "data.json", "dataFull.json", "server.ps1", ".env",
  ], { ok: (code) => code < 8 })
  await run("cmd", ["/c", "mklink", "/J", join(buildDir, "node_modules"), join(root, "node_modules")])
  await run(npm, ["run", "build"], { cwd: buildDir })
  await run(npm, ["exec", "--", "vite", "build", "--config", "admin/vite.config.ts"], {
    cwd: buildDir,
    env: { ...process.env, ADMIN_BASE: "/admin/" },
  })
  await run("tar", ["-czf", appArchive, "-C", join(buildDir, ".output"), "."])
  await run("tar", ["-czf", adminArchive, "-C", join(buildDir, "admin", "dist"), "."])

  console.log(`Загружаю на ${user}@${host}…`)
  await run("scp", [...sshArgs, appArchive, adminArchive, `${user}@${host}:/tmp/`])
  const remote = `
set -euo pipefail
cp /opt/wiki-pages/app/.env /tmp/wiki.env.keep
chmod 600 /tmp/wiki.env.keep
rm -rf /opt/wiki-pages/app /opt/wiki-pages/admin
mkdir -p /opt/wiki-pages/app /opt/wiki-pages/admin
tar -xzf /tmp/wiki-app.tgz -C /opt/wiki-pages/app
tar -xzf /tmp/wiki-admin.tgz -C /opt/wiki-pages/admin
cp /tmp/wiki.env.keep /opt/wiki-pages/app/.env
chmod 600 /opt/wiki-pages/app/.env
rm -f /tmp/wiki-app.tgz /tmp/wiki-admin.tgz /tmp/wiki.env.keep
sudo -n systemctl restart wiki-pages
sleep 1
sudo -n systemctl is-active wiki-pages
`
  await run("ssh", ["-T", ...sshArgs, `${user}@${host}`, "bash -s"], { input: remote })
  if (site) {
    const response = await fetch(site)
    if (!response.ok) throw new Error(`${site} ответил ${response.status}`)
    console.log(`${site} отвечает ${response.status}`)
  }
  console.log("Деплой завершён")
} finally {
  rmSync(buildDir, { recursive: true, force: true })
  rmSync(appArchive, { force: true })
  rmSync(adminArchive, { force: true })
}
