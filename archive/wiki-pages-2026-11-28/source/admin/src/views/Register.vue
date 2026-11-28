<script setup lang="ts">
import { ref } from "vue"
import { useRouter } from "vue-router"
import { register } from "../session"

const router = useRouter()
const username = ref("")
const password = ref("")
const error = ref("")
const pending = ref(false)

async function submit() {
  error.value = ""
  pending.value = true
  try {
    await register(username.value, password.value)
    router.push("/articles")
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось зарегистрироваться"
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <main class="shell narrow">
    <p class="eyebrow">Админка</p>
    <h1>Регистрация</h1>
    <p class="lead">Новый пользователь сможет открывать статьи. Править и удалять их разрешает главный пользователь.</p>
    <form class="card form" @submit.prevent="submit">
      <label>
        Логин
        <input v-model="username" autocomplete="username" required>
      </label>
      <label>
        Пароль
        <input v-model="password" type="password" autocomplete="new-password" required>
      </label>
      <p v-if="error" class="status">{{ error }}</p>
      <button type="submit" :disabled="pending">{{ pending ? "Создание…" : "Создать аккаунт" }}</button>
    </form>
    <p class="hint"><RouterLink to="/login">Уже есть аккаунт</RouterLink></p>
  </main>
</template>
