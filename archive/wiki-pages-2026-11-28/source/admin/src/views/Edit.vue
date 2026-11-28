<script setup lang="ts">
import { computed, ref, watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import RichText from "../components/RichText.vue"
import { api, type ArticleDraft } from "../api"
import { session } from "../session"

const route = useRoute()
const router = useRouter()
const title = ref("")
const source = ref("")
const editorSystem = ref(0)
const error = ref("")
const notice = ref("")
const pending = ref(true)
const saving = ref(false)

const isNew = computed(() => route.path === "/articles/new")
const rich = computed(() => isNew.value || editorSystem.value === 1)
const canWrite = computed(() => isNew.value ? Boolean(session.user?.canCreate) : Boolean(session.user?.canEdit))
const siteUrl = computed(() => {
  if (isNew.value) return ""
  const host = window.location.hostname
  const origin = host === "127.0.0.1" || host === "localhost" ? "http://127.0.0.1:3000" : window.location.origin
  return `${origin}/articles/${route.params.id}`
})

async function load() {
  error.value = ""
  if (isNew.value) {
    title.value = ""
    source.value = ""
    editorSystem.value = 1
    pending.value = false
    return
  }
  pending.value = true
  notice.value = ""
  try {
    const article = await api<ArticleDraft>(`/api/admin/articles/${route.params.id}`)
    title.value = article.title
    source.value = article.source
    editorSystem.value = Number(article.editorSystem) || 0
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось открыть статью"
  } finally {
    pending.value = false
  }
}

watch(() => route.fullPath, () => load(), { immediate: true })

async function save() {
  notice.value = ""
  error.value = ""
  saving.value = true
  try {
    const body = JSON.stringify({ title: title.value, source: source.value })
    if (isNew.value) {
      const created = await api<{ id: number }>("/api/admin/articles", { method: "POST", body })
      await router.push(`/articles/${created.id}`)
      notice.value = "Статья создана"
      return
    }
    await api(`/api/admin/articles/${route.params.id}`, { method: "PATCH", body })
    notice.value = "Сохранено"
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось сохранить"
  } finally {
    saving.value = false
  }
}

async function remove() {
  if (!window.confirm("Удалить статью из базы? Это нельзя отменить.")) return
  error.value = ""
  try {
    await api(`/api/admin/articles/${route.params.id}`, { method: "DELETE" })
    router.push("/articles")
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось удалить"
  }
}
</script>

<template>
  <main class="shell editor">
    <p class="back"><RouterLink to="/articles">← Все статьи</RouterLink></p>
    <h1 v-if="isNew">Новая статья</h1>
    <p v-if="pending" class="status">Загрузка…</p>
    <p v-else-if="isNew && !session.user?.canCreate" class="status">Нет права создавать статьи.</p>
    <form v-else class="card form" @submit.prevent="save">
      <label>
        Название
        <input v-model="title" :readonly="!canWrite" required>
      </label>
      <div v-if="rich" class="field">
        <span>Текст</span>
        <RichText :key="String(route.params.id || 'new')" v-model="source" :editable="canWrite" />
      </div>
      <label v-else>
        Текст
        <textarea v-model="source" :readonly="!canWrite" spellcheck="false"></textarea>
      </label>
      <p v-if="error" class="status">{{ error }}</p>
      <p v-if="notice" class="notice">{{ notice }}</p>
      <div class="actions">
        <button v-if="canWrite" type="submit" :disabled="saving">
          {{ saving ? "Сохранение…" : (isNew ? "Создать" : "Сохранить") }}
        </button>
        <button v-if="!isNew && session.user?.canDelete" type="button" class="danger" @click="remove">Удалить</button>
        <a v-if="siteUrl" class="text-link" :href="siteUrl" target="_blank" rel="noopener noreferrer">Открыть на сайте</a>
      </div>
    </form>
  </main>
</template>
