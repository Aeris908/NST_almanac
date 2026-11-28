import { createRouter, createWebHistory } from "vue-router"
import Articles from "./views/Articles.vue"
import Edit from "./views/Edit.vue"
import Login from "./views/Login.vue"
import Register from "./views/Register.vue"
import Users from "./views/Users.vue"
import { session } from "./session"

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: "/", component: Login, meta: { guest: true } },
    { path: "/login", redirect: "/" },
    { path: "/register", component: Register, meta: { guest: true } },
    { path: "/articles", component: Articles },
    { path: "/articles/new", component: Edit },
    { path: "/articles/:id", component: Edit },
    { path: "/users", component: Users, meta: { admin: true } },
  ],
})

router.beforeEach((to) => {
  if (!session.ready) return true
  if (!session.user && !to.meta.guest) return "/"
  if (session.user && to.meta.guest) return "/articles"
  if (to.meta.admin && !session.user?.isAdmin) return "/articles"
  return true
})

export default router
