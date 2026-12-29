<!-- frontend/src/components/tasks/TaskListFilters.vue -->
<!-- Быстрые фильтры списка и меню в заголовках колонок. -->
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useTasksStore } from '@/stores/tasks'
import { createDefaultTaskFilters, TASK_PRIORITIES, toLocalDateKey } from '@/utils/taskPlanning'
import TaskSearch from './TaskSearch.vue'

defineProps<{ manualSort?: boolean; resultCount: number; createTitle?: string; board?: boolean; dateBoard?: boolean }>()
defineEmits<{ resetOrder: []; create: [] }>()
const store = useTasksStore()
const f = store.filters
if (f.selectedStatus === 'all') f.selectedStatus = 'pending'
if (!f.selectedDate && !f.showOnlyOverdue) f.hideFutureTasks = true
const statuses = [['pending', 'Активные'], ['completed', 'Закрытые']] as const
const dates = [['past', 'Актуальные'], ['today', 'Сегодня'], ['tomorrow', 'Завтра'], ['late', 'Просроченные']] as const
const project = computed(() => store.categories.find(c => c.id === f.selectedCategoryId)?.name)
const query = ref('')
const projects = computed(() => store.categories.filter(c => c.name.toLowerCase().includes(query.value.trim().toLowerCase())))
const changed = computed(() => f.selectedDate || f.selectedCategoryId || f.selectedPriority ||
  f.selectedStatus !== 'pending' || !f.hideFutureTasks || f.showOnlyOverdue)
function day(offset: number) {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  return toLocalDateKey(d)
}
function dateMode() {
  if (f.showOnlyOverdue) return 'late'
  if (f.selectedDate) return f.selectedDate === day(0) ? 'today' : f.selectedDate === day(1) ? 'tomorrow' : 'custom'
  return 'past'
}
function selectDate(mode: string, value = '') {
  f.hideFutureTasks = mode === 'past' || (mode === 'custom' && !value)
  f.showOnlyOverdue = mode === 'late'
  if (f.showOnlyOverdue) f.selectedStatus = 'pending'
  f.selectedDate = mode === 'today' ? day(0) : mode === 'tomorrow' ? day(1) : value
  close()
}
function reset() {
  Object.assign(f, createDefaultTaskFilters(), { searchQuery: f.searchQuery })
  close()
}
const filtersOpen = ref(false)
const menu = ref('')
const headers = ref<HTMLElement>()
function close() { menu.value = ''; query.value = '' }
function toggle(name: string) {
  const opening = menu.value !== name
  close()
  if (opening) menu.value = name
}
function outside(e: Event) {
  if (!headers.value?.contains(e.target as Node)) close()
}
function escape(e: KeyboardEvent) {
  if (e.key !== 'Escape' || !menu.value) return
  headers.value?.querySelector<HTMLButtonElement>('[aria-expanded="true"]')?.focus()
  close()
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', escape)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  document.removeEventListener('keydown', escape)
})
</script>

