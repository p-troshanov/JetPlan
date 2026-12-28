<!-- frontend/src/components/tasks/TaskProjectPicker.vue -->
<!-- Общее меню быстрого переноса задач между проектами. -->
<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref } from 'vue'
import type { Category, Task } from '@/types'
import { filterTaskCategories } from '@/utils/categorySearch'

const props = defineProps<{ projects: Category[] }>()
const emit = defineEmits<{ choose: [task: Task, project: string | null] }>()
const panel = ref<HTMLElement>()
const input = ref<HTMLInputElement>()
const task = ref<Task>()
const query = ref('')
const active = ref(0)
let trigger: HTMLElement | undefined
const options = computed(() => {
  const all: Category[] = [{ id: '', name: 'Без проекта', category_type: 'none', user_id: '' }, ...props.projects]
  return filterTaskCategories(all, query.value)
})

function position() {
  const menu = panel.value
  if (!menu?.matches(':popover-open') || !trigger) return
  if (!trigger.isConnected) return menu.hidePopover()
  const rect = trigger.getBoundingClientRect()
  const view = window.visualViewport
  const top = view?.offsetTop ?? 0
  const bottom = top + (view?.height ?? innerHeight)
  const above = rect.top - top - 14
  const below = bottom - rect.bottom - 14
  if (rect.bottom < top || rect.top > bottom) return menu.hidePopover()
  const up = below < 300 && above > below
  const space = Math.min(344, Math.max(above, below, 160), bottom - top - 16)
  menu.style.maxHeight = space + 'px'
  menu.style.left = Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8)) + 'px'
  const y = up ? rect.top - 6 - menu.offsetHeight : rect.bottom + 6
  menu.style.top = Math.max(top + 8, Math.min(y, bottom - menu.offsetHeight - 8)) + 'px'
}
function reveal() {
  panel.value?.querySelector('.highlight')?.scrollIntoView({ block: 'nearest' })
}
function open(row: Task, event: MouseEvent) {
  trigger = event.currentTarget as HTMLElement
  task.value = row
  query.value = ''
  active.value = Math.max(0, options.value.findIndex(p => p.id === (row.category_id || '')))
}
function move(step: number) {
  const n = options.value.length
  if (!n) return
  active.value = (active.value + step + n) % n
  nextTick(reveal)
}
function choose(index: number) {
  const project = options.value[index]
  if (!project || !task.value) return
  panel.value?.hidePopover()
  trigger?.focus({ preventScroll: true })
  emit('choose', task.value, project.id || null)
}
function toggle() {
  if (panel.value?.matches(':popover-open')) {
    position()
    input.value?.focus({ preventScroll: true })
    reveal()
    window.addEventListener('scroll', position)
    window.visualViewport?.addEventListener('resize', position)
  } else detach()
}
function detach() {
  window.removeEventListener('scroll', position)
  window.visualViewport?.removeEventListener('resize', position)
  trigger = undefined
}
onUnmounted(detach)
defineExpose({ open })
</script>

<template>
  <div id="task-project-picker" ref="panel" popover="auto" @toggle="toggle" @keydown.stop>
    <div class="find">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>
      </svg>
      <input ref="input" v-model="query" type="text" role="combobox" aria-label="Найти проект" placeholder="Найти проект"
        autocomplete="off" aria-expanded="true" aria-controls="row-projects" :aria-activedescendant="options.length ? 'row-project-' + active : undefined"
        @input="active = 0; nextTick(() => { position(); reveal() })" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)"
        @keydown.enter.prevent="!$event.isComposing && choose(active)" @keydown.tab="panel?.hidePopover()" />
    </div>
    <div id="row-projects" role="listbox" aria-label="Проекты">
      <div v-for="(project, i) in options" :id="'row-project-' + i" :key="project.id" role="option"
        :aria-selected="project.id === (task?.category_id || '')" :class="{ highlight: active === i }"
        @mousemove="active = i" @mousedown.prevent @click="choose(i)">
        <span>{{ project.name }}</span><small v-if="project.shared">Общий</small>
        <svg v-if="project.id === (task?.category_id || '')" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <path d="m4 12 5 5L20 6"/>
        </svg>
      </div>
    </div>
    <p v-if="!options.length" role="status">Проектов не найдено</p>
  </div>
</template>

<style scoped>
#task-project-picker {
  position:fixed; inset:auto; margin:0; width:min(312px,calc(100vw - 16px)); padding:8px;
  color:var(--color-text); background:var(--color-background-soft); border:1px solid var(--color-border-hover);
  border-radius:12px; box-shadow:0 10px 32px #0006; font-size:14px; overflow:hidden;
}
#task-project-picker:popover-open { display:flex; flex-direction:column; gap:6px }
.find,[role=option] { display:flex; align-items:center; gap:9px; padding:8px 10px; min-height:40px; border-radius:7px }
.find { background:var(--color-background); border:1px solid var(--color-border); flex:none }
.find:focus-within { border-color:#54b89a }
input { background:none; color:inherit; border:0; outline:0; min-width:0; flex:1; font:inherit; font-size:16px }
[role=listbox] { overflow-y:auto; overscroll-behavior:contain }
[role=option] { cursor:pointer; line-height:1.35 }
span { flex:1; overflow-wrap:anywhere }
small { padding:2px 6px; border-radius:5px; background:#ffffff0d; color:var(--color-text); font-size:11px }
.highlight { background:var(--color-background-mute) }
[aria-selected=true] { color:#8cecc8 }
[aria-selected=true].highlight { background:#204e40 }
p { padding:10px; text-align:center }
</style>
