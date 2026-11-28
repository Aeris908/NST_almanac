import pg from "pg"

const globalPool = globalThis as unknown as { wikiPool?: pg.Pool }

export function usePool() {
  if (!globalPool.wikiPool) {
    const config = useRuntimeConfig()
    globalPool.wikiPool = new pg.Pool({ connectionString: config.databaseUrl })
  }
  return globalPool.wikiPool
}
