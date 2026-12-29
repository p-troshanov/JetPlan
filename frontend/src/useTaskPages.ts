import { onUnmounted, ref, watch } from 'vue'
import type { KanbanMode } from '@/utils/taskPlanning'
import { useTasksStore } from '@/stores/tasks'

export function useTaskPages(view: 'list' | 'kanban', busy: () => boolean, boardMode?: () => KanbanMode) {
  const store = useTasksStore()
  const manualOrder = ref<string[]>([])
  const orderReady = ref(false)
  const counts = ref<Record<string, number>>({})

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
    if (disposed || ((mode === 'more' || mode === 'poll') && (loadingPage.value || searchTimer || busy()))) return
    controller?.abort()
    const request = new AbortController()
    controller = request
    const filters = { ...store.filters }
    const grouping = boardMode?.()
    if (grouping === 'date') filters.hideFutureTasks = false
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
          body: JSON.stringify({ view, mode: grouping, filters, zone, offset: rows.length, version }), signal: request.signal,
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
        counts.value = data.counts ?? {}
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

  watch(() => ({ ...store.filters, grouping: boardMode?.() }), (next, previous) => {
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

  onUnmounted(() => {
    disposed = true
    controller?.abort()
    clearTimeout(searchTimer)
    observer.disconnect()
    store.isLoading = false
  })

  return { counts, manualOrder, orderReady, total, endOfList, loadingPage, failed, loadPages,
    listPanel, toolbar, keepToolbarPinned, disposed: () => disposed }
}
