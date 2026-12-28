<!-- frontend/src/views/ProjectsView.vue -->
<!-- Управляет созданием, редактированием и удалением проектов. -->
<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import WorkspaceHeader from '@/components/WorkspaceHeader.vue'
import { useTasksStore } from '@/stores/tasks'
import type { Category } from '@/types'

const store = useTasksStore()
const dialog = ref<HTMLDialogElement>()
const people = ref<{id:string,name:string,username:string}[]>([])
const members = ref<string[]>([])
const editing = ref<Category | null>(null)
const name = ref('')
const chat = ref('')
const topic = ref('')
const busy = ref(false)
const ready = ref(false)
const error = ref('')
const formError = ref('')

const confirmation = ref('')
const draft = ref(false)
const key = (p: Category) => `project-form:${p.user_id}:${p.id}:${p.revision}`

function clearDraft(p: Category) {
  try { sessionStorage.removeItem(key(p)) } catch {}
  draft.value = false
}

watch([name, chat, topic], () => {
  const p = editing.value
  if (!p || !dialog.value?.open) return
  formError.value = ''
  if (name.value === p.name && chat.value === (p.notification_chat_id ?? '') &&
      topic.value === (p.notification_thread_id ?? '')) return clearDraft(p)
  try {
    sessionStorage.setItem(key(p), JSON.stringify([name.value, chat.value, topic.value]))
    draft.value = true
  } catch { draft.value = false }
}, { flush: 'sync' })

function resetFields(p: Category) {
  name.value = p.name
  chat.value = p.notification_chat_id ?? ''
  topic.value = p.notification_thread_id ?? ''
  clearDraft(p)
  formError.value = ''
}

async function run(action: () => Promise<void>, feedback = error) {
  if (busy.value) return
  busy.value = true
  feedback.value = ''
  try {
    await action()
  } catch (cause) {
    feedback.value = cause instanceof Error ? cause.message : 'Запрос не выполнен'
  } finally {
    busy.value = false
  }
}

const load = () => run(async () => {
  await store.fetchCategories(true)
  const response = await fetch('/api/shared/participants')
  if (!response.ok) throw new Error('Не удалось загрузить участников')
  people.value = await response.json()
  ready.value = true
})
onMounted(load)

function open(project: Category | null = null) {
  editing.value = project
  members.value = [...(project?.members ?? [])]
  name.value = project?.name ?? ''
  chat.value = project?.notification_chat_id ?? ''
  topic.value = project?.notification_thread_id ?? ''
  formError.value = ''
  confirmation.value = ''
  draft.value = false
  if (project) {
    try {
      const fields = JSON.parse(sessionStorage.getItem(key(project)) || 'null')
      if (Array.isArray(fields) && fields.length === 3 && fields.every(v => typeof v === 'string')) {
        name.value = fields[0]!
        chat.value = fields[1]!
        topic.value = fields[2]!
        draft.value = true
      }
    } catch {}
  }
  dialog.value?.showModal()
}

function close() {
  if (!busy.value) dialog.value?.close()
}

async function save() {
  const title = name.value.trim()
  if (!title) return
  await run(async () => {
    const current = editing.value
    if (current) {
      const notifications = chat.value !== (current.notification_chat_id ?? '') ||
        topic.value !== (current.notification_thread_id ?? '')
        ? { notification_chat_id: chat.value, notification_topic_input: topic.value }
        : undefined
      const updated = await store.updateCategory(current.id, title, notifications, members.value)
      await store.fetchCategories(true)
      const saved = store.categories.find(p => p.id === current.id)
      if (!saved || saved.name !== title || (saved.notification_chat_id ?? '') !== chat.value.trim() ||
          (saved.notification_thread_id ?? '') !== (updated.notification_thread_id ?? '') ||
          (!!topic.value.trim() !== !!saved.notification_thread_id)) {
        throw new Error('Сервер не подтвердил изменения. Проверь ID чата и тему.')
      }
      clearDraft(current)
      confirmation.value = 'Настройки проекта «' + title + '» сохранены'
    } else {
      await store.createCategory(title)
    }
    dialog.value?.close()
  }, formError)
}