<template>
  <div class="quick">
    <div class="controls-main-row">
      <button
        type="button"
        class="btn btn-primary create-task-btn"
        aria-label="Создать задачу"
        @click="$emit('create')"
        :title="createTitle"
      >
        <svg class="btn-icon mobile-only" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>
        <span class="btn-text">+ Создать задачу</span>
      </button>
      <TaskSearch :result-count="resultCount" />
    </div>
    <button type="button" class="filter-toggle" :class="{ applied: changed }"
      aria-label="Фильтры" aria-controls="task-quick-filters" :aria-expanded="filtersOpen"
      @click="filtersOpen = !filtersOpen">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10" />
        <circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="9" cy="18" r="2"/>
      </svg>
    </button>
    <div id="task-quick-filters" class="quick-filters" :class="{ open: filtersOpen }">
      <div class="group" role="group" aria-label="Статус">
        <button v-for="[key,label] in statuses" :key="key" :aria-pressed="f.selectedStatus === key"
          @click="f.selectedStatus = key; if (key !== 'pending' && f.showOnlyOverdue) selectDate('past')">{{ label }}</button>
      </div>
      <div class="group dates" role="group" aria-label="Срок">
        <button v-for="[key,label] in dates" :key="key" :aria-pressed="dateMode() === key"
          :title="key === 'past' && !dateBoard ? 'Задачи на сегодня, за прошлые дни и без даты' : undefined"
          :class="{ late: key === 'late' }" @click="selectDate(key)">{{ dateBoard && key === 'past' ? 'Все даты' : label }}</button>
      </div>
      <button v-if="changed" type="button" class="clear-filters" aria-label="Сбросить фильтры" title="Сбросить фильтры" @click="reset">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M21 4H3l7 8v8l4-2v-6z" />
          <path d="m17 15 5 5m0-5-5 5" />
        </svg>
      </button>
      <button v-if="manualSort" class="reset" @click="$emit('resetOrder')">Сбросить ручной порядок</button>
    </div>
  </div>
  <div ref="headers" class="tasks-header-row list-head" :class="{ board, expanded: filtersOpen }">
    <slot />
    <div class="wide"></div>
    <div class="column">
      <button class="trigger" :class="{ active: f.selectedDate }" :aria-expanded="menu === 'date'" @click="toggle('date')">
        {{ f.selectedDate ? f.selectedDate.split('-').reverse().join('.') : 'Дата' }}
      </button>
      <div class="panel" v-if="menu === 'date'">
        <label>Дата задачи
          <input type="date" :value="f.selectedDate" @change="selectDate('custom', ($event.target as HTMLInputElement).value)" />
        </label>
      </div>
    </div>
    <div class="column priority">
      <button class="trigger" :class="{ active: f.selectedPriority }" :aria-expanded="menu === 'priority'"
        :aria-label="'Приоритет. ' + (TASK_PRIORITIES.find(p => p.value === f.selectedPriority)?.label || 'Любой')"
        title="Приоритет" @click="toggle('priority')">
        <i :class="f.selectedPriority"></i><span class="narrow">Приоритет</span>
      </button>
      <div class="panel" v-if="menu === 'priority'">
        <button :aria-pressed="!f.selectedPriority" @click="f.selectedPriority = ''; close()">Любой приоритет</button>
        <button v-for="p in TASK_PRIORITIES" :key="p.value" :aria-pressed="f.selectedPriority === p.value"
          @click="f.selectedPriority = p.value; close()"><i :class="p.value"></i>{{ p.label }}</button>
      </div>
    </div>
    <div class="wide">Задача</div>
    <div class="column project">
      <button class="trigger" :class="{ active: project }" :aria-expanded="menu === 'project'" @click="toggle('project')"
        :title="project || 'Проект'"><span>{{ project || 'Проект' }}</span></button>
      <div class="panel" v-if="menu === 'project'">
        <input v-if="store.categories.length > 6" type="search" v-model="query" placeholder="Найти проект" aria-label="Найти проект" />
        <button :aria-pressed="!f.selectedCategoryId" @click="f.selectedCategoryId = ''; close()">Все проекты</button>
        <button v-for="p in projects" :key="p.id" :aria-pressed="f.selectedCategoryId === p.id"
          @click="f.selectedCategoryId = p.id; close()">{{ p.name }}</button>
        <small v-if="!projects.length">Нет проектов</small>
      </div>
    </div>
    <div class="wide" style="text-align:right">Действия</div>
  </div>
</template>

