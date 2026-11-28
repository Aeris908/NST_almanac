<script setup lang="ts">
import { listPlace } from "~/utils/listScroll"
import { renderWiki } from "~/utils/wiki"

type Article = {
  id: number
  title: string
  source: string
  editorSystem: number
  views: number
  edited: number | null
  view_url: string | null
  photos?: Record<string, string>
  videos?: Record<string, string>
}

type HistoryItem = {
  length: number | null
  edited_at: number
  editor_id: number | null
  editor_name: string | null
}

const route = useRoute()
const listBack = listPlace()?.fullPath || "/"
const articleId = computed(() => String(route.params.id))

const { data: article, pending, error } = await useFetch<Article>(
  () => `/api/articles/${articleId.value}`,
  { watch: [articleId] },
)
const { data: history, pending: historyPending } = await useFetch<HistoryItem[]>(
  () => `/api/articles/${articleId.value}/history`,
  { watch: [articleId] },
)

function withScrollableTables(source: string) {
  return source.replace(/<table\b[^>]*>[\s\S]*?<\/table>/gi, (table) => `<div class="table-scroll">${table}</div>`)
}

const html = computed(() => {
  const current = article.value
  if (!current?.source) return ""
  if (Number(current.editorSystem) === 1) return withScrollableTables(current.source)
  return renderWiki(current.source, current.photos || {}, current.videos || {})
})

function formatViews(views: number) {
  const value = Number(views) || 0
  const mod10 = value % 10
  const mod100 = value % 100
  let word = "просмотров"
  if (mod10 === 1 && mod100 !== 11) word = "просмотр"
  else if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) word = "просмотра"
  return `${value.toLocaleString("ru-RU")} ${word}`
}

function formatDate(unix: number | null) {
  if (!unix) return ""
  return new Date(unix * 1000).toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  })
}

function openLinkedArticle(event: MouseEvent) {
  const link = (event.target as HTMLElement).closest("a")
  if (!(link instanceof HTMLAnchorElement)) return
  if (link.dataset.article) {
    event.preventDefault()
    navigateTo(`/articles/${link.dataset.article}`)
    return
  }
  if (link.dataset.title) {
    event.preventDefault()
    navigateTo({ path: "/articles", query: { title: link.dataset.title } })
  }
}

useHead(() => ({ title: article.value?.title || "Статья" }))
</script>

<template>
  <main class="shell">
    <NuxtLink class="back" :to="listBack">← Все страницы</NuxtLink>
    <p v-if="pending" class="status">Загрузка…</p>
    <p v-else-if="error" class="status">Статья не найдена.</p>
    <template v-else-if="article">
      <p class="eyebrow">Статья {{ article.id }}</p>
      <h1>{{ article.title || "Без названия" }}</h1>
      <p class="meta">
        {{ formatDate(article.edited) }}
        <template v-if="article.edited"> · </template>
        {{ formatViews(article.views) }}
      </p>
      <article class="article-card">
        <p v-if="!article.source" class="empty">У статьи нет текста.</p>
        <div v-else class="wiki" :class="{ 'wiki-html': Number(article.editorSystem) === 1 }" @click="openLinkedArticle" v-html="html" />
      </article>
      <section class="history">
        <h2>История правок</h2>
        <p v-if="historyPending" class="status">Загрузка истории…</p>
        <p v-else-if="!history?.length" class="empty">История не найдена.</p>
        <ul v-else class="history-list">
          <li v-for="(item, index) in history" :key="`${item.edited_at}-${index}`">
            <span>{{ formatDate(item.edited_at) }} · {{ item.editor_name || "Неизвестный автор" }}</span>
            <span>{{ item.length ?? 0 }} симв.</span>
          </li>
        </ul>
      </section>
    </template>
  </main>
</template>
