<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { EditorContent, Editor } from '@tiptap/vue-3'
import StarterKit from '@tiptap/starter-kit'
import DOMPurify from 'dompurify'
import WorkspaceHeader from '@/components/WorkspaceHeader.vue'
import { show } from '@/taskFeedback'
import { useTasksStore } from '@/stores/tasks'
import '@/assets/notes.css'

interface Note {
  id: string
  html: string
  tags: string[]
  source: string
  favorite: boolean
  updated: number
  revision: number
}

function clean(html: string) {
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: ['p','strong','b','em','i','s','ol','ul','li','br','blockquote','code','pre','h1','h2','h3','hr','a'],
    ALLOWED_ATTR: ['href','start'], ALLOWED_URI_REGEXP: /^https?:\/\//i,
  })
}
function noteView(note: Note) {
  const box = document.createElement('div')
  box.innerHTML = clean(note.html)
  box.querySelectorAll('a').forEach(a => {
    a.target = '_blank'
    a.rel = 'noopener noreferrer'
  })
  const safe = box.innerHTML
  box.querySelectorAll('p,li,br,h1,h2,h3,pre').forEach(el => el.after('\n'))
  const text = box.textContent?.trim().replace(/\n+/g,'\n') || ''
  return { ...note, safe, text, search: [text,note.source,...note.tags].join(' ').toLowerCase() }
}
type Card = ReturnType<typeof noteView>
const tasks = useTasksStore()
const notes = ref<Card[]>([])
const query = ref('')
const tag = ref('')
const starred = ref(false)
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const warning = ref('')
const sheet = ref<HTMLDialogElement>()
const current = ref<Card>()
const source = ref('')
const labels = ref('')
const favorite = ref(false)
const expanded = ref(new Set<string>())
const tags = computed(() => [...new Set(notes.value.flatMap(n => n.tags))].sort((a,b) => a.localeCompare(b,'ru')))
const visible = computed(() => notes.value.filter(n =>
  (!starred.value || n.favorite) && (!tag.value || n.tags.includes(tag.value)) &&
  n.search.includes(query.value.trim().toLowerCase())))
