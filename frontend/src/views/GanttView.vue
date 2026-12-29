<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import WorkspaceHeader from '@/components/WorkspaceHeader.vue'
import TaskModal from '@/components/tasks/TaskModal.vue'
import { useTasksStore } from '@/stores/tasks'
import { getDueDateKey, moveDueAtToLocalDate, toLocalDateKey } from '@/utils/taskPlanning'
import type { Task } from '@/types'
import '@/assets/tasks.css'

const store = useTasksStore()
const search = ref('')
const project = ref('')
const closed = ref(false)
const modal = ref(false)
const editing = ref<Task|null>(null)
const folded = ref(new Set<string>())
const busy = ref(false)
const error = ref('')
const ruler = ref<HTMLElement>()
const width = ref(720)
const scale = ref(0)
const scales = ['Дни','Недели','Месяцы']
// Dates are calendar days, independent of DST and local midnight offsets.
const day = (s:string) => Date.parse(s + 'T00:00:00Z') / 86400000
const date = (n:number) => new Date(n * 86400000)
const iso = (n:number) => date(n).toISOString().slice(0,10)
const today = ref(day(toLocalDateKey(new Date())))
const anchor = ref(today.value)
const format = (n:number, monthOnly=false) => date(n).toLocaleDateString('ru-RU',
  { timeZone:'UTC', day:monthOnly ? undefined : 'numeric', month:'short' })
