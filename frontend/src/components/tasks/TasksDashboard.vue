// frontend/src/components/tasks/TasksDashboard.vue
// Отображает список задач, фильтры и управляет фоновым обновлением данных.
<script setup lang="ts">
import { savingStatus, saveStatus } from '@/taskFeedback'
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useTasksStore } from '@/stores/tasks'
import { useUserStore } from '@/stores/user'
import draggable from 'vuedraggable'
import type { Task } from '@/types'
import { TASK_PRIORITIES, filterTasks, moveDueAtToLocalDate } from '@/utils/taskPlanning'
import { buildTaskDescriptionPreview } from '@/utils/taskDescription'
import '@/assets/tasks.css'

import TaskDatePicker from './TaskDatePicker.vue'
import TaskProjectPicker from './TaskProjectPicker.vue'
import TaskModal from './TaskModal.vue'
import TaskListFilters from './TaskListFilters.vue'
import TaskSearch from './TaskSearch.vue'

const store = useTasksStore()
const userStore = useUserStore()

const movableProjects = computed(() => store.categories.filter(p => !p.guest))
const moving = ref(new Set<string>())
const datePicker = ref<InstanceType<typeof TaskDatePicker>>()
async function changeDueDate(task: Task, day: string, time?: string) {
  const due_at = time ? new Date(day + 'T' + time).toISOString() : moveDueAtToLocalDate(task.due_at, day)
  await updateSchedule(task, {due_at})
}
async function updateSchedule(task: Task, patch: {due_at: string} | {skip_occurrence: true}) {
  if (moving.value.has(task.id)) return
  moving.value.add(task.id)
  store.error = null
  try {
    await store.updateTask(task.id, { ...patch, revision: task.revision })
    await loadPages('refresh')
  } catch (error) {
    store.error = (error as Error).message
  } finally {
    moving.value.delete(task.id)
  }
}
const projectPicker = ref<InstanceType<typeof TaskProjectPicker>>()
async function changeProject(task: Task, next: string | null) {
  if (task.guest) return
  if (next === (task.category_id || null) || moving.value.has(task.id)) return
  moving.value.add(task.id)
  store.error = null
  try {
    await store.updateTask(task.id, { category_id: next })
    void loadPages('refresh')
  } catch (error) {
    store.error = (error as Error).message
  } finally {
    moving.value.delete(task.id)
  }
}

function positionPriorities(event: Event) {
  const menu = event.currentTarget as HTMLElement
  const anchor = menu.previousElementSibling!.getBoundingClientRect()
  const above = anchor.bottom + 66 > window.innerHeight
  menu.style.left = Math.max(8, Math.min(anchor.left + anchor.width / 2 - 68, window.innerWidth - 144)) + 'px'
  menu.style.top = (above ? anchor.top - 6 : anchor.bottom + 6) + 'px'
  menu.style.transform = above ? 'translateY(-100%)' : 'none'
}

function closePriorities() {
  document.querySelector<HTMLElement>('.priority-menu:popover-open')?.hidePopover()
}

async function changePriority(task: Task, priority: string) {
  closePriorities()
  if (task.priority === priority || moving.value.has(task.id)) return
  moving.value.add(task.id)
  store.error = null
  try {
    await store.updateTask(task.id, { priority })
    void loadPages('refresh')
  } catch (error) {
    store.error = (error as Error).message
  } finally {
    moving.value.delete(task.id)
  }
}

// Модалки
const showTaskModal = ref(false)
const editingTask = ref<Task | null>(null)


const normalizedSearchQuery = computed(() => store.filters.searchQuery.trim().toLocaleLowerCase('ru-RU'))
const isSearchActive = computed(() => normalizedSearchQuery.value.length > 0)

const manualOrder = ref<string[]>([])
const orderReady = ref(false)
const savingOrder = ref(false)

const pageSize = 50
const total = ref(0)
const endOfList = ref<HTMLElement | null>(null)
type PageMode = 'reset' | 'more' | 'refresh' | 'poll'
const loadingPage = ref<PageMode | null>(null)
const failed = ref(false)
let snapshot = ''
let capacity = pageSize
let controller: AbortController | undefined
let searchTimer: ReturnType<typeof setTimeout> | undefined
let disposed = false

