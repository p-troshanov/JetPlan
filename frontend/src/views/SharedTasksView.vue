<script setup lang="ts">
import { savingStatus, saveStatus } from '@/taskFeedback'
import { onMounted, ref } from 'vue'
import { useUserStore } from '../stores/user'
import WorkspaceHeader from '../components/WorkspaceHeader.vue'

interface Participant { id: string; name: string; username: string }
interface Task {
  id: string
  title: string
  participants: string[]
  completed_at: string | null
  completed_by: string | null
}

const user = useUserStore()
const projects = ref<{ id: string; name: string; notification_chat_id?: string }[]>([])
const notificationProject = ref('')
const participants = ref<Participant[]>([])
const tasks = ref<Task[]>([])
const selected = ref<string[]>([])
const title = ref('')
const busy = ref(false)
const ready = ref(false)
const error = ref('')

async function request(path: string, body?: object) {
  const response = await fetch('/api/shared/' + path, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.detail || 'Запрос не выполнен')
  return data
}

async function run(action: () => Promise<void>) {
  busy.value = true
  error.value = ''
  try {
    await action()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : 'Сервер недоступен'
  } finally {
    busy.value = false
  }
}

async function load() {
  await run(async () => {
    const [available, shared] = await Promise.all([request('participants'), request('tasks')])
    participants.value = available
    tasks.value = shared
    if (user.profile?.is_owner) {
      const response = await fetch('/api/categories')
      if (response.ok) {
        const categories: typeof projects.value = await response.json()
        projects.value = categories.filter(project => project.notification_chat_id?.startsWith('-'))
      }
    }
    ready.value = true
  })
}

async function add() {
  await run(async () => {
    await request('tasks', { title: title.value, participants: selected.value, notification_project: notificationProject.value })
    title.value = ''
    selected.value = []
    notificationProject.value = ''
    tasks.value = await request('tasks')
  })
}

async function complete(task: Task) {
  const id = task.id
  await run(async () => {
    await saveStatus(id, task.title, () => request(`tasks/${id}/complete`, {}))
    tasks.value = await request('tasks')
  })
}

onMounted(load)
</script>

<template>
  <main>
    <WorkspaceHeader />
    <div class="heading"><h1>Общие задачи</h1><button :disabled="busy" @click="load">Обновить</button></div>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="ready">
      <form v-if="participants.length" @submit.prevent="add">
        <label>Название задачи <input v-model="title" maxlength="500" required /></label>
        <fieldset>
          <legend>Участники</legend>
          <label v-for="person in participants" :key="person.id">
            <input v-model="selected" type="checkbox" :value="person.id" />
            {{ person.name }}<template v-if="person.username"> · @{{ person.username }}</template>
          </label>
        </fieldset>
        <label v-if="projects.length">
          Также уведомить чат проекта
          <select v-model="notificationProject">
            <option value="">Только личные чаты участников</option>
            <option v-for="project in projects" :key="project.id" :value="project.id">{{ project.name }}</option>
          </select>
        </label>
        <button :disabled="busy || !selected.length">Создать общую задачу</button>
      </form>
      <p v-else>Общие задачи можно создать после регистрации ещё одного участника.</p>
      <p v-if="!tasks.length && participants.length">Общих задач пока нет.</p>
      <ul v-if="tasks.length">
        <li v-for="task in tasks" :key="task.id">
          <h2>{{ task.title }}</h2>
          <p>{{ task.participants.join(', ') }}</p>
          <p v-if="task.completed_at">Завершил(а) {{ task.completed_by }}</p>
          <button v-else class="status-action" :aria-busy="savingStatus.has(task.id)" :disabled="busy" @click="complete(task)">{{ savingStatus.has(task.id) ? ' Сохраняем…' : 'Завершить' }}</button>
        </li>
      </ul>
    </template>
  </main>
</template>

<style scoped>
main { max-width: 70rem; margin: auto; padding: 1rem; }
.heading { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .75rem; align-items: center; }
form, li { margin: 1rem 0; padding: 1rem; border: 1px solid var(--color-border); border-radius: 10px; }
form label { display: block; }
fieldset { margin: .75rem 0; border: 1px solid var(--color-border); }
input, button { font: inherit; }
input:not([type=checkbox]) { display: block; width: min(100%, 36rem); padding: .45rem; }
button { padding: .4rem .8rem; }
ul { padding: 0; list-style: none; }
li { overflow-wrap: anywhere; }
li h2 { font-size: 1.15rem; }
</style>
