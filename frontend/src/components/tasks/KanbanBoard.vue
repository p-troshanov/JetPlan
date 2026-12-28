<!-- frontend/src/components/tasks/KanbanBoard.vue -->
<!-- Группирует задачи по режиму канбана и поддерживает перетаскивание и действия с карточками. -->
<script setup lang="ts">
import { savingStatus, saveStatus } from '@/taskFeedback'
import { computed, ref } from 'vue'
import draggable from 'vuedraggable'
import { useTasksStore } from '@/stores/tasks'
import type { Task } from '@/types'
import {
  TASK_PRIORITIES,
  buildWeekDays,
  filterTasks,
  getDueDateKey,
  moveDueAtToLocalDate,
  type KanbanMode,
  type TaskPriority,
} from '@/utils/taskPlanning'

interface KanbanColumn {
  key: string
  title: string
  subtitle?: string
  acceptsDrop: boolean
  tasks: Task[]
}

interface DragEvent {
  item: HTMLElement
}

const props = defineProps<{
  mode: KanbanMode
  referenceDate: Date
}>()

const emit = defineEmits<{
  edit: [task: Task]
  error: [message: string | null]
}>()

const store = useTasksStore()
const pendingTaskIds = ref<Set<string>>(new Set())
const weekDays = computed(() => buildWeekDays(props.referenceDate))

const visibleTasks = computed(() => filterTasks(store.tasks, store.filters, {
  ignoreHideFuture: props.mode === 'date',
}))

const getTaskColumnKey = (task: Task): string => {
  if (props.mode === 'priority') {
    const priority = TASK_PRIORITIES.some((item) => item.value === task.priority)
      ? task.priority
      : 'medium'
    return `priority:${priority}`
  }

  if (props.mode === 'category') {
    const hasOwnedCategory = store.categories.some((category) => category.id === task.category_id)
    return hasOwnedCategory ? `category:${task.category_id}` : 'category:none'
  }

  if (!task.due_at) return 'date:none'
  const dateKey = getDueDateKey(task.due_at)
  return weekDays.value.some((day) => day.key === dateKey) ? `date:${dateKey}` : 'date:outside'
}

const columnDefinitions = computed<Omit<KanbanColumn, 'tasks'>[]>(() => {
  if (props.mode === 'priority') {
    return TASK_PRIORITIES.map((priority) => ({
      key: `priority:${priority.value}`,
      title: priority.label,
      subtitle: 'приоритет',
      acceptsDrop: true,
    }))
  }

  if (props.mode === 'category') {
    return [
      { key: 'category:none', title: 'Без проекта', subtitle: 'входящие', acceptsDrop: true },
      ...store.categories.map((category) => ({
        key: `category:${category.id}`,
        title: category.name,
        subtitle: 'проект',
        acceptsDrop: true,
      })),
    ]
  }

  return [
    { key: 'date:none', title: 'Без даты', subtitle: 'можно запланировать', acceptsDrop: true },
    ...weekDays.value.map((day) => ({
      key: `date:${day.key}`,
      title: day.label,
      subtitle: day.shortLabel,
      acceptsDrop: true,
    })),
    { key: 'date:outside', title: 'Вне диапазона', subtitle: 'перенесите в ближайшие дни', acceptsDrop: false },
  ]
})

const columns = computed<KanbanColumn[]>(() => columnDefinitions.value.map((column) => ({
  ...column,
  tasks: visibleTasks.value.filter((task) => getTaskColumnKey(task) === column.key),
})))

const getMovePatch = (task: Task, targetKey: string): Partial<Task> => {
  const [kind, value] = targetKey.split(':')

  if (kind === 'priority') {
    const priority = value as TaskPriority
    if (!TASK_PRIORITIES.some((item) => item.value === priority)) {
      throw new Error('Неизвестный приоритет')
    }
    return { priority }
  }

  if (kind === 'category') {
    if (value === 'none') return { category_id: null }
    const categoryId = value
    if (!store.categories.some((category) => category.id === categoryId)) {
      throw new Error('Проект больше недоступна')
    }
    return { category_id: categoryId }
  }

  if (kind === 'date') {
    if (value === 'none') return { due_at: null }
    if (value === 'outside') throw new Error('Колонка «Вне диапазона» доступна только для просмотра')
    if (!value) throw new Error('Некорректная дата назначения')
    return { due_at: moveDueAtToLocalDate(task.due_at, value) }
  }

  throw new Error('Неизвестное назначение')
}

const runTaskAction = async (task: Task, action: () => Promise<unknown>, fallback: string) => {
  if (pendingTaskIds.value.has(task.id)) return

  const nextPending = new Set(pendingTaskIds.value)
  nextPending.add(task.id)
  pendingTaskIds.value = nextPending
  emit('error', null)

  try {
    await action()
  } catch (error) {
    emit('error', error instanceof Error ? error.message : fallback)
  } finally {
    const remaining = new Set(pendingTaskIds.value)
    remaining.delete(task.id)
    pendingTaskIds.value = remaining
  }
}