async function loadPages(mode: PageMode) {
  if (disposed || ((mode === 'more' || mode === 'poll') && (loadingPage.value || searchTimer || savingOrder.value))) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  const filters = { ...store.filters }
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
  loadingPage.value = mode
  failed.value = false
  if (mode === 'reset') {
    capacity = pageSize
    snapshot = ''
    store.isLoading = true
  }
  const target = mode === 'more' ? capacity + pageSize : capacity
  let rows = mode === 'more' ? store.tasks.slice() : []
  let version = mode === 'more' || mode === 'poll' ? snapshot : ''
  let order = manualOrder.value
  try {
    for (let retries = 0; ; ) {
      const response = await fetch('/api/tasks/page', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filters, zone, offset: rows.length, version }), signal: request.signal,
      })
      if (response.status === 401) { window.location.reload(); return }
      if (!response.ok) throw new Error('Не удалось загрузить задачи')
      const data = await response.json()
      if (request.signal.aborted || data.unchanged) return
      // Если между страницами изменились задачи, заново собираем видимый диапазон.
      if (data.changed) {
        if (++retries > 2) throw new Error('Список изменился. Повтори загрузку.')
        rows = []
        version = ''
        continue
      }
      if (data.order) order = data.order
      version = data.version
      rows.push(...data.tasks)
      if (rows.length < target && rows.length < data.total && data.tasks.length) continue
      store.tasks = rows
      manualOrder.value = order
      orderReady.value = true
      snapshot = version
      capacity = target
      total.value = data.total
      store.error = null
      break
    }
  } catch (error) {
    if (!request.signal.aborted) {
      store.error = (error as Error).message
      failed.value = true
    }
  } finally {
    if (!request.signal.aborted) {
      loadingPage.value = null
      store.isLoading = false
    }
  }
}

const observer = new IntersectionObserver(entries => {
  if (entries.some(entry => entry.isIntersecting) && !failed.value) void loadPages('more')
})
watch(endOfList, element => {
  observer.disconnect()
  if (element) observer.observe(element)
})
const listPanel = ref<HTMLElement>()
const toolbar = ref<HTMLElement>()
const keepToolbarPinned = ref(false)

watch(() => ({ ...store.filters }), (next, previous) => {
  // К началу результатов, сохраняя положение панели и её отступ сверху.
  const panel = listPanel.value
  const bar = toolbar.value
  if (panel && bar) {
    const top = bar.getBoundingClientRect().top
    const delta = panel.getBoundingClientRect().top - top
    keepToolbarPinned.value = top <= parseFloat(getComputedStyle(bar).top) + 1
    if (delta < -1) window.scrollBy({ top: Math.ceil(delta), behavior: 'instant' })
  }
  controller?.abort()
  clearTimeout(searchTimer)
  store.tasks = []
  total.value = 0
  store.isLoading = true
  searchTimer = setTimeout(() => {
    searchTimer = undefined
    void loadPages('reset')
  }, next.searchQuery !== previous.searchQuery ? 120 : 0)
})

async function saveManualOrder(ids: string[]) {
  if (savingOrder.value) return
  const previous = manualOrder.value
  savingOrder.value = true
  manualOrder.value = ids
  try {
    manualOrder.value = await store.saveManualTaskOrder(ids)
    void loadPages('refresh')
  } catch (error) {
    manualOrder.value = previous
    store.error = (error as Error).message
  } finally {
    savingOrder.value = false
  }
}

// Интервал фонового обновления
let pollInterval: ReturnType<typeof setInterval> | undefined

// Состояние развернутых текстов задач
const expandedParents = ref(new Set<string>())
const expandedTasks = ref<Set<string>>(new Set())

const toggleTaskText = (taskId: string) => {
  const newSet = new Set(expandedTasks.value)
  if (newSet.has(taskId)) {
    newSet.delete(taskId)
  } else {
    newSet.add(taskId)
  }
  expandedTasks.value = newSet
}

