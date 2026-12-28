<!-- frontend/src/components/tasks/TaskImages.vue -->
<!-- Хранит изменения вложений локально до сохранения задачи. -->
<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { Task } from '@/types'

const props = defineProps<{ task?: Task | null; busy: boolean }>()
type Picture = { src: string; id?: string; file?: File }
const pictures = ref<Picture[]>([])
const picker = ref<HTMLInputElement>()
const viewer = ref<HTMLDialogElement>()
const preview = ref('')
const error = ref('')
const loading = ref(Boolean(props.task?.has_images))
const failed = ref(false)
const formats = ['image/png', 'image/jpeg', 'image/webp', 'image/gif']
let saved: string[] = []
const url = (id: string) => '/api/tasks/' + encodeURIComponent(id) + '/images'

async function load() {
  if (!props.task?.has_images) return
  loading.value = true
  failed.value = false
  try {
    const path = url(props.task.id)
    const response = await fetch(path)
    if (!response.ok) throw new Error()
    saved = await response.json()
    pictures.value = saved.map(id => ({ id, src: path + '/' + encodeURIComponent(id) }))
  } catch {
    failed.value = true
  } finally { loading.value = false }
}
onMounted(load)

function add(files: File[]) {
  if (props.busy || loading.value || failed.value) return
  error.value = ''
  for (const file of files) {
    if (pictures.value.length >= 10) { error.value = 'Можно прикрепить до 10 изображений.'; break }
    if (!formats.includes(file.type) || !file.size || file.size > 8 * 1024 * 1024) {
      error.value = 'Подойдут PNG, JPEG, GIF и WebP до 8 МБ каждое.'
      continue
    }
    pictures.value.push({ file, src: URL.createObjectURL(file) })
  }
}
function select(event: Event) {
  const input = event.target as HTMLInputElement
  add(Array.from(input.files || []))
  input.value = ''
}
function paste(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith('image/'))
  if (!files.length) return
  event.preventDefault()
  add(files)
}
function remove(index: number) {
  const [picture] = pictures.value.splice(index, 1)
  if (picture?.file) URL.revokeObjectURL(picture.src)
  error.value = ''
}
function reset() {
  while (pictures.value.length) remove(0)
  saved = []
  error.value = ''
}
onUnmounted(reset)

async function save(task: Task) {
  const keep = pictures.value.flatMap(p => p.id ? [p.id] : [])
  const files = pictures.value.flatMap(p => p.file ? [p.file] : [])
  if (!files.length && keep.length === saved.length) return
  const body = new FormData()
  body.append('changes', JSON.stringify({ saved, keep }))
  for (const file of files) body.append('image', file, 'image')
  const response = await fetch(url(task.id), { method: 'PUT', body })
  if (!response.ok) {
    const result = await response.json().catch(() => ({}))
    throw new Error(result.detail || 'Не удалось сохранить изображения.')
  }
  task.has_images = pictures.value.length > 0
}
function show(src: string) {
  preview.value = src
  viewer.value?.showModal()
}
defineExpose({ paste, save, reset })
</script>

<template>
  <div class="attachments">
    <input ref="picker" type="file" multiple hidden :accept="formats.join(',')" @change="select" />
    <div class="tools">
      <button type="button" class="attach" :disabled="busy || loading || failed || pictures.length >= 10" @click="picker?.click()">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
          <rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="9" cy="9" r="2"/><path d="m3 17 5-4 4 3 5-6 4 5"/>
        </svg>
        Добавить фото
      </button>
      <small v-if="loading">Загрузка…</small>
      <button v-else-if="failed" type="button" class="attach" @click="load">Повторить загрузку</button>
      <small v-else>{{ pictures.length ? pictures.length + ' из 10' : 'или вставь из буфера' }}</small>
    </div>
    <div v-if="pictures.length" class="gallery">
      <div v-for="(picture, index) in pictures" :key="picture.src" class="tile">
        <button type="button" class="thumb" @click="show(picture.src)" :aria-label="'Открыть изображение ' + (index + 1)">
          <img :src="picture.src" alt="" />
        </button>
        <button type="button" class="remove" :disabled="busy" @click="remove(index)"
          :aria-label="'Убрать изображение ' + (index + 1)" title="Убрать из задачи">×</button>
      </div>
    </div>
    <small v-if="error" role="alert">{{ error }}</small>
    <dialog ref="viewer" aria-label="Просмотр изображения" @click="viewer?.close()" @close="preview = ''">
      <img v-if="preview" :src="preview" alt="Вложение задачи" />
      <button type="button" class="remove" aria-label="Закрыть просмотр">×</button>
    </dialog>
  </div>
</template>

<style scoped>
.attachments { min-width:0 }
.tools,.attach,.gallery { display:flex; align-items:center; gap:9px; flex-wrap:wrap }
.tools { color:var(--color-text); font-size:14px }
button { cursor:pointer; padding:0; border:none; color:inherit; background:none }
button:disabled { opacity:.55; cursor:default }
.attach { gap:6px; border-radius:8px; padding:7px 10px; background:var(--color-background-mute); font:inherit }
.attach:hover { color:#91efca }
.gallery { margin-top:10px; gap:10px; display:grid; grid-template-columns:repeat(auto-fill,minmax(72px,1fr)) }
.tile { position:relative; aspect-ratio:1; min-width:0 }
.thumb,.thumb img { display:block; width:100%; height:100%; object-fit:contain; border-radius:9px }
.thumb { position:absolute; inset:0; overflow:hidden; background:var(--color-background-mute); cursor:zoom-in }
.thumb:hover { outline:2px solid #65dbb1 }
.remove { position:absolute; top:2px; right:2px; width:25px; height:25px; border-radius:50%; background:#151917; border:1px solid #ffffff60; color:white; font:20px/1 Arial }
.remove:hover { background:#983b3b }
[role=alert] { color:#ffaaa3 }
dialog { margin:auto; padding:0; border:0; border-radius:12px; background:#141715; max-width:94vw; max-height:90dvh }
dialog::backdrop { background:#000c }
dialog img { display:block; max-width:94vw; max-height:90dvh; object-fit:contain; cursor:zoom-out }
dialog .remove { top:6px; right:6px; width:34px; height:34px }
</style>
