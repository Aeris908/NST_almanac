<script setup lang="ts">
import { watch } from "vue"
import { useRouter } from "vue-router"
import { logout, session } from "./session"

const router = useRouter()

watch(() => [session.ready, session.user] as const, () => {
  if (!session.ready) return
  const route = router.currentRoute.value
  if (session.user && route.meta.guest) router.replace("/articles")
  if (!session.user && !route.meta.guest) router.replace("/")
})

async function exit() {
  await logout()
  router.push("/")
}
</script>

<template>
  <header v-if="session.user" class="top">
    <div class="top-row">
      <p class="eyebrow">NST Wiki</p>
      <nav>
        <RouterLink to="/articles">Статьи</RouterLink>
        <RouterLink v-if="session.user.isAdmin" to="/users">Пользователи</RouterLink>
        <button type="button" class="link" @click="exit">Выйти</button>
      </nav>
    </div>
    <p class="who">{{ session.user.username }}</p>
  </header>
  <RouterView />
</template>