// Генерация стилей проекта для темной темы
const getCategoryStyle = (str: string) => {
  let hash = 0
  for (let i = 0; i < str.length; i++) {
    hash = str.charCodeAt(i) + ((hash << 5) - hash)
  }
  const hue = Math.abs(hash) % 360
  
  return {
    color: `hsl(${hue}, 80%, 75%)`,
    backgroundColor: `hsla(${hue}, 80%, 75%, 0.1)`,
    borderColor: `hsla(${hue}, 80%, 75%, 0.3)`
  }
}

const syncOnFocus = () => {
  if (!showTaskModal.value) {
    void loadPages('poll') // фоновая загрузка, чтобы UI не мигал
  }
}

const handleVisibilityChange = () => {
  if (document.visibilityState === 'visible') syncOnFocus()
}

const showBackToTop = ref(false)
function trackScroll() {
  showBackToTop.value = window.scrollY > 240
}
function backToTop() {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  window.scrollTo({ top: 0, behavior: reduced ? 'instant' : 'smooth' })
}

onMounted(async () => {
  trackScroll()
  window.addEventListener('scroll', trackScroll, { passive: true })
  await userStore.fetchProfile()
  await store.fetchCategories()
  if (disposed) return
  await loadPages('reset')
  if (disposed) return
  window.addEventListener('scroll', closePriorities, true)
  window.addEventListener('resize', closePriorities)
  window.addEventListener('keydown', handleGlobalKeydown)
  
  window.addEventListener('focus', syncOnFocus)
  document.addEventListener('visibilitychange', handleVisibilityChange)

  // Фоновый поллинг новых задач из Телеграма каждые 10 секунд
  pollInterval = setInterval(() => {
    // Не обновляем, если открыты модалки
    if (!showTaskModal.value) {
      void loadPages('poll')
    }
  }, 10000)
})

onUnmounted(() => {
  window.removeEventListener('scroll', trackScroll)
  disposed = true
  controller?.abort()
  clearTimeout(searchTimer)
  observer.disconnect()
  store.isLoading = false
  window.removeEventListener('scroll', closePriorities, true)
  window.removeEventListener('resize', closePriorities)
  window.removeEventListener('keydown', handleGlobalKeydown)
  window.removeEventListener('focus', syncOnFocus)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (pollInterval) clearInterval(pollInterval)
})

const handleGlobalKeydown = (e: KeyboardEvent) => {
  if (showTaskModal.value) return;
  
  const hotkey = userStore.profile?.task_hotkey || 'ctrl+q';
  const parts = hotkey.toLowerCase().split('+');
  const hasCtrl = parts.includes('ctrl') || parts.includes('cmd');
  const hasAlt = parts.includes('alt');
  const hasShift = parts.includes('shift');
  const key = parts[parts.length - 1];

  const codeKey = e.code.toLowerCase().replace('key', '').replace('digit', '');
  const isKeyMatch = e.key.toLowerCase() === key || codeKey === key;

  if (
    (e.ctrlKey || e.metaKey) === hasCtrl &&
    e.altKey === hasAlt &&
    e.shiftKey === hasShift &&
    isKeyMatch
  ) {
    e.preventDefault();
    openCreateModal();
  }
}

type TextSegment = {
  text: string
  isMatch: boolean
}

const getVisibleTaskDescription = (task: Task) => {
  if (isSearchActive.value || expandedTasks.value.has(task.id)) {
    return task.description
  }

  return buildTaskDescriptionPreview(task.description).text
}

const canToggleTaskDescription = (task: Task) => (
  !isSearchActive.value && buildTaskDescriptionPreview(task.description).isTruncated
)

const getHighlightedSegments = (text: string): TextSegment[] => {
  const query = store.filters.searchQuery.trim()
  if (!query) return [{ text, isMatch: false }]

  const escapedQuery = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const matcher = new RegExp(escapedQuery, 'giu')
  const segments: TextSegment[] = []
  let lastIndex = 0

  for (const match of text.matchAll(matcher)) {
    const matchIndex = match.index ?? 0
    if (matchIndex > lastIndex) {
      segments.push({ text: text.slice(lastIndex, matchIndex), isMatch: false })
    }
    segments.push({ text: match[0], isMatch: true })
    lastIndex = matchIndex + match[0].length
  }

  if (lastIndex < text.length) {
    segments.push({ text: text.slice(lastIndex), isMatch: false })
  }

  return segments.length > 0 ? segments : [{ text, isMatch: false }]
}