async function remove(project: Category) {
  if (confirm(`Удалить проект «${project.name}»?`)) {
    await run(async () => { await store.deleteCategory(project.id) })
  }
}
</script>

<template>
  <main class="projects-page">
    <WorkspaceHeader />
    <div class="page-heading">
      <h1>Проекты</h1>
      <button class="btn btn-primary icon-button add" type="button" aria-label="Создать проект" title="Создать проект" :disabled="!ready || busy" @click="open()">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
      </button>
    </div>

    <p v-if="confirmation" class="notice" role="status">{{ confirmation }}</p>
    <p v-if="error" class="notice" role="alert">{{ error }}</p>
    <button v-if="!ready && error" class="btn btn-secondary" :disabled="busy" @click="load">Повторить загрузку</button>
    <p v-if="!ready && busy" class="notice" role="status">Загружаю проекты…</p>
    <p v-if="ready && !store.categories.length" class="notice">Нет проектов</p>

    <ul v-if="ready && store.categories.length" class="project-grid">
      <li v-for="project in store.categories" :key="project.id" class="project-card">
        <div class="project-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
        </div>
        <div class="card-title">
          <h2>{{ project.name }}</h2><small v-if="project.members?.length">Участников вместе с вами — {{ project.members.length + 1 }}</small>
          <p v-if="project.notification_chat_id" class="destination">
            Telegram · {{ project.notification_chat_id }}<span v-if="project.notification_thread_id"> · Тема {{ project.notification_topic_name || project.notification_thread_id }}</span>
          </p>
        </div>
        <span v-if="project.guest">Общий проект</span>
        <div v-else class="card-actions">
          <button class="icon-button" type="button" aria-label="Редактировать" title="Редактировать" :disabled="busy" @click="open(project)">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6 4 4M4 20l5-1L20 8a2.8 2.8 0 0 0-4-4L5 15z"/></svg>
          </button>
          <button class="icon-button remove" type="button" aria-label="Удалить" title="Удалить" :disabled="busy" @click="remove(project)">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5"/></svg>
          </button>
        </div>
        <p v-if="project.notification_error" class="delivery-error" role="status">{{ project.notification_error }}</p>
      </li>
    </ul>

    <dialog ref="dialog" class="project-dialog" aria-labelledby="project-dialog-title" @cancel.prevent="close">
      <form class="project-form" @submit.prevent="save">
        <header>
          <h2 id="project-dialog-title">{{ editing ? 'Редактировать проект' : 'Новый проект' }}</h2>
          <button type="button" class="icon-button" aria-label="Закрыть" title="Закрыть" :disabled="busy" @click="close">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>
          </button>
        </header>

        <label for="project-name">Название</label>
        <input id="project-name" v-model="name" class="form-control" :disabled="busy" required autofocus />
        <template v-if="editing">
          <fieldset :disabled="busy" class="people">
            <legend>Участники</legend>
            <small>Участники смогут видеть, добавлять, изменять и удалять все задачи проекта, включая прежние, и видеть вложения.</small>
            <p v-if="!people.length">Пока нет других пользователей. Сначала пригласите их через настройки JetPlan.</p>
            <label v-for="person in people" :key="person.id">
              <input v-model="members" type="checkbox" :value="person.id" />
              {{ person.name }} {{ person.username ? '@' + person.username : '· ' + person.id }}
            </label>
          </fieldset>
          <label for="project-chat">ID чата Telegram</label>
          <input id="project-chat" v-model="chat" class="form-control" :disabled="busy" autocomplete="off" />
          <label for="project-topic">Тема Telegram</label>
          <input id="project-topic" placeholder="Ссылка на тему, ID или название" v-model="topic" class="form-control" :disabled="busy" autocomplete="off" />
        </template>
        <small v-if="editing">Добавь @my_aizek_bot в чат. Для группы укажи ID со знаком минус. Для темы вставь ссылку вида t.me/c/…/4 или её номер. Для общей темы оставь поле пустым.</small>
        <p v-if="formError" role="alert" class="failure">Не сохранено. {{ formError }}</p>
        <small v-if="draft && editing && !busy">Черновик в этой вкладке. <button type="button" class="reset" @click="resetFields(editing)">Отменить изменения</button></small>
        <footer>
          <button class="icon-button add save" type="submit" :aria-label="editing ? 'Сохранить' : 'Создать'" :title="editing ? 'Сохранить' : 'Создать'" :disabled="busy || !name.trim()">
            {{ editing ? 'Сохранить' : 'Создать' }}
          </button>
          <span v-if="busy" role="status">Сохраняю…</span>
        </footer>
      </form>
    </dialog>
  </main>
