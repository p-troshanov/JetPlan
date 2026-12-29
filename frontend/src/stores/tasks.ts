// frontend/src/stores/tasks.ts
// Хранит общую коллекцию задач, фильтры и безопасные операции обновления данных.
import { reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import type { Task, Category } from '../types'
import { createDefaultTaskFilters } from '../utils/taskPlanning'

export const useTasksStore = defineStore('tasks', () => {
  const tasks = ref<Task[]>([])
  const categories = ref<Category[]>([])
  const isLoading = ref(false)
  const error = ref<string | null>(null)
  const filters = reactive(createDefaultTaskFilters())

  const getHeaders = () => {
    return {
      'Content-Type': 'application/json'
    }
  }

  // Централизованная обработка 401 ошибки
  const handleUnauthorized = (status: number) => {
    if (status === 401) {
      localStorage.removeItem('access_token')
      window.location.reload()
    }
  }

  const getApiError = async (res: Response, fallback: string) => {
    try {
      const payload = await res.json()
      if (typeof payload?.detail === 'string') return payload.detail
    } catch {
      // Ответ без JSON обрабатывается единым пользовательским сообщением ниже.
    }
    return fallback
  }

  // === Проекты ===
  const fetchCategories = async (reportError = false) => {
    try {
      const res = await fetch('/api/categories', { headers: getHeaders() })
      handleUnauthorized(res.status)
      if (res.ok) {
        categories.value = await res.json()
      } else if (reportError) {
        throw new Error(await getApiError(res, 'Не удалось загрузить проекты'))
      }
    } catch (err) {
      if (reportError) throw err
      console.error('Error fetching categories:', err)
    }
  }

  const createCategory = async (name: string) => {
    const res = await fetch('/api/categories', {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ name, category_type: 'custom' })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      const newCat = await res.json()
      categories.value.push(newCat)
      return newCat
    }
    throw new Error(await getApiError(res, 'Не удалось создать проект'))
  }

  const updateCategory = async (id: string, name: string, notifications?: {notification_chat_id: string, notification_topic_input: string}, members?: string[]) => {
    const res = await fetch(`/api/categories/${id}`, {
      method: 'PUT',
      headers: getHeaders(),
      body: JSON.stringify({ name, members, ...notifications, revision: categories.value.find(c => c.id === id)?.revision })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      const updatedCat = await res.json()
      const index = categories.value.findIndex(c => c.id === id)
      if (index !== -1) {
        categories.value[index] = updatedCat
      }
      // Синхронизируем название проекта в уже загруженных задачах
      tasks.value.forEach(t => {
        if (t.category_id === id && t.category) {
          t.category.name = updatedCat.name
        }
      })
      return updatedCat
    }
    throw new Error(await getApiError(res, 'Не удалось изменить проект'))
  }

  const deleteCategory = async (id: string) => {
    const res = await fetch(`/api/categories/${id}`, {
      method: 'DELETE',
      headers: getHeaders(),
      body: JSON.stringify({ revision: categories.value.find(c => c.id === id)?.revision })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      categories.value = categories.value.filter(c => c.id !== id)
      // Очищаем удаленную проект у загруженных задач
      tasks.value.forEach(t => {
        if (t.category_id === id) {
          t.category_id = undefined
          t.category = undefined
        }
      })
    } else { throw new Error(await getApiError(res, 'Не удалось удалить проект')) }
  }

  // === Задачи ===
  const fetchTasks = async (isBackground = false) => {
    if (!isBackground) isLoading.value = true
    try {
      const res = await fetch('/api/tasks', { headers: getHeaders() })
      handleUnauthorized(res.status)
      if (res.ok) {
        tasks.value = await res.json()
        error.value = null
      } else {
        error.value = await getApiError(res, 'Не удалось загрузить задачи')
      }
    } catch (err) {
      error.value = 'Ошибка загрузки задач'
      console.error(err)
    } finally {
      if (!isBackground) isLoading.value = false
    }
  }

  const createTask = async (taskData: Partial<Task>) => {
    const res = await fetch('/api/tasks', {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ ...taskData, calendar_zone: Intl.DateTimeFormat().resolvedOptions().timeZone })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      const newTask = await res.json()
      tasks.value.push(newTask)
      return newTask
    }
    throw new Error(await getApiError(res, 'Не удалось создать задачу'))
  }

  const updateTask = async (id: string, taskData: Partial<Task> & { skip_occurrence?: boolean }, detach: string[] = []) => {
    const current = tasks.value.find(t => t.id === id)
    const transfer: {child_revisions?: Record<string,number>; detach_children?: string[]; share_children?: boolean} = {}
    const children = current?.subtasks ?? tasks.value.filter(t => t.parent_task_id === id)
    if (current && 'category_id' in taskData && (current.category_id || null) !== (taskData.category_id || null) && children.length) {
      const project = categories.value.find(c => c.id === taskData.category_id)
      if (project?.shared) {
        if (!window.confirm(`Участники проекта «${project.name}» увидят задачу, её подзадачи и вложения. Перенести?`)) {
          throw new Error('Перенос отменён.')
        }
        transfer.share_children = true
      }
      transfer.child_revisions = Object.fromEntries(children.map(t => [t.id, t.revision!]))
      transfer.detach_children = detach
    }
    const res = await fetch(`/api/tasks/${id}`, {
      method: 'PUT',
      headers: getHeaders(),
      body: JSON.stringify({ ...taskData, ...transfer, calendar_zone: Intl.DateTimeFormat().resolvedOptions().timeZone, revision: taskData.revision ?? tasks.value.find(t => t.id === id)?.revision })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      const updatedTask = await res.json()
      for (const child of children) {
        const revision = updatedTask.child_revisions?.[child.id]
        if (!revision) continue
        child.revision = revision
        if (detach.includes(child.id)) child.parent_task_id = null
        else {
          child.category_id = updatedTask.category_id
          child.category = updatedTask.category
          child.shared = updatedTask.shared
        }
      }
      const index = tasks.value.findIndex(t => t.id === id)
      if (index !== -1) {
        tasks.value[index] = { ...updatedTask, subtasks: tasks.value[index]?.subtasks?.filter(t => !detach.includes(t.id)) }
      }
      return updatedTask
    }
    throw new Error(await getApiError(res, 'Не удалось сохранить задачу'))
  }

  const applyLocalTaskPatch = (task: Task, taskData: Partial<Task>): Task => {
    const updatedTask = { ...task, ...taskData }

    if (Object.prototype.hasOwnProperty.call(taskData, 'category_id')) {
      if (taskData.category_id == null) {
        updatedTask.category_id = null
        updatedTask.category = null
      } else {
        const category = categories.value.find((item) => item.id === taskData.category_id)
        if (!category) throw new Error('Проект больше недоступна')
        updatedTask.category = category
      }
    }

    return updatedTask
  }

  const updateTaskOptimistically = async (id: string, taskData: Partial<Task>) => {
    const index = tasks.value.findIndex((task) => task.id === id)
    if (index === -1) throw new Error('Задача больше недоступна')

    const currentTask = tasks.value[index]!
    const previousTask: Task = {
      ...currentTask,
      category: currentTask.category ? { ...currentTask.category } : currentTask.category,
    }

    // Для переноса группы нужен исходный проект до ответа сервера.
    if ('category_id' in taskData && (currentTask.subtasks?.length || tasks.value.some(t => t.parent_task_id === id))) {
      return updateTask(id, taskData)
    }
    tasks.value[index] = applyLocalTaskPatch(currentTask, taskData)

    try {
      return await updateTask(id, taskData)
    } catch (requestError) {
      const rollbackIndex = tasks.value.findIndex((task) => task.id === id)
      if (rollbackIndex !== -1) tasks.value[rollbackIndex] = previousTask
      throw requestError
    }
  }

  const deleteTask = async (id: string, revision?: number) => {
    const res = await fetch(`/api/tasks/${id}`, {
      method: 'DELETE',
      headers: getHeaders(),
      body: JSON.stringify({ revision: revision ?? tasks.value.find(t => t.id === id)?.revision })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      tasks.value = tasks.value.filter(t => t.id !== id)
    } else { throw new Error(await getApiError(res, 'Не удалось удалить задачу')) }
  }

  const fetchManualTaskOrder = async (): Promise<string[]> => {
    const response = await fetch('/api/tasks/manual-order', { headers: getHeaders() })
    handleUnauthorized(response.status)
    if (!response.ok) throw new Error(await getApiError(response, 'Не удалось загрузить ручной порядок'))
    return (await response.json()).task_ids
  }

  const saveManualTaskOrder = async (taskIds: string[]): Promise<string[]> => {
    const response = await fetch('/api/tasks/manual-order', {
      method: 'PUT',
      headers: getHeaders(),
      body: JSON.stringify({ task_ids: taskIds }),
    })
    handleUnauthorized(response.status)
    if (!response.ok) throw new Error(await getApiError(response, 'Не удалось сохранить ручной порядок'))
    return (await response.json()).task_ids
  }

  const sendAiQuery = async (query: string, localTime: string) => {
    const res = await fetch('/api/tasks/ai', {
      method: 'POST',
      headers: getHeaders(),
      body: JSON.stringify({ query, local_time: localTime })
    })
    handleUnauthorized(res.status)
    if (res.ok) {
      return await res.json()
    }
    const errText = await res.text()
    try {
        const errJson = JSON.parse(errText)
        throw new Error(errJson.detail || 'Failed to process AI query')
    } catch (e) {
        throw new Error('Failed to process AI query')
    }
  }

  return {
    tasks, categories, isLoading, error, filters,
    fetchTasks, createTask, updateTask, updateTaskOptimistically, deleteTask, fetchManualTaskOrder, saveManualTaskOrder, sendAiQuery,
    fetchCategories, createCategory, updateCategory, deleteCategory
  }
})