const count = computed(() => Math.max(2,Math.floor(width.value / [40,82,94][scale.value]!)))
function month(n:number, offset:number) {
  const d = date(n)
  d.setUTCMonth(d.getUTCMonth()+offset,1)
  return d.getTime()/86400000
}
const first = computed(() => {
  const a = anchor.value
  const gap = Math.floor(count.value/4)
  if (scale.value===2) return month(a,-gap)
  if (scale.value===1) return a-(date(a).getUTCDay()+6)%7-gap*7
  return a-gap
})
const boundary = (i:number) => scale.value===2 ? month(first.value,i) : first.value+i*(scale.value===1 ? 7 : 1)
const end = computed(() => boundary(count.value))
const span = computed(() => end.value-first.value)
const pct = (n:number) => n/span.value*100+'%'
const pos = (n:number) => pct(n-first.value)
const ticks = computed(() => Array.from({length:count.value},(_,i) => {
  const n=boundary(i), next=boundary(i+1)
  return {n, width:pct(next-n), current:n<=today.value && today.value<next,
    weekend:!scale.value && [0,6].includes(date(n).getUTCDay()),
    label: scale.value ? format(n,scale.value===2) : date(n).getUTCDate(),
    sub: scale.value===2 ? date(n).getUTCFullYear() : !scale.value ?
      date(n).toLocaleDateString('ru-RU',{weekday:'short',timeZone:'UTC'}) : 'до '+format(next-1)}
}))
function shift(dir:number) {
  anchor.value = scale.value===2 ? month(anchor.value,dir*count.value) : anchor.value+dir*span.value
}
function period(t:Task) {
  const start = t.start_date || (t.due_at && getDueDateKey(t.due_at))
  if (!start) return null
  return {a:day(start), b:t.due_at ? day(getDueDateKey(t.due_at)) : day(start)}
}
const rows = computed(() => {
  const children = new Map<string,Task[]>()
  const roots:Task[] = []
  for (const t of store.tasks) {
    if (t.parent_task_id) {
      const group = children.get(t.parent_task_id) || []
      group.push(t)
      children.set(t.parent_task_id,group)
    } else roots.push(t)
  }
  const q = search.value.trim().toLowerCase()
  const match = (t:Task) => t.description.toLowerCase().includes(q)
  const list:{task:Task; children:Task[]; done:number; percent:number; dates:ReturnType<typeof period>}[]=[]
  function append(task:Task, group:Task[]=[]) {
    const done = group.filter(t=>t.status==='completed').length
    const percent = group.length ? Math.round(done/group.length*100) : task.status==='completed' ? 100 : 0
    list.push({ task, children:group, done, percent, dates:drag.value?.id===task.id ? drag.value.preview : period(task) })
  }
  const rank = (t:Task) => {
    const range=period(t)
    return !range ? 3 : range.b<first.value ? 2 : range.a>=end.value ? 1 : 0
  }
  const ranks = new Map(roots.map(t=>[t.id,rank(t)]))
  roots.sort((a,b)=>ranks.get(a.id)!-ranks.get(b.id)!)
  for (const t of roots) {
    if (project.value && project.value!==t.category_id) continue
    const all = children.get(t.id)||[]
    const group = all.filter(c=>c.status!=='cancelled')
    if (!closed.value && t.status!=='pending' && !group.some(c=>c.status==='pending')) continue
    if (!match(t) && !all.some(match)) continue
    append(t,group)
    if (!folded.value.has(t.id) || q) for (const child of closed.value ? all : group) append(child)
  }
  return list
})
function edit(t:Task|null) {
  if (busy.value) return
  editing.value=t
  modal.value=true
}
function closeEditor() {
  modal.value=false
  editing.value=null
}
function afterSave() {
  closeEditor()
  void sync()
}
async function patch(t:Task, changes:Partial<Task>) {
  if (busy.value) return
  busy.value=true
  error.value=''
  try { await store.updateTask(t.id,{...changes,revision:t.revision}) }
  catch(e) { error.value=(e as Error).message; await store.fetchTasks(true) }
  finally { busy.value=false }
}
type Range = {a:number;b:number}
const drag = ref<{id:string; pointer:number; x:number; mode:string; initial:Range; preview:Range}|null>(null)
function begin(e:PointerEvent,t:Task) {
  const initial=period(t)
  if (!initial || busy.value || drag.value || e.button!==0) return
  const el=e.currentTarget as HTMLElement
  el.setPointerCapture(e.pointerId)
  drag.value={id:t.id,pointer:e.pointerId,x:e.clientX,mode:(e.target as HTMLElement).dataset.edge || 'move', initial,preview:initial}
}
function move(e:PointerEvent) {
  const d=drag.value
  if (!d || e.pointerId!==d.pointer) return
  const delta=Math.round((e.clientX-d.x)*span.value/width.value)
  const {a,b}=d.initial
  const offset=Math.min(end.value-1-a,Math.max(first.value-b,delta))
  d.preview=d.mode==='start' ? {a:Math.min(b,a+offset),b} : d.mode==='end' ?
    {a,b:Math.max(a,b+offset)} : {a:a+offset,b:b+offset}
}
async function finish(e:PointerEvent,t:Task) {
  const d=drag.value
  if (!d || d.pointer!==e.pointerId) return
  move(e)
  const {a,b}=d.preview
  if (a===d.initial.a && b===d.initial.b) { drag.value=null; return }
  const changes:Partial<Task>={}
  try {
    if (t.start_date || d.mode!=='move') changes.start_date=iso(a)
    if (t.due_at || d.mode!=='move') changes.due_at=moveDueAtToLocalDate(t.due_at,iso(b))
    await patch(t,changes)
  } catch (e) { error.value=(e as Error).message }
  finally { drag.value=null }
}
function bar(r:Range) {
  const left=Math.max(first.value,r.a)
  return {left:pos(left),width:pct(Math.min(end.value,r.b+1)-left)}
}
let timer:ReturnType<typeof setInterval>
let resize:ResizeObserver
async function sync() {
  if (document.hidden || modal.value || busy.value || drag.value) return
  today.value=day(toLocalDateKey(new Date()))
  await Promise.all([store.fetchCategories(),store.fetchTasks(true)])
}
onMounted(()=>{
  resize=new ResizeObserver(([entry])=>{if(entry)width.value=entry.contentRect.width})
  resize.observe(ruler.value!)
  void store.fetchCategories()
  void store.fetchTasks()
  timer=setInterval(sync,10000)
})
onUnmounted(()=>{resize.disconnect();clearInterval(timer)})
</script>
<template>
  <main>
    <WorkspaceHeader/>
    <header class="toolbar">
      <div class="panel">
        <div class="filters">
          <button class="new" aria-label="+ Создать задачу" @click="edit(null)">+ <span>Создать задачу</span></button>
          <label class="lookup">
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
            <input v-model="search" type="search" placeholder="Поиск задач" aria-label="Поиск задач"/>
          </label>
          <select v-model="project" aria-label="Проект"><option value="">Все проекты</option>
            <option v-for="c in store.categories" :key="c.id" :value="c.id">{{c.name}}</option>
          </select>
          <label class="closed"><input type="checkbox" v-model="closed"/> С закрытыми</label>
        </div>
        <div class="calendar">
          <h1>
            <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18M7 14h5m-2 3h7"/></svg>
            {{format(first)}}{{date(first).getUTCFullYear()===date(end-1).getUTCFullYear() ? '' : ' ' + date(first).getUTCFullYear()}} — {{format(end-1)}} {{date(end-1).getUTCFullYear()}}
          </h1>
          <div class="nav">
            <button @click="shift(-1)" aria-label="Назад"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 6-6 6 6 6"/></svg></button>
            <button @click="anchor=today">Сегодня</button>
            <button @click="shift(1)" aria-label="Вперёд"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>
          </div>
          <div class="scales" role="group" aria-label="Масштаб">
            <button v-for="(label,i) in scales" :key="label" :aria-pressed="scale===i" @click="scale=i">{{label}}</button>
          </div>
        </div>
      </div>
      <div class="grid heading">
        <div class="titles">Задачи <span class="total">{{rows.length}}</span></div>
        <div ref="ruler" class="ruler">
          <div v-for="tick in ticks" :key="tick.n" :style="{width:tick.width}" :class="{current:tick.current,weekend:tick.weekend}">
            {{tick.label}}<small>{{tick.sub}}</small>
          </div>
        </div>
      </div>
    </header>
    <p v-if="error || store.error" role="alert">{{error || store.error}}</p>
    <section aria-label="Диаграмма Ганта">
      <p v-if="store.isLoading || !rows.length">{{ store.isLoading ? 'Загрузка…' : 'Задач не найдено' }}</p>
      <div v-else v-for="r in rows" :key="r.task.id" class="grid row" :class="{child:r.task.parent_task_id}">
        <div class="titles">
          <button v-if="r.children.length" class="fold" :aria-expanded="!folded.has(r.task.id)" aria-label="Подзадачи"
            @click="folded.has(r.task.id) ? folded.delete(r.task.id) : folded.add(r.task.id)">{{folded.has(r.task.id)?'▸':'▾'}}</button>
          <input v-if="r.task.parent_task_id" type="checkbox" :aria-label="r.task.description" :checked="r.task.status==='completed'"
            :disabled="busy || r.task.status==='cancelled'" @click.prevent="patch(r.task,{status:r.task.status==='completed'?'pending':'completed'})"/>
          <button class="name" :title="r.task.description" @click="edit(r.task)">
            <span :class="{done:r.task.status!=='pending'}">{{r.task.description}}</span>
            <small v-if="r.children.length">{{r.done}} из {{r.children.length}} · {{r.percent}}%</small>
            <small v-else-if="r.task.status==='cancelled'">Отменена</small>
            <small v-else-if="r.task.category">{{r.task.category.name}}</small>
          </button>
        </div>
        <div class="track">
          <div v-for="tick in ticks" :key="tick.n" :style="{width:tick.width}" :class="{weekend:tick.weekend}"></div>
          <i v-if="today>=first && today<end" class="today" :style="{left:pos(today+.5)}"></i>
          <button v-if="!r.dates" class="jump" @click="edit(r.task)">+ Указать даты</button>
          <button v-else-if="r.dates.b<first || r.dates.a>=end" class="jump" :class="{right:r.dates.a>=end}"
            @click="anchor=r.dates.b<first ? r.dates.b : r.dates.a">
            {{r.dates.b<first ? '‹ '+format(r.dates.b) : format(r.dates.a)+' ›'}}
          </button>
          <div v-else class="bar" :style="bar(r.dates)" :class="{complete:r.percent===100, moving:drag?.id===r.task.id}"
            :title="format(r.dates.a)+' — '+format(r.dates.b)" @pointerdown="begin($event,r.task)" @pointermove="move"
            @pointerup="finish($event,r.task)" @pointercancel="drag=null">
            <i :style="{width:r.percent+'%'}"></i>
            <b v-if="r.dates.a>=first" data-edge="start"></b>
            <span v-if="(r.dates.b-r.dates.a+1)*width/span>85">{{r.children.length ? r.percent+'%' : format(r.dates.b)}}</span>
            <b v-if="r.dates.b<end" data-edge="end"></b>
          </div>
        </div>
      </div>
    </section>
    <output v-if="drag">{{format(drag.preview.a)}} — {{format(drag.preview.b)}}</output>
    <TaskModal v-if="modal" :task-to-edit="editing" @close="closeEditor" @saved="afterSave" @refresh="store.fetchTasks(true)"/>
  </main>