function windowTop() { window.scrollTo(0,0) }
function reset() {
  query.value = tag.value = ''
  starred.value = false
}
function tint(label: string) {
  return ['#7de1bd','#b9acff','#ffbf86','#8acaff','#ffabc6'][Array.from(label).reduce((a,c) => a+c.charCodeAt(0),0)%5]
}
const editor = shallowRef<Editor>()
function createEditor(content: string) {
  return new Editor({
  content,
  extensions: [StarterKit.configure({ link: { openOnClick: false, protocols: ['https','http'] }, heading: { levels: [1,2,3] } })],
  editorProps: { attributes: { 'aria-label':'Текст заметки', role:'textbox', 'aria-multiline':'true' } },
  })
}
const session = ref(0)
let initial = ''
function snapshot() {
  return JSON.stringify([editor.value?.getHTML(),source.value,labels.value,favorite.value])
}
function dirty() {
  return sheet.value?.open && initial !== snapshot()
}
function canLeave() {
  return !busy.value && (!dirty() || window.confirm('Закрыть без сохранения изменений?'))
}
function close() {
  if (canLeave()) sheet.value?.close()
}
function unload(e: BeforeUnloadEvent) {
  if (dirty()) e.preventDefault()
}
onBeforeRouteLeave(canLeave)
function edit(note?: Card) {
  if (busy.value) return
  current.value = note
  source.value = note?.source || ''
  labels.value = note?.tags.join(', ') ?? tag.value
  favorite.value = note?.favorite ?? starred.value
  warning.value = ''
  editor.value?.destroy()
  session.value++
  editor.value = createEditor(note?.safe || '')
  initial = snapshot()
  sheet.value?.showModal()
  editor.value.commands.focus('end')
}
async function api(method: string, id = '', body?: object) {
  const res = await fetch('/api/notes' + (id ? '/' + id : ''), {
    method, cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(data.detail || 'Не удалось выполнить запрос')
  return data
}
let generation = 0
async function load() {
  if (busy.value || sheet.value?.open) return
  const serial = ++generation
  try {
    const data: Note[] = await api('GET')
    if (serial !== generation) return
    notes.value = data.map(noteView)
    if (!tags.value.includes(tag.value)) tag.value = ''
    error.value = ''
  } catch (e) { error.value = (e as Error).message }
  finally { loading.value = false }
}
function refresh() {
  if (!document.hidden) void load()
}
onMounted(() => {
  void load()
  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('beforeunload', unload)
})
onUnmounted(() => {
  editor.value?.destroy()
  document.removeEventListener('visibilitychange', refresh)
  window.removeEventListener('beforeunload', unload)
})
async function run(action: () => Promise<void>) {
  if (busy.value) return
  generation++
  busy.value = true
  warning.value = ''
  try { await action() }
  catch (e) {
    const msg = (e as Error).message
    if (sheet.value?.open) warning.value = msg
    else show('Ошибка',msg,true)
  } finally { busy.value = false }
}
async function write(id: string, body: object) {
  const saved = noteView(await api(id ? 'PUT' : 'POST',id,body))
  notes.value = [saved,...notes.value.filter(n => n.id !== id)]
    .sort((a,b) => Number(b.favorite)-Number(a.favorite) || b.updated-a.updated)
  if (!tags.value.includes(tag.value)) tag.value = ''
  return saved
}
function toggle(n: Card) {
  void run(async () => {
    await write(n.id,{ html:n.html, source:n.source, tags:n.tags, revision:n.revision, favorite:!n.favorite })
  })
}
function save() {
  void run(async () => {
    if (!editor.value?.getText().trim()) throw new Error('Введи текст заметки')
    let url = source.value.trim()
    if (url) {
      if (!/^[a-z][\w+.-]*:/i.test(url)) url = 'https://' + url
      if (!/^https?:\/\//i.test(url) || !URL.canParse(url)) throw new Error('Проверь ссылку на первоисточник')
    }
    const items = labels.value.split(/[,#\n]+/).map(t => t.trim()).filter(Boolean)
    const saved = await write(current.value?.id || '', {
      html:clean(editor.value.getHTML()), source:url, favorite:favorite.value,
      tags:[...new Set(items)], revision:current.value?.revision,
    })
    if (!visible.value.some(n => n.id === saved.id)) reset()
    sheet.value?.close()
    show('Заметка сохранена','')
    if (!current.value) window.scrollTo(0,0)
  })
}
function remove() {
  const note = current.value
  if (!note || !confirm('Удалить заметку без возможности восстановления?')) return
  void run(async () => {
    await api('DELETE',note.id,{revision:note.revision})
    notes.value = notes.value.filter(n => n.id !== note.id)
    if (!tags.value.includes(tag.value)) tag.value = ''
    sheet.value?.close()
    show('Заметка удалена','')
  })
}
function makeTask() {
  if (!confirm('Создать задачу из текста и ссылки? Заметка сохранится.')) return
  void run(async () => {
    const description = [editor.value?.getText({blockSeparator:'\n'}).trim(),source.value.trim()].filter(Boolean).join('\n')
    await tasks.createTask({description})
    if (dirty()) warning.value = 'Задача создана. Сохрани изменения в заметке.'
    else { sheet.value?.close(); show('Задача создана','') }
  })
}
const observer = new ResizeObserver(entries => {
  for (const {target} of entries) {
    target.parentElement?.classList.toggle('long',target.scrollHeight > 292)
  }
})
const vMeasure = {
  mounted(el: HTMLElement) { observer.observe(el) },
  unmounted(el: HTMLElement) { observer.unobserve(el) },
}
function openCard(e: MouseEvent,n: Card) {
  if (!(e.target as Element).closest('a,button') && !window.getSelection()?.toString()) edit(n)
}
</script>

<template>
  <main class="notes-page">
    <WorkspaceHeader/>
    <section class="notebook" aria-label="Заметки">
      <div class="note-tools">
        <div class="note-row">
          <label class="note-search">
            <svg viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
            <input v-model="query" type="search" aria-label="Поиск по заметкам" placeholder="Поиск по заметкам"/>
          </label>
          <button class="primary add" aria-label="Новая заметка" :disabled="busy || loading" @click="edit()">
            <svg viewBox="0 0 24 24"><path d="M12 4v16M4 12h16"/></svg><span>Новая заметка</span>
          </button>
        </div>
        <div class="note-row filters">
          <button :aria-pressed="!starred && !tag" @click="tag=''; starred=false">Все · {{ notes.length }}</button>
          <button :aria-pressed="starred" @click="starred=!starred">★ Избранное</button>
          <button v-for="t in tags" :key="t" :aria-pressed="tag===t" :style="{color:tint(t)}" @click="tag=tag===t?'':t">#{{ t }}</button>
        </div>
      </div>
      <div v-if="error" class="blank" role="alert">{{ error }} <button @click="load">Повторить</button></div>
      <div v-else-if="loading" class="blank">Загрузка…</div>
      <div v-else-if="!visible.length" class="blank">
        <svg viewBox="0 0 96 88" aria-hidden="true">
          <rect x="14" y="13" width="56" height="66" rx="9" transform="rotate(-12 42 46)" fill="#223f38" stroke="#477869"/>
          <g transform="rotate(7 52 43)"><path d="M30 9h43q7 0 7 7v43L64 76H30q-7 0-7-7V16q0-7 7-7Z" fill="#263832" stroke="#71deb8"/>
          <path d="M64 76V65q0-6 6-6h10M36 29h30M36 40h30M36 51h16" stroke="#71deb8"/></g>
          <path d="M80 1q0 12 12 12-12 0-12 12 0-12-12-12Q80 13 80 1" fill="#ffcf78" stroke="none"/>
        </svg>
        <h2>{{ notes.length || query ? 'Ничего не найдено' : 'Сохрани первую заметку' }}</h2>
        <button v-if="notes.length || query" @click="reset">Сбросить фильтры</button>
        <template v-else>
          <p>Вставь полезный текст или запиши мысль.<br>Ссылку и теги можно добавить позже.</p>
          <button class="primary" @click="edit()">Добавить заметку</button>
        </template>
      </div>
      <div class="note-grid" v-else>
        <article v-for="n in visible" :key="n.id" class="note-card" tabindex="0"
          :aria-label="'Открыть заметку '+n.text.slice(0,60)" @keydown.enter.self="edit(n)" @click="openCard($event,n)">
          <button class="star" :aria-pressed="n.favorite" aria-label="В избранное" @click="toggle(n)">{{ n.favorite?'★':'☆' }}</button>
          <div class="excerpt" :class="{expanded:expanded.has(n.id)}">
            <div v-measure class="note-body" v-html="n.safe"></div>
            <button class="more" @click="expanded.has(n.id)?expanded.delete(n.id):expanded.add(n.id)">{{ expanded.has(n.id)?'Свернуть':'Читать полностью' }}</button>
          </div>
          <footer>
            <a v-if="n.source" :href="n.source" target="_blank" rel="noopener noreferrer">
              <svg viewBox="0 0 24 24"><path d="M14 4h6v6M20 4 9 15M10 5H5v15h15v-6"/></svg>Первоисточник
            </a>
            <time>{{ new Date(n.updated).toLocaleDateString('ru',{day:'numeric',month:'short',year:'numeric'}) }}</time>
          </footer>
          <div v-if="n.tags.length" class="note-row chips">
            <button v-for="t in n.tags" :key="t" :style="{color:tint(t)}" @click="tag=t; query=''; windowTop()">#{{ t }}</button>
          </div>
        </article>
      </div>
    </section>
    <dialog class="note-sheet" ref="sheet" aria-labelledby="note-title" @cancel.prevent="close" @click.self="close">
      <div class="sheet-inner" @keydown.ctrl.enter.prevent="save" @keydown.meta.enter.prevent="save">
        <div class="note-row">
          <h2 id="note-title">{{ current?'Редактирование':'Новая заметка' }}</h2>
          <button class="star" :aria-pressed="favorite" aria-label="В избранное" @click="favorite=!favorite">{{ favorite?'★':'☆' }}</button>
          <button aria-label="Закрыть" class="close" @click="close">×</button>
        </div>
        <div class="sheet-fields">
          <div class="writing" v-if="editor">
            <div class="note-row format" @mousedown.prevent>
              <button aria-label="Жирный" :aria-pressed="editor.isActive('bold')" @click="editor.chain().focus().toggleBold().run()"><b>Ж</b></button>
              <button aria-label="Курсив" :aria-pressed="editor.isActive('italic')" @click="editor.chain().focus().toggleItalic().run()"><i>К</i></button>
              <button aria-label="Маркированный список" :aria-pressed="editor.isActive('bulletList')" @click="editor.chain().focus().toggleBulletList().run()">• ☰</button>
              <button aria-label="Нумерованный список" :aria-pressed="editor.isActive('orderedList')" @click="editor.chain().focus().toggleOrderedList().run()">1. ☰</button>
              <button aria-label="Отменить ввод" @click="editor.chain().focus().undo().run()">↶</button>
            </div>
            <EditorContent :key="session" class="note-body" :editor="editor" :class="{empty:editor.isEmpty}"/>
          </div>
          <label>Первоисточник<input v-model="source" placeholder="https://…" inputmode="url" autocomplete="off"/></label>
          <label>Теги<input v-model="labels" placeholder="Идеи, книги, работа"/></label>
        </div>
        <p v-if="warning" role="alert">{{ warning }}</p>
        <div class="note-row sheet-actions">
          <button v-if="current" class="danger" aria-label="Удалить заметку" :disabled="busy" @click="remove"><svg viewBox="0 0 24 24"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/></svg></button>
          <button v-if="current" :disabled="busy" @click="makeTask">В задачи</button>
          <button class="primary" :disabled="busy" @click="save">{{ busy?'Подожди…':'Сохранить' }}</button>
        </div>
      </div>
    </dialog>
  </main>
</template>
