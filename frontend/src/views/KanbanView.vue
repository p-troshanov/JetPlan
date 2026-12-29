<!-- frontend/src/views/KanbanView.vue -->
<!-- Собирает защищённую страницу канбана, общие фильтры и три режима группировки задач. -->
<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import WorkspaceHeader from '@/components/WorkspaceHeader.vue'
import KanbanBoard from '@/components/tasks/KanbanBoard.vue'
import TaskListFilters from '@/components/tasks/TaskListFilters.vue'
import TaskModal from '@/components/tasks/TaskModal.vue'
import { useTaskPages } from '@/useTaskPages'
import { useTasksStore } from '@/stores/tasks'
import { type KanbanMode } from '@/utils/taskPlanning'
import type { Task } from '@/types'
import '@/assets/tasks.css'
import '@/assets/kanban.css'

const store = useTasksStore()
const mode = ref<KanbanMode>('priority')
const showTaskModal = ref(false)
const editingTask = ref<Task | null>(null)
const boardError = ref<string | null>(null)
const referenceDate = ref(new Date())
let pollInterval: ReturnType<typeof setInterval> | undefined

const modes: Array<{ value: KanbanMode; label: string }> = [
  { value: 'priority', label: 'Приоритет' },
  { value: 'category', label: 'Проект' },
  { value: 'date', label: 'Дата' },
]

const { counts, total, endOfList, loadingPage, failed, loadPages, listPanel, toolbar, keepToolbarPinned } =
  useTaskPages('kanban', () => showTaskModal.value, () => mode.value)

const syncTasks = () => {
  referenceDate.value = new Date()
  if (!showTaskModal.value) {
    void store.fetchCategories()
    void loadPages('poll')
  }
}

const handleVisibilityChange = () => {
  if (document.visibilityState === 'visible') syncTasks()
}

onMounted(() => {
  void store.fetchCategories()
  void loadPages('reset')
  window.addEventListener('focus', syncTasks)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  pollInterval = setInterval(syncTasks, 10000)
})

onUnmounted(() => {
  window.removeEventListener('focus', syncTasks)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (pollInterval) clearInterval(pollInterval)
})

const openCreateModal = () => {
  editingTask.value = null
  showTaskModal.value = true
}

const openEditModal = (task: Task) => {
  editingTask.value = task
  showTaskModal.value = true
}

const closeTaskModal = () => {
  showTaskModal.value = false
  editingTask.value = null
}
</script>

<template>
  <main class="kanban-view">
    <WorkspaceHeader />

    <section ref="listPanel" class="kanban-shell tasks-dashboard" :class="{ 'keep-toolbar': keepToolbarPinned }" aria-label="Канбан">
      <div ref="toolbar" class="task-list-toolbar kanban-toolbar">
        <TaskListFilters board :date-board="mode === 'date'" :result-count="total" @create="openCreateModal">
          <div class="kanban-mode-switch" role="tablist" aria-label="Группировка канбана">
            <button
              v-for="item in modes"
              :key="item.value"
              :id="`kanban-mode-${item.value}`"
              type="button"
              role="tab"
              aria-controls="kanban-board"
              :aria-selected="mode === item.value"
              :class="{ active: mode === item.value }"
              @click="mode = item.value"
            >
              {{ item.label }}
            </button>
          </div>
        </TaskListFilters>
      </div>
      <p v-if="store.error" role="alert">{{ store.error }}</p>
      <div v-if="boardError" class="kanban-error" role="alert">
        <span>{{ boardError }}</span>
        <button type="button" aria-label="Закрыть сообщение" @click="boardError = null">×</button>
      </div>

      <div
        id="kanban-board"
        role="tabpanel"
        :aria-labelledby="`kanban-mode-${mode}`"
      >
        <div v-if="store.isLoading" class="kanban-loading" aria-live="polite">Загрузка задач…</div>
        <KanbanBoard
          v-else
          :mode="mode"
          :counts="counts"
          :reference-date="referenceDate"
          @edit="openEditModal"
          @refresh="loadPages('refresh')"
          @error="boardError = $event"
        />
      </div>
      <button v-if="failed" class="btn btn-secondary" @click="loadPages('refresh')">Повторить загрузку</button>
      <div v-else-if="!loadingPage && store.tasks.length < total" ref="endOfList" class="task-page-slot"></div>
      <div v-else-if="loadingPage === 'more'" class="task-page-slot">
        <div class="task-page-loading" role="status">Загрузка…</div>
      </div>
    </section>

    <TaskModal
      v-if="showTaskModal"
      :task-to-edit="editingTask"
      @close="closeTaskModal"
      @saved="closeTaskModal(); loadPages('refresh')"
      @refresh="loadPages('refresh')"
    />
  </main>
</template>