<style scoped>
.filter-toggle { display:none }
.quick-filters { display:contents }
.quick,.group,button:where(:not(.create-task-btn)) { display:flex; align-items:center; gap:6px; flex-wrap:wrap }
.quick { gap:6px 12px; padding:4px 0 10px; border-bottom:1px solid var(--color-border) }
.group { gap:3px }
button:where(:not(.create-task-btn)),input { font:inherit; font-size:15px; line-height:20px; color:var(--color-text); border:0; border-radius:7px; background:transparent; min-height:40px; padding:5px 8px }
button { cursor:pointer; transition:background .15s; justify-content:center }
button:where(:not(.create-task-btn)):hover { background:var(--color-background-mute); color:var(--color-heading) }
button[aria-pressed=true],.active,button[aria-expanded=true] { color:#78e6bc; background:#00bd7e24; box-shadow:inset 0 0 0 1px #00bd7e55 }
.late[aria-pressed=true] { color:#ffaaa3; background:#ff75651a; box-shadow:inset 0 0 0 1px #ff75654d }
.group { background:var(--color-background); border-radius:9px; padding:0 }
.clear-filters { width:40px; height:40px; flex:none; background:var(--color-background); color:#91efca }
.clear-filters:hover { background:#204e40 }
.reset { text-decoration:underline; text-underline-offset:3px }
.list-head { align-items:center; color:var(--color-text); padding-block:5px }
.column { position:relative; min-width:0 }
.trigger { flex-wrap:nowrap; padding-inline:6px; max-width:100% }
.trigger span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.trigger::after { content:''; width:6px; height:6px; border:solid currentColor; border-width:0 1.5px 1.5px 0; transform:translateY(-2px) rotate(45deg); flex:none }
.narrow { display:none }
i { width:12px; height:12px; background:#9eaaa6; border-radius:50%; flex:none }
.high { background:#ef5350 }.medium { background:#ffca28 }.low { background:#66bb6a }
.panel { position:absolute; z-index:20; top:calc(100% + 4px); left:0; padding:6px; border:1px solid var(--color-border-hover); border-radius:12px; background:var(--color-background-soft); box-shadow:0 8px 30px #0005; width:200px; max-height:min(350px,48dvh); overflow:auto; color-scheme:dark }
.project .panel { left:auto; right:0; width:min(270px,82vw) }
.panel button,.panel input { width:100%; justify-content:flex-start; text-align:left; overflow-wrap:anywhere; min-height:40px }
.panel input { background:var(--color-background); margin-bottom:5px; font-size:16px; min-width:0 }
.panel label,.panel small { display:block; padding:6px }
.board { display:flex; flex-wrap:wrap; gap:5px; padding:6px 0 0; border:0; margin:0 }
.board .wide { display:none }
.board .narrow { display:inline }
.board .trigger { background:var(--color-background-mute) }
.board .project { min-width:70px; max-width:30% }
@media(max-width:1024px) {
  .list-head { display:flex; gap:5px; padding:6px 0; flex-wrap:wrap }
  .wide { display:none }.narrow { display:inline }
  .trigger { background:var(--color-background-mute); padding-inline:8px }
  .project { flex:1; min-width:70px }
  .project .trigger { margin-left:auto }
  .priority .panel { left:50%; transform:translateX(-50%) }
}
@media(max-width:720px) {
  .board:not(.expanded) .column { display:none }
  .board .project { max-width:none }
  .filter-toggle { display:flex; flex:0 0 40px; position:relative; background:var(--color-background) }
  .filter-toggle.applied::after {
    content:''; position:absolute; top:4px; right:4px; width:7px; height:7px;
    background:#78e6bc; border-radius:50%;
  }
  .quick-filters:not(.open) { display:none }
  .quick { gap:5px; padding:0 0 5px }
  .group { gap:2px }
  .group[aria-label="Статус"] { flex:1 0 100% }
  .group[aria-label="Статус"] button { flex:1 }
  button { padding:5px 7px; }
  .dates { flex:1 0 100% }
  .dates button { flex:auto }
  .priority .panel { width:168px }
}
@media(max-width:455px) {
  .dates { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)) }
  .dates button { padding-inline:1px }
}
@media(max-width:410px) {
  .narrow,.board .narrow { display:none }
  .priority .panel { left:-54px; transform:none }
}
</style>