</template>
<style scoped>
main {color:var(--color-text); font-size:14px}
.calendar,.filters,.nav,.scales,.closed,h1,.titles,.ruler,.track {display:flex;align-items:center}
button,input[type=search],select {font:inherit;color:inherit;background:var(--color-background-soft);border:1px solid var(--color-border);border-radius:8px;padding:8px 12px;min-width:0}
button,select,input[type=checkbox] {cursor:pointer}
input[type=checkbox] {accent-color:#65dbb1;width:17px;height:17px;vertical-align:middle;flex:none}
button:hover,.scales [aria-pressed=true] {color:#9df6d6;background:#22483c}
.toolbar {
  position:sticky;
  top:12px;
  z-index:12;
  background:var(--color-background);
  box-shadow:0 -12px var(--color-background);
}
.panel {border:1px solid var(--color-border);border-bottom:0;border-radius:12px 12px 0 0;background:var(--color-background-soft);padding:12px 16px}
.panel svg {width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.filters,.calendar {gap:10px}
.filters {display:grid;grid-template-columns:auto minmax(0,1fr) minmax(150px,24%) auto;font-size:15px}
.filters select,.lookup input,.new {height:40px;width:100%;background:var(--color-background)}
.new {background:#204e40;color:#e6fff4;border-color:#40866f;font-weight:600}
.new:hover {background:#28614f}
.lookup {position:relative;min-width:0}
.lookup svg {position:absolute;left:12px;top:11px;color:#99aaa3}
.lookup input {padding-left:39px}
.closed {gap:8px;cursor:pointer;padding:0 6px;white-space:nowrap;font-size:14px}
.calendar {margin-top:12px}
h1 {color:var(--color-heading);font-weight:600;font-size:16px;gap:9px;margin-right:6px;white-space:nowrap}
h1 svg {color:#71d9b7}
.nav,.scales {padding:3px;gap:2px;border-radius:9px;background:var(--color-background);border:1px solid #ffffff12}
.scales {margin-left:auto}
.calendar button {display:grid;place-items:center;height:30px;background:transparent;border:0;border-radius:6px;padding:0 12px}
.calendar button:hover {background:#ffffff0e}
.nav button[aria-label] {padding:0;width:30px}
.scales [aria-pressed=true] {background:#204e40;color:#b1f8de;font-weight:600}
.panel :focus-visible {outline:2px solid #65dbb1;outline-offset:1px}
section {border:1px solid var(--color-border);border-radius:0 0 12px 12px;border-top:0;background:var(--color-background-soft)}
.heading .titles {font-size:15px;font-weight:600;gap:9px;padding-left:16px}
.total {font-size:12px;color:#a6e6d0;background:#ffffff0c;padding:1px 7px;border-radius:6px}
.grid {display:grid;grid-template-columns:clamp(136px,27%,340px) minmax(0,1fr)}
.heading {border:1px solid var(--color-border);background:#272e2b;color:#d9e7e1;box-shadow:0 1px #ffffff12}
.ruler,.track {position:relative;align-items:stretch;overflow:hidden}
.ruler>div,.track>div:not(.bar) {flex:none;border-left:1px solid #ffffff0f;text-align:center;padding:6px 0}
.weekend {background:#ffffff04}
.current {background:#204e40;color:#afffe0;box-shadow:inset 0 -2px #65dbb1;font-weight:650}
.today {position:absolute;inset-block:0;width:1px;background:#65dbb199}
.row {border-top:1px solid #ffffff0e;min-height:54px}
.row:hover {background:#ffffff05}
.titles {gap:5px;padding:6px 12px;min-width:0}
.child .titles {padding-left:28px}
.titles button {border:0;background:none;text-align:left;padding:2px}
.fold {font-size:20px;color:#65dbb1;flex:none}
.name {flex:1}
small,.name span {display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
small {font-size:11px;opacity:.76}
.done {text-decoration:line-through;opacity:.65}
.bar,.jump {position:absolute;top:50%;transform:translateY(-50%)}
.jump {font-size:12px;left:5px;border:none;padding:4px 7px;background:none;color:#98b3aa}
.right {left:auto;right:5px}
.bar {height:29px;min-width:12px;display:flex;align-items:center;justify-content:center;overflow:hidden;cursor:grab;touch-action:none;user-select:none;border:1px solid #67ccac90;border-radius:7px;background:#264e43;color:#e4fff5;font-size:12px}
.child .bar {height:23px;background:#273f59;border-color:#7597c9}
.bar i {position:absolute;inset:0 auto 0 0;background:#29856a}
.bar span {position:relative;white-space:nowrap;pointer-events:none}
.bar b {position:absolute;inset-block:0;width:min(28%,12px);cursor:ew-resize;z-index:1}
.bar b::after {content:'';position:absolute;top:27%;bottom:27%;left:45%;width:2px;border-radius:2px;background:#d9fff78a}
.bar b[data-edge=start] {left:0}
.bar b[data-edge=end] {right:0}
.bar.moving {cursor:grabbing;border-color:#adffe5}
output {position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#143f33;color:#d8fff1;z-index:5;padding:8px 14px;border-radius:9px;white-space:nowrap;pointer-events:none}
p {padding:16px;text-align:center}
[role=alert] {color:#ffaaa3}
@media(max-width:840px){
  .panel {padding:10px}
  .calendar,.filters {gap:6px}
  h1 {font-size:14px;margin:0}
  .calendar button {padding:0 7px;font-size:13px}
  .new {font-size:22px;padding:0;width:40px}
  .new span {display:none}
}
@media(max-width:720px){
  .filters {grid-template-columns:40px minmax(0,1fr) auto;font-size:14px}
  .lookup {grid-column:2/-1}
  .filters select {grid-column:1/3}
  .closed {font-size:13px;padding:0 2px}
  .calendar {flex-wrap:wrap;margin-top:8px}
  h1 {width:100%;justify-content:center;padding:3px 0}
  .nav,.scales {padding:2px;gap:0}
  .calendar button {padding:0 6px;font-size:12px}
  .nav button[aria-label] {width:25px}
  .titles {padding:5px}
  .child .titles {padding-left:10px}
  .name {font-size:12px}
}
@media(max-width:390px){
  .panel {padding:7px}
  .calendar button {padding:0 4px}
  .nav button[aria-label] {width:21px}
}
</style>
