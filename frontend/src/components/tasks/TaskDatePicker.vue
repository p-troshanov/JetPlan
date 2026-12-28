<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref } from 'vue'
import { getDueDateKey, toLocalDateKey } from '@/utils/taskPlanning'
import type { Task } from '@/types'

const emit = defineEmits<{ skip: [task: Task]; choose: [task: Task, date: string, time?: string] }>()
const panel = ref<HTMLElement>()
const task = ref<Task>()
const today = ref('')
const selected = ref('')
const clock = ref<HTMLInputElement>()
const time = ref('')
const error = ref('')
let originalTime = ''
const cursor = ref(new Date())
let trigger: HTMLElement | undefined

function offset(value: Date, days: number) {
  const d = new Date(value)
  d.setDate(d.getDate() + days)
  return d
}
const tomorrow = computed(() => toLocalDateKey(offset(new Date(today.value+'T12:00'),1)))
const days = computed(() => {
  const first = new Date(cursor.value)
  first.setDate(1)
  const start = offset(first, -(first.getDay()+6)%7)
  return Array.from({length:42}, (_,i) => {
    const d = offset(start,i)
    return { key:toLocalDateKey(d), number:d.getDate(), outside:d.getMonth()!==first.getMonth(),
      label:d.toLocaleDateString('ru-RU',{dateStyle:'full'}) }
  })
})
function position() {
  const el=panel.value
  if (!el?.matches(':popover-open') || !trigger) return
  const r=trigger.getBoundingClientRect()
  if (!trigger.isConnected || r.bottom<0 || r.top>innerHeight) return el.hidePopover()
  const top = r.bottom+6+el.offsetHeight>innerHeight && r.top>innerHeight-r.bottom
    ? r.top-el.offsetHeight-6 : r.bottom+6
  el.style.top=Math.max(8,Math.min(top,innerHeight-el.offsetHeight-8))+'px'
  el.style.left=Math.max(8,Math.min(r.left,innerWidth-el.offsetWidth-8))+'px'
}
function focusDay() {
  panel.value?.querySelector<HTMLButtonElement>('[tabindex="0"]')?.focus({preventScroll:true})
}
function open(row:Task,event:MouseEvent) {
  trigger=event.currentTarget as HTMLElement
  task.value=row
  today.value=toLocalDateKey(new Date())
  selected.value=row.due_at ? getDueDateKey(row.due_at) : ''
  const due = row.due_at && row.due_at.length>10 ? new Date(row.due_at) : null
  originalTime = due ? [due.getHours(),due.getMinutes()].map(n=>String(n).padStart(2,'0')).join(':') : ''
  time.value=originalTime
  error.value=''
  const fallback=row.start_date && row.start_date>today.value ? row.start_date : today.value
  cursor.value=new Date((selected.value || fallback)+'T12:00')
}
function toggle() {
  if (!panel.value?.matches(':popover-open')) return detach()
  position()
  focusDay()
  window.addEventListener('scroll',position)
  window.addEventListener('resize',position)
}
function detach() {
  window.removeEventListener('scroll',position)
  window.removeEventListener('resize',position)
}
function month(step:number) {
  const d=new Date(cursor.value)
  d.setMonth(d.getMonth()+step,1)
  if (d.getFullYear()<1000 || d.getFullYear()>9999) return
  const min=task.value?.start_date
  const last=new Date(d)
  last.setMonth(d.getMonth()+1,0)
  if (min && toLocalDateKey(last)<min) return
  cursor.value=min && toLocalDateKey(d)<min ? new Date(min+'T12:00') : d
}
function navigate(e:KeyboardEvent) {
  if (e.target===clock.value) return
  const delta:Record<string,number>={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7}
  const step=delta[e.key]
  if (!step) return
  e.preventDefault()
  const target=offset(cursor.value,step)
  if (target.getFullYear()<1000 || target.getFullYear()>9999 || toLocalDateKey(target)<(task.value?.start_date || '')) return
  cursor.value=target
  nextTick(focusDay)
}
function choose(key:string) {
  if (!key) return
  if (clock.value?.validity.badInput || (!time.value && originalTime)) {
    error.value='Укажи время полностью.'
    clock.value?.focus()
    return
  }
  const changed=time.value!==originalTime
  if (time.value) {
    const local=new Date(key+'T'+time.value)
    if (toLocalDateKey(local)!==key || local.getHours()!==Number(time.value.slice(0,2))) {
      error.value='Такого времени в этот день нет.'
      return
    }
  }
  panel.value?.hidePopover()
  trigger?.focus({preventScroll:true})
  if (task.value && (changed || key!==selected.value)) emit('choose',task.value,key,changed ? time.value : undefined)
}
function skip() {
  if (!task.value) return
  panel.value?.hidePopover()
  trigger?.focus({preventScroll:true})
  emit('skip',task.value)
}
onUnmounted(detach)
defineExpose({open})
</script>
<template>
  <div id="task-date-picker" ref="panel" popover="auto" role="dialog" aria-label="Срок выполнения" @toggle="toggle" @keydown.stop="navigate">
    <div class="month">
      <button aria-label="Предыдущий месяц" @click="month(-1)">‹</button>
      <strong aria-live="polite">{{cursor.toLocaleDateString('ru-RU',{month:'long',year:'numeric'})}}</strong>
      <button aria-label="Следующий месяц" @click="month(1)">›</button>
    </div>
    <div class="days">
      <small v-for="name in ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']" :key="name">{{name}}</small>
      <button v-for="d in days" :key="d.key" :data-date="d.key" :aria-label="d.label"
        :disabled="d.key < (task?.start_date || '')" :aria-pressed="selected===d.key"
        :tabindex="d.key===toLocalDateKey(cursor) ? 0 : -1" :class="{outside:d.outside,today:d.key===today}"
        @click="choose(d.key)">{{d.number}}</button>
    </div>
    <div class="quick">
      <button :disabled="today < (task?.start_date || '')" @click="choose(today)">Сегодня</button>
      <button :disabled="tomorrow < (task?.start_date || '')" @click="choose(tomorrow)">Завтра</button>
    </div>
    <div class="time-row">
      <label for="quick-time">Время</label>
      <input id="quick-time" ref="clock" type="time" v-model="time" @input="error=''" @keydown.enter.prevent="choose(selected)" />
      <button v-if="selected" :disabled="!time || time===originalTime" @click="choose(selected)">Сохранить</button>
      <small v-else>Выбери день</small>
    </div>
    <button v-if="task?.recurrence_rule && task.status==='pending'" class="skip" type="button"
      title="Перейти к следующему сроку без отметки о выполнении" @click="skip">Пропустить повтор</button>
    <div v-if="error" role="alert">{{error}}</div>
  </div>
