<script setup lang="ts">
import { ref } from "vue"
import { useRouter } from "vue-router"
import { login } from "../session"

const router = useRouter()
const username = ref("")
const password = ref("")
const error = ref("")
const pending = ref(false)

async function submit() {
  error.value = ""
  pending.value = true
  try {
    await login(username.value, password.value)
    router.push("/articles")
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось войти"
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <main class="shell narrow">
    <p class="eyebrow">Админка</p>
    <h1>Вход</h1>
    <form class="card form" @submit.prevent="submit">
      <label>
        Логин
        <input v-model="username" autocomplete="username" required>
      </label>
      <label>
        Пароль
        <input v-model="password" type="password" autocomplete="current-password" required>
      </label>
      <p v-if="error" class="status">{{ error }}</p>
      <button type="submit" :disabled="pending">{{ pending ? "Вход…" : "Войти" }}</button>
    </form>
    <p class="hint"><RouterLink to="/register">Регистрация</RouterLink></p>
  </main>
</template>
