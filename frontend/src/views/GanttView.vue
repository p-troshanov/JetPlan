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
    <header>
      <h1>Гант</h1>
      <div class="scales">
        <button v-for="(label,i) in scales" :key="label" :aria-pressed="scale===i" @click="scale=i">{{label}}</button>
      </div>
      <button class="new" @click="edit(null)">+ Создать задачу</button>
    </header>
    <div class="filters">
      <input v-model="search" type="search" placeholder="Поиск задач" aria-label="Поиск задач"/>
      <select v-model="project" aria-label="Проект"><option value="">Все проекты</option>
        <option v-for="c in store.categories" :key="c.id" :value="c.id">{{c.name}}</option>
      </select>
      <label><input type="checkbox" v-model="closed"/> С закрытыми</label>
      <div class="nav">
        <button @click="shift(-1)" aria-label="Назад">‹</button>
        <button @click="anchor=today">Сегодня</button>
        <button @click="shift(1)" aria-label="Вперёд">›</button>
      </div>
    </div>
    <div class="caption">
      <strong>{{format(first)}} {{date(first).getUTCFullYear()}} — {{format(end-1)}} {{date(end-1).getUTCFullYear()}}</strong>
      <span>Перетаскивай полосу для переноса или потяни за край, чтобы изменить срок.</span>
    </div>
    <p v-if="error || store.error" role="alert">{{error || store.error}}</p>
    <section aria-label="Диаграмма Ганта">
      <div class="grid heading">
        <div class="titles">Задачи · {{rows.length}}</div>
        <div ref="ruler" class="ruler">
          <div v-for="tick in ticks" :key="tick.n" :style="{width:tick.width}" :class="{current:tick.current,weekend:tick.weekend}">
            {{tick.label}}<small>{{tick.sub}}</small>
          </div>
        </div>
      </div>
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
header,.filters,.nav,.scales,.caption,.titles,.ruler,.track {display:flex;align-items:center}
header,.filters,.caption {flex-wrap:wrap; gap:10px; margin:14px 0}
h1 {color:var(--color-heading);font-weight:750;margin-right:10px}
button,input[type=search],select {font:inherit;color:inherit;background:var(--color-background-soft);border:1px solid var(--color-border);border-radius:8px;padding:8px 12px;min-width:0}
button,select,input[type=checkbox] {cursor:pointer}
input[type=checkbox] {accent-color:#65dbb1;width:17px;height:17px;vertical-align:middle;flex:none}
button:hover,.scales [aria-pressed=true] {color:#9df6d6;background:#22483c}
.scales,.nav {gap:3px}
.new,.nav {margin-left:auto}
.new {background:#204e40;color:#e6fff4}
.filters select,.filters input[type=search] {width:min(220px,46%)}
.caption {justify-content:space-between;font-size:13px;color:#a6b7b1}
.caption strong {color:#dce7e2}
section {border:1px solid var(--color-border);border-radius:12px;max-height:70dvh;overflow:auto;background:var(--color-background-soft)}
.grid {display:grid;grid-template-columns:clamp(136px,27%,340px) minmax(0,1fr)}
.heading {position:sticky;top:0;z-index:3;background:#242c29;color:#d9e7e1}
.ruler,.track {position:relative;align-items:stretch;overflow:hidden}
.ruler>div,.track>div:not(.bar) {flex:none;border-left:1px solid #ffffff0f;text-align:center;padding:6px 0}
.weekend {background:#ffffff04}
.current {background:#205344;color:#afffe0}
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
@media(max-width:720px){
  header,.filters,.caption {gap:7px;margin:9px 0}
  h1 {font-size:21px}
  button,select,input[type=search] {padding:7px;font-size:13px}
  .titles {padding:5px}
  .child .titles {padding-left:10px}
  .name {font-size:12px}
  .caption span {display:none}
  .new {margin-left:0}
}
</style>
