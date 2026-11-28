<script setup lang="ts">
import { listPlace, rememberListPlace } from "~/utils/listScroll"

type ArticleSummary = {
  id: number
  title: string
  views: number
  created: number | null
  edited: number | null
}

type SortKey = "title" | "created" | "edited" | "views"

const sorts: { key: SortKey, label: string }[] = [
  { key: "title", label: "Имя" },
  { key: "created", label: "Создание" },
  { key: "edited", label: "Изменение" },
  { key: "views", label: "Просмотры" },
]

const route = useRoute()
const query = ref("")
const returning = listPlace()
if (returning && returning.fullPath === route.fullPath) query.value = returning.search

function sortFromQuery(value: unknown): SortKey {
  const key = String(Array.isArray(value) ? value[0] : value || "")
  if (key === "created" || key === "edited" || key === "views" || key === "title") return key
  return "created"
}

function descFromQuery(key: SortKey, value: unknown) {
  const dir = String(Array.isArray(value) ? value[0] : value || "")
  if (dir === "desc") return true
  if (dir === "asc") return false
  return key !== "title"
}

const sortKey = computed(() => sortFromQuery(route.query.sort))
const sortDesc = computed(() => descFromQuery(sortKey.value, route.query.dir))
const listQuery = computed(() => ({
  sort: sortKey.value,
  dir: sortDesc.value ? "desc" : "asc",
}))

const { data, pending, error } = await useFetch<ArticleSummary[]>("/api/articles", {
  query: listQuery,
  watch: [listQuery],
})

const articles = computed(() => data.value || [])
const visible = computed(() => {
  const needle = query.value.trim().toLowerCase()
  if (!needle) return articles.value
  return articles.value.filter((article) => `${article.title} ${article.id}`.toLowerCase().includes(needle))
})

function chooseSort(key: SortKey) {
  const nextDesc = sortKey.value === key ? !sortDesc.value : key !== "title"
  navigateTo({
    path: "/",
    query: {
      sort: key,
      dir: nextDesc ? "desc" : "asc",
    },
  }, { replace: true })
}

function dateLabel(article: ArticleSummary) {
  if (sortKey.value === "created") return `создана ${formatDate(article.created)}`
  return `изменена ${formatDate(article.edited)}`
}

function formatDate(unix: number | null) {
  if (!unix) return ""
  return new Date(unix * 1000).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    year: "numeric",
  })
}

onBeforeRouteLeave(() => {
  rememberListPlace({ fullPath: route.fullPath, y: window.scrollY, search: query.value })
})

let scrollRestored = false
watch(pending, async (isPending) => {
  if (isPending || scrollRestored) return
  const saved = listPlace()
  if (!saved || saved.fullPath !== route.fullPath || saved.y <= 0) {
    scrollRestored = true
    return
  }
  scrollRestored = true
  await nextTick()
  requestAnimationFrame(() => window.scrollTo(0, saved.y))
}, { immediate: true })

function formatViews(views: number) {
  const value = Number(views) || 0
  const mod10 = value % 10
  const mod100 = value % 100
  let word = "просмотров"
  if (mod10 === 1 && mod100 !== 11) word = "просмотр"
  else if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) word = "просмотра"
  return `${value.toLocaleString("ru-RU")} ${word}`
}
</script>

<template>
  <main class="shell">
    <p class="eyebrow">NST Wiki</p>
    <h1>Страницы</h1>
    <div class="tools">
      <input v-model="query" class="search" type="search" placeholder="Найти статью" autocomplete="off">
      <div class="sorts" role="group" aria-label="Сортировка">
        <button
          v-for="sort in sorts"
          :key="sort.key"
          class="sort"
          type="button"
          :aria-pressed="sortKey === sort.key"
          @click="chooseSort(sort.key)"
        >
          {{ sort.label }}
          <template v-if="sortKey === sort.key">{{ sortDesc ? "↓" : "↑" }}</template>
        </button>
      </div>
      <p class="count">
        <template v-if="pending">Загрузка…</template>
        <template v-else-if="query">{{ visible.length.toLocaleString("ru-RU") }} из {{ articles.length.toLocaleString("ru-RU") }}</template>
        <template v-else>{{ articles.length.toLocaleString("ru-RU") }} статей</template>
      </p>
    </div>
    <p v-if="error" class="status">Не удалось загрузить список статей.</p>
    <ul v-else class="list">
      <li v-for="(article, index) in visible" :key="article.id">
        <NuxtLink class="item" :to="`/articles/${article.id}`">
          <span class="item-num">{{ index + 1 }}</span>
          <span class="chevron" aria-hidden="true" />
          <span class="item-title">{{ article.title || "Без названия" }}</span>
          <span class="item-meta">
            {{ dateLabel(article) }}
            · {{ formatViews(article.views) }}
          </span>
        </NuxtLink>
      </li>
    </ul>
    <p v-if="!pending && !visible.length" class="status">Ничего не найдено.</p>
  </main>
</template>