const handleDrop = (event: DragEvent, targetKey: string) => {
  const taskId = event.item.dataset.taskId
  const task = store.tasks.find((item) => item.id === taskId)
  if (task && getTaskColumnKey(task) !== targetKey) {
    void runTaskAction(task, () => store.updateTaskOptimistically(task.id, getMovePatch(task, targetKey)),
      'Не удалось переместить задачу')
  }
}

const completeTask = (task: Task) => {
  if (task.status !== 'pending') return
  void runTaskAction(task, () => saveStatus(task.id, task.description, () => store.updateTask(task.id, { status: 'completed' })),
    'Не удалось завершить задачу')
}

const formatTaskDate = (dueAt?: string | null) => {
  if (!dueAt) return 'Без даты'
  if (/^\d{4}-\d{2}-\d{2}$/.test(dueAt)) return new Date(dueAt+'T00:00:00').toLocaleDateString('ru-RU')
  return new Date(dueAt).toLocaleString('ru-RU', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const getPriorityLabel = (priority: string) => (
  TASK_PRIORITIES.find((item) => item.value === priority)?.label || priority
)
</script>

<template>
  <div class="kanban-scroll" :class="`kanban-${mode}`">
    <section
      v-for="column in columns"
      :key="`${mode}-${column.key}`"
      class="kanban-column"
      :class="{ 'is-readonly': !column.acceptsDrop }"
      :aria-labelledby="`kanban-column-${column.key.replace(':', '-')}`"
    >
      <header class="kanban-column-header">
        <div>
          <h2 :id="`kanban-column-${column.key.replace(':', '-')}`">{{ column.title }}</h2>
          <span>{{ column.subtitle }}</span>
        </div>
        <span class="kanban-count" :aria-label="`Задач: ${column.tasks.length}`">{{ column.tasks.length }}</span>
      </header>

      <draggable
        :list="column.tasks"
        item-key="id"
        class="kanban-column-body"
        :class="{ 'is-empty': column.tasks.length === 0 }"
        :group="{ name: `jetplan-${mode}`, pull: true, put: column.acceptsDrop }"
        :sort="false"
        handle=".kanban-drag-handle"
        ghost-class="kanban-card-ghost"
        chosen-class="kanban-card-chosen"
        :animation="180"
        :delay="120"
        :delay-on-touch-only="true"
        @add="handleDrop($event, column.key)"
      >
        <template #item="{ element: task }">
          <article
            class="kanban-card"
            :class="{ 'is-completed': task.status === 'completed', 'is-pending': pendingTaskIds.has(task.id) }"
            :data-task-id="task.id"
            :aria-busy="pendingTaskIds.has(task.id)"
          >
            <div class="kanban-card-topline">
              <button class="kanban-drag-handle" type="button" :disabled="pendingTaskIds.has(task.id)" title="Перетащить задачу" aria-label="Перетащить задачу">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
                  <circle cx="9" cy="6" r="1"></circle><circle cx="15" cy="6" r="1"></circle>
                  <circle cx="9" cy="12" r="1"></circle><circle cx="15" cy="12" r="1"></circle>
                  <circle cx="9" cy="18" r="1"></circle><circle cx="15" cy="18" r="1"></circle>
                </svg>
              </button>
              <span class="kanban-priority-badge" :class="`priority-${task.priority}`">
                {{ getPriorityLabel(task.priority) }}
              </span>
            </div>

            <p class="kanban-card-title" :title="task.description">{{ task.description }}</p>

            <div class="kanban-card-meta">
              <span v-if="task.status === 'cancelled'" class="cancelled-label">Отменена</span>
              <span>{{ formatTaskDate(task.due_at) }}</span>
              <span>{{ task.category?.name || 'Без проекта' }}</span>
            </div>

            <div class="kanban-card-actions">
              <button
                class="kanban-card-action"
                type="button"
                title="Редактировать задачу"
                :aria-label="`Редактировать задачу «${task.description}»`"
                :disabled="pendingTaskIds.has(task.id)"
                @click="emit('edit', task)"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M12 20h9M16 4a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z" />
                </svg>
              </button>
              <button
                v-if="task.status === 'pending'"
                class="kanban-card-action status-action"
                :aria-busy="savingStatus.has(task.id)"
                type="button"
                title="Отметить выполненной"
                :aria-label="`Отметить задачу «${task.description}» выполненной`"
                :disabled="pendingTaskIds.has(task.id)"
                @click="completeTask(task)"
              >
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="m4 12 5 5L20 6" />
                </svg>
              </button>
            </div>
          </article>
        </template>

        <template #footer>
          <div v-if="column.tasks.length === 0" class="kanban-column-empty">
            {{ column.acceptsDrop ? 'Перетащите задачу сюда' : 'Задач вне недели нет' }}
          </div>
        </template>
      </draggable>
    </section>
  </div>
</template>
