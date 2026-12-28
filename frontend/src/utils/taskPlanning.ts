// frontend/src/utils/taskPlanning.ts
// Содержит единые правила фильтрации, сортировки и календарного перемещения задач.
import type { Task } from '../types'

export const TASK_PRIORITIES = [
  { value: 'high', label: 'Высокий' },
  { value: 'medium', label: 'Средний' },
  { value: 'low', label: 'Низкий' },
] as const

export type TaskPriority = (typeof TASK_PRIORITIES)[number]['value']
export type TaskStatusFilter = 'pending' | 'completed' | 'all'
export type KanbanMode = 'priority' | 'category' | 'date'

export interface TaskFilters {
  searchQuery: string
  hideFutureTasks: boolean
  showOnlyOverdue: boolean
  selectedDate: string
  selectedCategoryId: string | ''
  selectedPriority: TaskPriority | ''
  selectedStatus: TaskStatusFilter
}

export interface TaskFilterOptions {
  includeCancelledInClosed?: boolean
  ignoreHideFuture?: boolean
  manualOrder?: readonly string[]
  now?: Date
}

export interface WeekDay {
  key: string
  label: string
  shortLabel: string
}

const priorityWeight: Record<string, number> = { high: 3, medium: 2, low: 1 }

export const createDefaultTaskFilters = (): TaskFilters => ({
  searchQuery: '',
  hideFutureTasks: true,
  showOnlyOverdue: false,
  selectedDate: '',
  selectedCategoryId: '',
  selectedPriority: '',
  selectedStatus: 'pending',
})

export const toLocalDateKey = (date: Date): string => {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

const startOfLocalDay = (date: Date): Date => {
  const result = new Date(date)
  result.setHours(0, 0, 0, 0)
  return result
}

const getTaskTimestamp = (task: Task): number => {
  const source = task.due_at || task.created_at
  const timestamp = new Date(/^\d{4}-\d{2}-\d{2}$/.test(source) ? source + 'T00:00:00' : source).getTime()
  return Number.isNaN(timestamp) ? 0 : timestamp
}

export const filterTasks = (
  tasks: Task[],
  filters: TaskFilters,
  options: TaskFilterOptions = {},
): Task[] => {
  let result = [...tasks]
  const now = options.now ? new Date(options.now) : new Date()
  const normalizedSearch = filters.searchQuery.trim().toLocaleLowerCase('ru-RU')

  if (filters.hideFutureTasks && !filters.showOnlyOverdue && !options.ignoreHideFuture) {
    const today = toLocalDateKey(now)
    result = result.filter((task) => !task.due_at || (task.start_date || getDueDateKey(task.due_at)) <= today)
  }

  if (filters.showOnlyOverdue) {
    result = result.filter((task) => (
      Boolean(task.due_at)
      && (task.due_date ? task.due_date < toLocalDateKey(now) : new Date(task.due_at as string).getTime() < now.getTime())
      && task.status !== 'completed' && task.status !== 'cancelled'
    ))
  }

  if (filters.selectedDate) {
    result = result.filter((task) => (
      Boolean(task.due_at)
      && getDueDateKey(task.due_at as string) === filters.selectedDate
    ))
  }

  if (filters.selectedCategoryId !== '') {
    result = result.filter((task) => task.category_id === filters.selectedCategoryId)
  }

  if (filters.selectedPriority) {
    result = result.filter((task) => task.priority === filters.selectedPriority)
  }

  if (filters.selectedStatus !== 'all') {
    result = result.filter((task) => task.status === filters.selectedStatus ||
      (options.includeCancelledInClosed && filters.selectedStatus === 'completed' && task.status === 'cancelled'))
  }

  if (normalizedSearch) {
    result = result.filter((task) => (
      task.description.toLocaleLowerCase('ru-RU').includes(normalizedSearch)
    ))
  }

  const ranks = new Map((options.manualOrder ?? []).map((id, rank) => [id, rank]))
  return result.sort((left, right) => {
    const manualDifference = (ranks.get(left.id) ?? ranks.size) - (ranks.get(right.id) ?? ranks.size)
    if (manualDifference) return manualDifference
    const datedDifference = Number(Boolean(right.due_at)) - Number(Boolean(left.due_at))
    if (datedDifference) return datedDifference
    const dateDifference = getTaskTimestamp(right) - getTaskTimestamp(left)
    if (dateDifference !== 0) return dateDifference
    return (priorityWeight[right.priority] || 0) - (priorityWeight[left.priority] || 0)
  })
}

export const buildWeekDays = (startDate: Date = new Date()): WeekDay[] => {
  const start = startOfLocalDay(startDate)

  const relativeLabels = ['Вчера', 'Сегодня', 'Завтра', 'Послезавтра']
  return Array.from({ length: 6 }, (_, index) => {
    const date = new Date(start)
    date.setDate(start.getDate() + index - 1)

    return {
      key: toLocalDateKey(date),
      label: relativeLabels[index] ?? date.toLocaleDateString('ru-RU', { weekday: 'long' }),
      shortLabel: date.toLocaleDateString('ru-RU', { day: '2-digit', month: 'short' }),
    }
  })
}

export const moveDueAtToLocalDate = (
  currentDueAt: string | null | undefined,
  targetDateKey: string,
): string => {
  if (!currentDueAt || /^\d{4}-\d{2}-\d{2}$/.test(currentDueAt)) return targetDateKey
  const [year, month, day] = targetDateKey.split('-').map(Number)
  if (!year || !month || !day) throw new Error('Некорректная дата назначения')

  const current = currentDueAt ? new Date(currentDueAt) : null
  const hasCurrentTime = current !== null && !Number.isNaN(current.getTime())
  const target = new Date(
    year,
    month - 1,
    day,
    hasCurrentTime ? current.getHours() : 9,
    hasCurrentTime ? current.getMinutes() : 0,
    hasCurrentTime ? current.getSeconds() : 0,
    hasCurrentTime ? current.getMilliseconds() : 0,
  )

  if (toLocalDateKey(target) !== targetDateKey) throw new Error('Некорректная дата назначения')
  return target.toISOString()
}

export const getDueDateKey = (dueAt: string): string => {
  if (/^\d{4}-\d{2}-\d{2}$/.test(dueAt)) return dueAt
  return toLocalDateKey(new Date(dueAt))
}