const filteredAndSortedTasks = computed(() => filterTasks(store.tasks, store.filters, {
  manualOrder: manualOrder.value,
  includeCancelledInClosed: true,
}))

// Двухстороннее связывание для vuedraggable
const draggableTasks = computed({
  get: () => filteredAndSortedTasks.value,
  set: (newList) => {
    const before = filteredAndSortedTasks.value
    const visible = new Set(before.map(task => task.id))
    const existing = new Set(manualOrder.value)
    // Ранжируем только префикс, необходимый для отображения результата перетаскивания.
    let prefix = newList.length
    while (prefix > 0) {
      const current = newList[prefix - 1]
      if (!current || current.id !== before[prefix - 1]?.id || existing.has(current.id)) break
      prefix--
    }
    const ids = newList.slice(0, prefix).map(task => task.id)
    let nextVisible = 0
    const merged = manualOrder.value.map(id => (
      visible.has(id) ? ids[nextVisible++] ?? id : id
    ))
    void saveManualOrder([...merged, ...ids.slice(nextVisible)])
  }
})

const openCreateModal = () => {
  editingTask.value = null
  showTaskModal.value = true
}

const openEditModal = (task: Task) => {
  editingTask.value = task
  showTaskModal.value = true
}

const toggleStatus = async (task: Task) => {
  const newStatus = task.status === 'pending' ? 'completed' : 'pending'
  try {
    store.error = null
    await saveStatus(task.id, task.description, () => store.updateTask(task.id, { status: newStatus, revision: task.revision }), newStatus === 'pending')
    void loadPages('refresh')
  }
  catch (e) { store.error = e instanceof Error ? e.message : String(e) }
}

