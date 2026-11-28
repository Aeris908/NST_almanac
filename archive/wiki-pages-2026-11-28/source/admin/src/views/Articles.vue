<script setup lang="ts">
import { computed, onMounted, ref } from "vue"
import { api, type ArticleSummary } from "../api"
import { session } from "../session"

const articles = ref<ArticleSummary[]>([])
const search = ref("")
const error = ref("")
const pending = ref(true)

const visible = computed(() => {
  const needle = search.value.trim().toLowerCase()
  if (!needle) return articles.value
  return articles.value.filter((article) => `${article.title} ${article.id}`.toLowerCase().includes(needle))
})

function formatDate(unix: number | null) {
  if (!unix) return "—"
  return new Date(unix * 1000).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
  })
}

onMounted(async () => {
  try {
    articles.value = await api<ArticleSummary[]>("/api/admin/articles")
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось загрузить статьи"
  } finally {
    pending.value = false
  }
})
</script>

<template>
  <main class="shell">
    <div class="title-row">
      <h1>Статьи</h1>
      <RouterLink v-if="session.user?.canCreate" class="button" to="/articles/new">Создать статью</RouterLink>
    </div>
    <p v-if="session.user && !session.user.canEdit && !session.user.canDelete && !session.user.canCreate" class="lead">
      Права на создание, изменение и удаление ещё не выданы.
    </p>
    <input v-model="search" class="search" type="search" placeholder="Найти статью" autocomplete="off">
    <p v-if="pending" class="status">Загрузка…</p>
    <p v-else-if="error" class="status">{{ error }}</p>
    <ul v-else class="list">
      <li v-for="article in visible" :key="article.id">
        <RouterLink class="item" :to="`/articles/${article.id}`">
          <span class="item-title">{{ article.title || "Без названия" }}</span>
          <span class="item-meta">{{ article.id }} · создана {{ formatDate(article.created) }}</span>
        </RouterLink>
      </li>
    </ul>
    <p v-if="!pending && !error && !visible.length" class="status">Ничего не найдено.</p>
  </main>
</template>
