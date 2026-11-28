<script setup lang="ts">
type ArticleSummary = {
  id: number
  title: string
}

const route = useRoute()
const title = computed(() => String(route.query.title || "").replace(/\s+/g, " ").trim())

const { data, pending, error } = await useFetch<ArticleSummary[]>("/api/articles")

function sameTitle(value: string) {
  return value.replace(/\s+/g, " ").trim() === title.value
}

const match = computed(() => (data.value || []).find((article) => sameTitle(article.title)))

watch(match, (article) => {
  if (article) navigateTo(`/articles/${article.id}`, { replace: true })
}, { immediate: true })
</script>

<template>
  <main class="shell">
    <NuxtLink class="back" to="/">← Все страницы</NuxtLink>
    <p v-if="!title" class="status">Не указано название статьи.</p>
    <p v-else-if="pending" class="status">Поиск статьи…</p>
    <p v-else-if="error" class="status">Не удалось загрузить список статей.</p>
    <p v-else-if="!match" class="status">Статья «{{ title }}» не найдена.</p>
    <p v-else class="status">Открываю «{{ title }}»…</p>
  </main>
</template>