const formatDate = (dateStr?: string | null) => {
  if (!dateStr) return 'Без даты'
  if (/^\d{4}-\d{2}-\d{2}$/.test(dateStr)) return new Date(dateStr+'T00:00:00').toLocaleDateString('ru-RU')
  const date = new Date(dateStr)
  const now = new Date()
  const dateDay = new Date(date.getFullYear(), date.getMonth(), date.getDate())
  const nowDay = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const diffDays = Math.round((dateDay.getTime() - nowDay.getTime()) / (1000 * 60 * 60 * 24))
  const timeStr = date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
  
  if (diffDays === 0) return `Сегодня в ${timeStr}`
  if (diffDays === 1) return `Завтра в ${timeStr}`
  if (diffDays === -1) return `Вчера в ${timeStr}`
  if (diffDays > 1 && diffDays <= 6) {
    const days = ['Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота']
    return `${days[date.getDay()]} в ${timeStr}`
  }
  return date.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

const getFullDateTooltip = (dateStr?: string | null) => {
  if (!dateStr) return 'Без даты'
  if (dateStr.length === 10) return formatDate(dateStr)
  return new Date(dateStr).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

const getPriorityIcon = (priority: string) => {
  const map: Record<string, string> = { high: '🔴', medium: '🟡', low: '🟢' }
  return map[priority] || '⚪'
}

const getPriorityLabel = (priority: string) => {
  return TASK_PRIORITIES.find((item) => item.value === priority)?.label || priority
}
</script>

<template>
  <div class="tasks-dashboard">
    <div ref="listPanel" class="tasks-main" :class="{ 'keep-toolbar': keepToolbarPinned }">
      <div ref="toolbar" class="task-list-toolbar">
        <TaskListFilters :manual-sort="manualOrder.length > 0 && !savingOrder" @reset-order="saveManualOrder([])">
          <div class="controls-main-row">
            <button
              type="button"
              class="btn btn-primary create-task-btn"
              aria-label="Создать задачу"
              @click="openCreateModal"
              :title="`Создать задачу (${userStore.profile?.task_hotkey || 'Ctrl+Q'})`"
            >
              <svg class="btn-icon mobile-only" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>
              <span class="btn-text">+ Создать задачу</span>
            </button>
            <TaskSearch :result-count="total" />
          </div>
        </TaskListFilters>
      </div>
      <p v-if="store.error" role="alert">{{store.error}}</p>
      <div v-if="store.isLoading" style="text-align: center; padding: 2rem;">Загрузка...</div>
      
      <div v-else-if="filteredAndSortedTasks.length === 0" class="tasks-empty-state">
        <template v-if="isSearchActive">
          <strong>Совпадений не найдено</strong>
          <span>Измените запрос или активные фильтры.</span>
          <button type="button" class="empty-state-reset" @click="store.filters.searchQuery = ''">Очистить поиск</button>
        </template>
        <span v-else>Задач не найдено</span>
      </div>

      <draggable
        v-model="draggableTasks"
        item-key="id"
        :disabled="!orderReady || savingOrder"
        handle=".drag-handle"
        animation="200"
        ghost-class="ghost-task"
      >
        <template #item="{ element: task }">
          <div 
            class="task-item"
            :class="{ 'is-completed': task.status === 'completed' }"
          >
            <div class="drag-handle" title="Потяните для сортировки">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 8h16M4 16h16"/></svg>
            </div>
            <button type="button" class="task-date" popovertarget="task-date-picker"
              :title="'Изменить срок · ' + getFullDateTooltip(task.due_at)" :disabled="moving.has(task.id)"
              :aria-label="'Изменить срок. ' + formatDate(task.due_at)" @click="datePicker?.open(task, $event)">
              {{ formatDate(task.due_at) }}
              <svg v-if="task.recurrence_rule" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" title="Регулярная задача" style="vertical-align: text-bottom; margin-left: 4px; color: var(--color-text-light-2);"><path d="M17 1l4 4-4 4"/><path d="M3 11V9a4 4 0 014-4h14"/><path d="M7 23l-4-4 4-4"/><path d="M21 13v2a4 4 0 01-4 4H3"/></svg>
            </button>
            <div class="priority-wrapper">
              <button type="button" class="priority-dot" :popovertarget="'priority-' + task.id"
                :disabled="moving.has(task.id)" :title="getPriorityLabel(task.priority)"
                :aria-label="'Изменить приоритет. Сейчас ' + getPriorityLabel(task.priority)">
                {{ getPriorityIcon(task.priority) }}
              </button>
              <div :id="'priority-' + task.id" popover="auto" class="priority-menu"
                role="group" aria-label="Приоритет задачи" @beforetoggle="positionPriorities">
                <button v-for="option in TASK_PRIORITIES" :key="option.value" type="button"
                  class="priority-circle" :class="[option.value, { selected: task.priority === option.value }]"
                  :title="option.label" :aria-label="option.label" :aria-pressed="task.priority === option.value"
                  @click="changePriority(task, option.value)"></button>
              </div>
            </div>
            
            <div class="task-text-container">
              <div :id="`task-description-${task.id}`" class="task-text"><span v-if="task.status === 'cancelled'" class="cancelled-label">Отменена</span><svg v-if="task.shared" role="img" aria-label="Общая задача" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" style="vertical-align:-2px;margin-right:5px;color:#67ceba"><title>Общая задача</title><circle cx="9" cy="8" r="3.5"/><path d="M2 20v-1a7 6 0 0 1 14 0v1M16 5a3.5 3.5 0 0 1 0 6.5M18 14q4 1 4 6"/></svg>
                <template
                  v-for="(segment, index) in getHighlightedSegments(getVisibleTaskDescription(task))"
                  :key="`${task.id}-${index}`"
                >
                  <mark v-if="segment.isMatch" class="search-match">{{ segment.text }}</mark>
                  <template v-else>{{ segment.text }}</template>
                </template>
              </div>
              <details v-if="task.subtasks?.length" class="child-list" :open="expandedParents.has(task.id)"
                @toggle="($event.target as HTMLDetailsElement).open ? expandedParents.add(task.id) : expandedParents.delete(task.id)">
                <summary>Подзадачи · {{ task.subtasks.filter((t: Task) => t.status === 'completed').length }} из {{ task.subtasks.filter((t: Task) => t.status !== 'cancelled').length }}</summary>
                <div v-for="child in task.subtasks" :key="child.id">
                  <input type="checkbox" :aria-label="child.description" :checked="child.status === 'completed'"
                    :disabled="savingStatus.has(child.id) || child.status === 'cancelled'" @click.prevent="toggleStatus(child)" />
                  <button @click="openEditModal(child)" :class="{done:child.status !== 'pending'}">{{ child.status === 'cancelled' ? 'Отменена · ' : '' }}{{ child.description }}</button>
                </div>
              </details>
              <button v-if="task.has_images" type="button" class="action-icon" title="Открыть вложения" aria-label="Открыть вложения" @click.stop="openEditModal(task)">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6M8 13h8m-8 4h8"/></svg>
              </button>
              <button
                v-if="canToggleTaskDescription(task)"
                type="button"
                class="expand-text-btn"
                :aria-controls="`task-description-${task.id}`"
                :aria-expanded="expandedTasks.has(task.id)"
                :aria-label="expandedTasks.has(task.id) ? 'Свернуть описание задачи' : 'Показать описание задачи полностью'"
                :title="expandedTasks.has(task.id) ? 'Свернуть описание' : 'Показать полностью'"
                @click.stop="toggleTaskText(task.id)"
              >
                <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m6 6 6 5 6-5M6 13l6 5 6-5"/></svg>
              </button>
            </div>

            <div class="task-category" @click.stop>
              <button type="button" class="category-badge" :style="task.category ? getCategoryStyle(task.category.name) : undefined"
                :title="task.guest ? 'Перенос доступен владельцу проекта' : 'Изменить проект'"
                :disabled="task.guest || moving.has(task.id)" popovertarget="task-project-picker"
                aria-haspopup="listbox" @click="projectPicker?.open(task, $event)">
                {{ task.category?.name || 'Без проекта' }}<span v-if="!task.guest" aria-hidden="true">{{ moving.has(task.id) ? ' …' : ' ▾' }}</span>
              </button>
            </div>
            <div class="task-actions">
              <button class="action-icon" @click="openEditModal(task)" title="Редактировать">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 013 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>
              </button>
              <button class="action-icon complete status-action" :disabled="savingStatus.has(task.id)" :aria-busy="savingStatus.has(task.id)" @click="toggleStatus(task)" :title="task.status === 'pending' ? 'Завершить' : 'Вернуть'">
                <svg v-if="task.status === 'pending'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
                <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12a9 9 0 1018 0 9 9 0 00-18 0z"/><path d="M9 12l2 2 4-4"/></svg>
              </button>
            </div>
          </div>
        </template>
      </draggable>
      <button v-if="failed" class="btn btn-secondary" @click="loadPages('refresh')">Повторить загрузку</button>
      <div v-else-if="!loadingPage && store.tasks.length < total" ref="endOfList" class="task-page-slot"></div>
      <div v-else-if="loadingPage === 'more' && !store.isLoading" class="task-page-slot">
        <div class="task-page-loading" role="status">Загрузка…</div>
      </div>
    </div>

    <TaskDatePicker ref="datePicker" @choose="changeDueDate" @skip="updateSchedule($event, {skip_occurrence:true})" />
    <TaskProjectPicker ref="projectPicker" :projects="movableProjects" @choose="changeProject" />
    <Transition name="back-top">
      <button v-if="showBackToTop && !showTaskModal" type="button" class="back-to-top"
        title="Наверх" aria-label="В начало списка задач" @click="backToTop">
        <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 20V5m-7 7 7-7 7 7" />
        </svg>
      </button>
    </Transition>
    <TaskModal v-if="showTaskModal" :task-to-edit="editingTask" @close="showTaskModal = false" @saved="showTaskModal = false; loadPages('refresh')" @refresh="loadPages('refresh')"  />
  </div>
</template>
