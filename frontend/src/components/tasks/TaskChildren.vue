<script setup lang="ts">
import { computed, ref } from 'vue'
import { useTasksStore } from '@/stores/tasks'
import type { Task } from '@/types'

const props = defineProps<{task?: Task | null; project: string}>()
const store = useTasksStore()
type Draft = { source?: Task; description: string; done: boolean; removed?: boolean }
function draft(t: Task): Draft {
  return { source:t, description:t.description, done:t.status === 'completed' }
}
const rows = ref<Draft[]>(props.task ? (props.task.subtasks ??
  store.tasks.filter(t => t.parent_task_id === props.task?.id)).map(draft) : [])
const visible = computed(() => rows.value.filter(r => !r.removed))
const counted = computed(() => visible.value.filter(r => r.source?.status !== 'cancelled'))
const text = ref('')
const query = ref('')
const open = ref(false)
const searching = ref(false)
const pool = ref<Task[]>([])
const error = ref('')
const choices = computed(() => {
  const excluded = new Set([...pool.value.map(t => t.parent_task_id), ...rows.value.map(r => r.source?.id), props.task?.id])
  return pool.value.filter(t => !excluded.has(t.id) && !t.parent_task_id && t.status !== 'cancelled'
    && (t.category_id || '') === props.project && t.description.toLowerCase().includes(query.value.toLowerCase())).slice(0,8)
})
async function search() {
  searching.value = !searching.value
  if (!searching.value) return
  error.value = ''
  try {
    const response = await fetch('/api/tasks')
    if (!response.ok) throw new Error()
    pool.value = await response.json()
  } catch { error.value = 'Не удалось получить задачи' }
}
function add() {
  if (text.value.trim()) rows.value.push({description:text.value.trim(), done:false})
  text.value = ''
}
function reset() {
  rows.value = []
  text.value = query.value = ''
  open.value = searching.value = false
}
async function save(parent: Task) {
  add()
  for (const row of rows.value) {
    const task = row.source
    const status = row.done ? 'completed' : 'pending'
    if (row.removed) {
      if (task?.parent_task_id === parent.id) {
        row.source = await store.updateTask(task.id, { parent_task_id:null, revision:task.revision })
      }
    } else if (!task) {
      row.source = await store.createTask({description:row.description, category_id:parent.category_id,
        parent_task_id:parent.id, status})
    } else {
      const patch: Partial<Task> = {}
      if (task.parent_task_id !== parent.id) patch.parent_task_id = parent.id
      if (task.status !== 'cancelled' && status !== task.status) patch.status = status
      if (Object.keys(patch).length) row.source = await store.updateTask(task.id, {...patch, revision:task.revision})
    }
    if (row.source) row.done = row.source.status === 'completed'
  }
}
defineExpose({save,reset})
</script>
<template>
  <div class="children">
    <button class="toggle" type="button" :aria-expanded="open" @click="open = !open">
      {{ open ? '−' : '+' }} Подзадачи
      <span v-if="visible.length">{{ counted.filter(r=>r.done).length }} из {{counted.length}}</span>
    </button>
    <template v-if="open">
      <div v-for="(row,i) in visible" :key="i" class="line">
        <label><input type="checkbox" v-model="row.done" :disabled="row.source?.status==='cancelled'" />
          <span :class="{done:row.done}">{{row.source?.status==='cancelled' ? 'Отменена · ' : ''}}{{row.description}}</span></label>
        <button type="button" title="Убрать из подзадач" aria-label="Убрать из подзадач" @click="row.removed=true">×</button>
      </div>
      <div class="line">
        <input v-model="text" class="form-control" placeholder="Название подзадачи" @keydown.enter.prevent="add" />
        <button type="button" @click="add">Добавить</button>
      </div>
      <button type="button" @click="search">{{searching ? 'Скрыть поиск' : 'Привязать задачу из этого проекта'}}</button>
      <template v-if="searching">
        <input class="form-control" placeholder="Поиск задачи" v-model="query" />
        <small v-if="error || !choices.length">{{error || 'Нет подходящих задач'}}</small>
        <button class="option" v-for="t in choices" :key="t.id" type="button"
          @click="rows.push(draft(t)); searching=false; query=''">{{t.description}}</button>
      </template>
    </template>
  </div>
</template>
<style scoped>
.children {display:grid; gap:6px; min-width:0; grid-template-columns:minmax(0,1fr); font-size:13px}
button {border:0; background:none; color:#74daba; font:inherit; cursor:pointer; text-align:left; padding:3px 0}
.toggle {display:flex; justify-content:space-between}
.line,label {display:flex; align-items:center; gap:9px; min-width:0; overflow-wrap:anywhere}
.line {justify-content:space-between}
.line input[type=checkbox] {width:17px; height:17px; flex:none; accent-color:#65dbb1}
.form-control {min-width:0; min-height:36px; padding:6px 9px}
.done {text-decoration:line-through; opacity:.65}
.option {overflow:hidden; white-space:nowrap; text-overflow:ellipsis}
</style>
