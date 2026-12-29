<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { Task } from '@/types'
import type { KanbanMode } from '@/utils/taskPlanning'

const props = defineProps<{
  mode: KanbanMode
  targets: { key: string; title: string; subtitle?: string; acceptsDrop: boolean }[]
}>()
const emit = defineEmits<{ move: [task: Task, key: string, label: string] }>()
const sheet = ref<HTMLDialogElement>()
const list = ref<HTMLElement>()
const task = ref<Task>()
const current = ref('')
const hover = ref('')
const dragging = ref(false)
const point = ref({ x: 0, y: 0 })
const choices = computed(() => props.targets.filter(t => t.acceptsDrop))
const labels = { priority: 'Приоритет', category: 'Проект', date: 'Дата' }
let press: { x: number; y: number; timer: number } | undefined
let frame = 0

function reset() {
  clearTimeout(press?.timer)
  press = undefined
  cancelAnimationFrame(frame)
  dragging.value = false
  hover.value = ''
  task.value = undefined
}
function cancel() {
  sheet.value?.close()
  reset()
}
function open(item: Task, key: string) {
  task.value = item
  current.value = key
  sheet.value?.showModal()
  if (list.value) list.value.scrollTop = 0
}
function choose(key: string) {
  const item = task.value
  const destination = choices.value.find(t => t.key === key)
  cancel()
  if (item && destination && key !== current.value) emit('move', item, key, destination.title)
}
function start(event: TouchEvent, item: Task, key: string) {
  if (event.touches.length !== 1) return cancel()
  if ((event.target as Element).closest('.kanban-card-actions')) return
  const finger = event.touches[0]!
  const x = finger.clientX, y = finger.clientY
  press = { x, y, timer: window.setTimeout(() => {
    point.value = { x, y }
    open(item, key)
  }, 380) }
}
function targetAt(x: number, y: number) {
  return document.elementFromPoint(x, y)?.closest<HTMLButtonElement>('[data-move-key]:enabled')?.dataset.moveKey || ''
}
function track() {
  const { x, y } = point.value
  const box = list.value!.getBoundingClientRect()
  if (y >= box.top && y <= box.bottom && x >= box.left && x <= box.right) {
    if (y > box.bottom - 24) list.value!.scrollTop += 5
    else if (y < box.top + 24) list.value!.scrollTop -= 5
  }
  hover.value = targetAt(x, y)
  frame = requestAnimationFrame(track)
}
function move(event: TouchEvent) {
  if (!press) return
  if (event.touches.length !== 1 || !event.cancelable) return cancel()
  const finger = event.touches[0]!
  const x = finger.clientX, y = finger.clientY
  const distance = Math.hypot(x - press.x, y - press.y)
  if (!task.value) {
    if (distance > 8) reset()
    return
  }
  event.preventDefault()
  point.value = { x, y }
  if (!dragging.value && distance > 8) {
    dragging.value = true
    track()
  }
}
function end(event: TouchEvent) {
  if (!press) return
  clearTimeout(press.timer)
  press = undefined
  if (!task.value) return
  if (event.cancelable) event.preventDefault()
  if (dragging.value) {
    const finger = event.changedTouches[0]!
    choose(targetAt(finger.clientX, finger.clientY))
  }
}
watch(() => props.mode, cancel)
onBeforeUnmount(cancel)
defineExpose({ open, start, move, end, cancel })
</script>

<template>
  <dialog ref="sheet" aria-labelledby="move-title" @cancel.prevent="cancel" @click.self="cancel">
    <div class="surface">
      <header>
        <div>
          <strong id="move-title">{{ labels[mode] }}</strong>
          <p>{{ task?.description }}</p>
        </div>
        <button type="button" class="close" aria-label="Отменить перенос" @click="cancel">×</button>
      </header>
      <div ref="list" class="choices" :class="mode">
        <button v-for="dest in choices" :key="dest.key" type="button" :data-move-key="dest.key"
          :class="{ over: hover === dest.key }" :disabled="dest.key === current" @click="choose(dest.key)">
          <span>{{ dest.title }}</span>
          <small v-if="dest.subtitle">{{ dest.subtitle }}</small>
        </button>
      </div>
      <div v-if="dragging" aria-hidden="true" class="preview"
        :style="{ left: point.x + 'px', top: point.y + 'px' }">{{ task?.description }}</div>
    </div>
  </dialog>
</template>

<style scoped>
dialog {
  position:fixed; inset:auto 0 0; width:min(100%,560px); max-width:none; max-height:none;
  padding:0; border:0; background:transparent; color:var(--color-text); margin:0 auto; overflow:visible;
}
dialog::backdrop { background:#050b0a88 }
:global(html:has(dialog[aria-labelledby="move-title"][open])) { overflow:hidden }
.surface {
  padding:10px 12px max(16px,env(safe-area-inset-bottom)); border:1px solid var(--color-border);
  border-radius:18px 18px 0 0; background:var(--color-background-soft); box-shadow:0 -8px 40px #0003;
}
header { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:12px }
header div { min-width:0 }
strong { color:var(--color-heading); font-weight:600 }
p, .preview { font-size:14px; white-space:nowrap; text-overflow:ellipsis; overflow:hidden }
button {
  background:var(--color-background); border:1px solid var(--color-border); color:inherit;
  font:inherit; font-size:14px; border-radius:10px; min-height:56px; padding:6px; overflow-wrap:anywhere;
}
.close { flex:none; width:44px; min-height:44px; font-size:24px; background:none; border:none }
.choices { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; max-height:52dvh; overflow:auto; overscroll-behavior:contain }
.category { grid-template-columns:repeat(2,minmax(0,1fr)) }
small { display:block; opacity:.8 }
.priority button::before { content:''; display:block; width:9px; height:9px; border-radius:50%; margin:0 auto 5px; background:var(--dot,#ffca28) }
[data-move-key="priority:high"]::before { --dot:#ef5350 }
[data-move-key="priority:low"]::before { --dot:#66bb6a }
button:disabled { opacity:.58; border-style:dashed }
button:disabled span::before { content:'✓ ' }
button.over { background:#205a48; color:#e7fff7; border-color:#78e6bc; box-shadow:inset 0 0 0 1px #78e6bc }
.preview {
  position:fixed; pointer-events:none; transform:translate(-50%,-180%); max-width:48vw;
  border:1px solid #78e6bc; background:#193b31; border-radius:9px; padding:5px 10px; color:#effff9;
}
</style>
