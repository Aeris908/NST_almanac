import type { RouterConfig } from "@nuxt/schema"

export default <RouterConfig>{
  scrollBehavior(to, from, savedPosition) {
    if (to.path === "/" && from.path.startsWith("/articles/")) return false
    const nuxtApp = useNuxtApp()
    const router = useRouter()
    return new Promise((resolve) => {
      nuxtApp.hooks.hookOnce("page:loading:end", () => {
        if (router.currentRoute.value.fullPath !== to.fullPath) {
          resolve(false)
          return
        }
        resolve(savedPosition || { left: 0, top: 0 })
      })
    })
  },
}