</template>
<style scoped>
#task-date-picker {position:fixed;inset:auto;margin:0;padding:10px;width:min(290px,calc(100vw - 16px));max-height:calc(100dvh - 16px);background:var(--color-background-soft);color:var(--color-heading);border:1px solid var(--color-border);border-radius:12px;box-shadow:0 12px 40px #0007;font-size:14px}
.month,.quick {display:flex;align-items:center;justify-content:space-between;gap:8px}
.month strong {font-weight:600}
.month strong::first-letter {text-transform:uppercase}
.days {display:grid;grid-template-columns:repeat(7,1fr);gap:2px;text-align:center}
small {padding:5px 0;color:#9daaa5}
button {border:0;border-radius:7px;min-height:34px;background:none;color:inherit;cursor:pointer;font:inherit}
.month button {width:34px;font-size:22px}
.outside {color:#98a59f}
.today {box-shadow:inset 0 0 0 1px #65dbb1}
button:hover:enabled,.quick button {background:#204e40;color:#afffe0}
button[aria-pressed=true] {background:#65dbb1;color:#10271e}
button:disabled {opacity:.3;cursor:default}
button:focus-visible {outline:2px solid #afffe0;outline-offset:-2px}
.quick {margin-top:8px}
.quick button {flex:1}
.time-row {display:flex;align-items:center;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--color-border);font-size:13px}
.time-row input {min-width:0;flex:1;height:36px;border:1px solid var(--color-border);border-radius:7px;background:var(--color-background);color:inherit;color-scheme:dark;font:inherit;padding:0 4px}
.time-row button {background:#204e40;color:#e6fff4;padding:0 9px}
.skip {width:100%;margin-top:6px;color:#91dfc6;font-size:13px}
[role=alert] {font-size:12px;color:#ffaaa3;margin-top:6px}
</style>
