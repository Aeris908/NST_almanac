<script setup lang="ts">
import { onMounted, ref } from "vue"
import { api, type User } from "../api"

const users = ref<User[]>([])
const error = ref("")
const pending = ref(true)

async function load() {
  users.value = await api<User[]>("/api/admin/users")
}

onMounted(async () => {
  try {
    await load()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось загрузить пользователей"
  } finally {
    pending.value = false
  }
})

async function save(user: User) {
  error.value = ""
  try {
    const updated = await api<User>(`/api/admin/users/${user.id}`, {
      method: "PATCH",
      body: JSON.stringify({ canEdit: user.canEdit, canDelete: user.canDelete, canCreate: user.canCreate }),
    })
    Object.assign(user, updated)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "Не удалось сохранить права"
    await load()
  }
}
</script>

<template>
  <main class="shell">
    <h1>Пользователи</h1>
    <p class="lead">Главный пользователь может разрешить другим создавать статьи, править текст и название или удалять их.</p>
    <p v-if="pending" class="status">Загрузка…</p>
    <p v-else-if="error" class="status">{{ error }}</p>
    <ul v-else class="list">
      <li v-for="user in users" :key="user.id" class="card user">
        <div>
          <strong>{{ user.username }}</strong>
          <span v-if="user.isAdmin" class="badge">главный</span>
        </div>
        <label v-if="!user.isAdmin">
          <input v-model="user.canCreate" type="checkbox" @change="save(user)">
          Создание
        </label>
        <label v-if="!user.isAdmin">
          <input v-model="user.canEdit" type="checkbox" @change="save(user)">
          Редактирование
        </label>
        <label v-if="!user.isAdmin">
          <input v-model="user.canDelete" type="checkbox" @change="save(user)">
          Удаление
        </label>
      </li>
    </ul>
  </main>
</template>