</template>

<style scoped>
.project-form .save { width: auto; padding: 0 1.2rem; font-weight: 600; }
.failure { padding: .6rem; border-inline-start: 3px solid #d8515e; background: var(--color-background-soft); }
.reset { border: none; background: transparent; color: inherit; text-decoration: underline; cursor: pointer; }
.projects-page { width: min(100%, 68rem); margin-inline: auto; }
.page-heading { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: 1.25rem; }
.page-heading h1 { font-size: clamp(1.7rem, 4vw, 2.5rem); font-weight: 750; line-height: 1.15; }
.project-grid { list-style: none; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 21rem), 1fr)); gap: .85rem; }
.project-card { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: .7rem; align-items: center; padding: .8rem; border: 1px solid var(--color-border); border-radius: 1rem; background: var(--color-background-soft); }
.card-title h2 { font-size: 1rem; font-weight: 700; line-height: 1.3; overflow-wrap: anywhere; }
.destination, .delivery-error { font-size: .82rem; overflow-wrap: anywhere; margin-top: .2rem; }
.delivery-error { grid-column: 2 / -1; }
.card-actions { display: flex; align-items: center; }
.project-mark, .icon-button { display: inline-grid; place-items: center; flex: none; width: 2.75rem; height: 2.75rem; border-radius: .7rem; }
.project-mark { background: color-mix(in srgb, #00a877 13%, var(--color-background)); color: var(--color-heading); }
svg { width: 1.25rem; height: 1.25rem; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.icon-button { border: 1px solid transparent; background: transparent; color: var(--color-heading); cursor: pointer; }
.icon-button:hover:not(:disabled) { background: var(--color-background-mute); border-color: var(--color-border); }
.icon-button.remove:hover:not(:disabled) { color: #d8515e; }
.icon-button.add, .icon-button.add:hover:not(:disabled) { color: white; background: #007d60; }
.icon-button.add:hover:not(:disabled) { background: #006a51; }
.icon-button:focus-visible { outline: 2px solid #00a877; outline-offset: 2px; }
.icon-button:disabled { opacity: .48; cursor: default; }
.notice { padding: .8rem 1rem; margin: 0 0 .85rem; border-radius: .7rem; background: var(--color-background-soft); }
.project-dialog { position: fixed; inset: 0; margin: auto; width: min(calc(100% - 2rem), 29rem); max-height: calc(100dvh - 2rem); overflow: auto; padding: 0; border: 1px solid var(--color-border); border-radius: 1rem; color: var(--color-text); background: var(--color-background); box-shadow: 0 18px 65px #0004; }
.project-dialog::backdrop { background: #0c151d85; }
.project-form { display: grid; gap: .55rem; padding: 1.25rem; }
.project-form header, .project-form footer { display: flex; align-items: center; gap: .75rem; }
.project-form header { justify-content: space-between; margin-bottom: .35rem; }
.project-form h2 { color: var(--color-heading); font-size: 1.25rem; font-weight: 700; }
.project-form label { font-size: .87rem; font-weight: 650; }
.project-form input { margin-bottom: .4rem; }
.project-form footer { flex-direction: row-reverse; margin-top: .25rem; }
.people { min-width:0; border:1px solid var(--color-border); border-radius:12px; padding:.6rem; max-height:12rem; overflow:auto }
.people label { display:flex; align-items:center; gap:10px; min-height:44px; overflow-wrap:anywhere }
.people input { width:20px; height:20px; accent-color:#36c79c }
.project-form { max-height:90dvh; overflow:auto }
</style>
