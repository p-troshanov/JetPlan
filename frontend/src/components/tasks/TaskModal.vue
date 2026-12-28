<!-- frontend/src/components/tasks/TaskModal.vue -->
<!-- Создаёт и редактирует задачу, включая срок, проект и напоминание. -->
<script setup lang="ts">
import { computed, ref, onMounted, onUnmounted, nextTick } from 'vue'
import { useTasksStore } from '@/stores/tasks'
import type { Task } from '@/types'
import { TASK_PRIORITIES } from '@/utils/taskPlanning'
import TaskChildren from './TaskChildren.vue'
import TaskImages from './TaskImages.vue'
import CategoryCombobox from '@/components/tasks/CategoryCombobox.vue'

const props = defineProps<{
  taskToEdit?: Task | null
}>()

const emit = defineEmits(['close', 'saved', 'refresh'])
const store = useTasksStore()

const saveError = ref('')
const children = ref<InstanceType<typeof TaskChildren>>()
const showStart = ref(!!props.taskToEdit?.start_date)
const images = ref<InstanceType<typeof TaskImages>>()
let savedTask: Task | undefined
let savedPayload = ''
const statusOptions = [
  { value: 'pending', label: 'Новая' },
  { value: 'completed', label: 'Выполнена' },
  { value: 'cancelled', label: 'Отменена' },
]
const saving = ref(false)
const descInput = ref<HTMLTextAreaElement | null>(null)

const emptyTask = () => ({
  description: '',
  start_date: '',
  category_id: '' as string | '',
  due_date: '',
  due_time: '',
  priority: 'medium',
  status: 'pending',
  reminder_enabled: false,
  reminder_minutes: 0,
  recurrence_rule: ''
})

const formData = ref(emptyTask())

const weekdays = ['MO','TU','WE','TH','FR','SA','SU']
const labels = ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']
const units: Record<string,string> = { DAILY:'дн.', WEEKLY:'нед.', MONTHLY:'мес.', YEARLY:'г.' }
const freq = ref('')
const interval = ref(1)
const days = ref<string[]>([])
const monthDay = ref(0)
function loadRepeat(rule = '') {
  const fields = new URLSearchParams(rule.replace(/^RRULE:/,'').replaceAll(';','&'))
  freq.value = fields.get('FREQ') || ''
  interval.value = Number(fields.get('INTERVAL') || 1)
  days.value = fields.get('BYDAY')?.split(',') || []
  monthDay.value = Number(fields.get('BYMONTHDAY') || 0)
}
const rule = computed(() => {
  if (!freq.value) return ''
  let value = 'FREQ=' + freq.value
  if (interval.value !== 1) value += ';INTERVAL=' + interval.value
  if (freq.value === 'WEEKLY' && days.value.length) value += ';BYDAY=' + weekdays.filter(d => days.value.includes(d)).join(',')
  if (freq.value === 'MONTHLY' && monthDay.value) value += ';BYMONTHDAY=' + monthDay.value
  return value
})
const firstDate = computed(() => {
  const start = formData.value.due_date
  if (!start || !freq.value || (props.taskToEdit && rule.value === props.taskToEdit.recurrence_rule && start === originalDate.value)) return start
  const d = new Date(start + 'T00:00:00Z')
  if (freq.value === 'WEEKLY' && days.value.length) {
    for (let n=0; n<7 && !days.value.includes(weekdays[(d.getUTCDay()+6)%7]!); n++) d.setUTCDate(d.getUTCDate()+1)
  }
  if (freq.value === 'MONTHLY' && monthDay.value) {
    const target = monthDay.value
    if (d.getUTCDate() > target) d.setUTCMonth(d.getUTCMonth()+1,1)
    d.setUTCMonth(d.getUTCMonth()+1,0)
    d.setUTCDate(Math.min(target,d.getUTCDate()))
  }
  return d.toISOString().slice(0,10)
})
const originalDate = ref('')
// Сравниваем именно поля формы, чтобы не перезаписывать секунды и часовой пояс исходной задачи.
const formSignature = () => JSON.stringify([formData.value, rule.value])
let originalForm = ''
function setFrequency(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  loadRepeat()
  freq.value = value
  if (value && !formData.value.due_date) {
    formData.value.due_date = new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Samara'}).format(new Date())
  }
  const start = new Date(formData.value.due_date+'T00:00:00Z')
  if (value === 'WEEKLY') days.value = [weekdays[(start.getUTCDay()+6)%7]!]
  if (value === 'MONTHLY') monthDay.value = start.getUTCDate()
}

const handleEsc = (e: KeyboardEvent) => {
  if (e.key === 'Escape' && !saving.value && !document.querySelector('dialog[open]')) {
    emit('close')
  }
}

let manualHeight = 0
let lastHeight = ''

const adjustHeight = () => {
  const input = descInput.value
  if (!input) return
  // Браузер меняет inline-высоту при перетаскивании за угол.
  if (input.style.height !== lastHeight) manualHeight = input.offsetHeight
  input.style.height = 'auto'
  const borders = input.offsetHeight - input.clientHeight
  const autoHeight = Math.min(input.scrollHeight + borders, 250)
  input.style.height = `${Math.max(manualHeight, autoHeight)}px`
  lastHeight = input.style.height
}

const showNativePicker = (event: MouseEvent) => {
  const input = event.currentTarget
  if (input instanceof HTMLInputElement) {
    input.showPicker?.()
  }
}

onMounted(async () => {
  window.addEventListener('keydown', handleEsc)

  if (props.taskToEdit) {
    formData.value = {
      description: props.taskToEdit.description,
      start_date: props.taskToEdit.start_date || "",
      category_id: props.taskToEdit.category_id || '',
      due_date: '',
      due_time: '',
      priority: props.taskToEdit.priority,
      status: props.taskToEdit.status,
      reminder_enabled: props.taskToEdit.reminder_enabled ?? false,
      reminder_minutes: props.taskToEdit.reminder_minutes ?? 0,
      recurrence_rule: props.taskToEdit.recurrence_rule || ''
    }

    if (props.taskToEdit.due_at) {
      const d = new Date(props.taskToEdit.due_at)
      const offset = d.getTimezoneOffset() * 60000
      const localIso = new Date(d.getTime() - offset).toISOString()
      formData.value.due_date = props.taskToEdit.due_date || localIso.slice(0, 10)
      formData.value.due_time = props.taskToEdit.due_date ? '' : localIso.slice(11, 16)
    }
  }
  
  originalDate.value = formData.value.due_date
  loadRepeat(formData.value.recurrence_rule)
  originalForm = formSignature()
  await nextTick()
  if (descInput.value) {
    descInput.value.focus()
    adjustHeight()
  }
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleEsc)
})

const saveTask = async (another = false) => {
  if (saving.value) return
  if (!formData.value.description.trim()) {
    saveError.value = 'Введи текст задачи.'
    descInput.value?.focus()
    return
  }
  if (freq.value && (!Number.isInteger(interval.value) || interval.value < 1 || interval.value > 9999)) {
    saveError.value = 'Укажи интервал от 1 до 9999'
    return
  }
  if (formData.value.start_date && firstDate.value && formData.value.start_date > firstDate.value) {
    saveError.value = 'Начало задачи позже срока выполнения.'
    return
  }
  saving.value = true
  saveError.value = ''

  const category_id = formData.value.category_id
  const due_date = firstDate.value
  const payload: any = { ...formData.value, due_date, recurrence_rule: rule.value }
  payload.start_date ||= null
  if (payload.category_id === '') payload.category_id = null
  
  if (payload.due_date && payload.due_time) {
    payload.due_at = new Date(`${payload.due_date}T${payload.due_time}`).toISOString()
    payload.due_date = null
  } else {
    payload.due_at = null
  }
  
  if (!payload.due_date) payload.due_date = null
  delete payload.due_time

  if (payload.recurrence_rule === '') payload.recurrence_rule = null

  payload.reminder_enabled = payload.status !== 'cancelled' && Boolean(payload.reminder_enabled)
  payload.reminder_minutes = Number(payload.reminder_minutes) || 0

  try {
    const previous = savedTask?.id || props.taskToEdit?.id
    const signature = JSON.stringify(payload)
    if (!savedTask && props.taskToEdit && formSignature() === originalForm) {
      // У вложений и подзадач собственные запросы и версии.
      savedTask = props.taskToEdit
      savedPayload = signature
    } else if (!savedTask || signature !== savedPayload) {
      savedTask = previous ? await store.updateTask(previous, { ...payload, revision: savedTask?.revision ?? props.taskToEdit?.revision }, children.value?.detached()) : await store.createTask(payload)
      savedPayload = signature
    }
    try {
      await children.value?.save(savedTask!)
    } catch (error) {
      saveError.value = 'Основная задача сохранена. Проверь подзадачи. ' + (error as Error).message
      return
    }
    try {
      await images.value?.save(savedTask!)
      const local = store.tasks.find(t => t.id === savedTask?.id)
      if (local && savedTask) local.has_images = savedTask.has_images
    } catch (error) {
      saveError.value = 'Задача сохранена, вложения не обновлены. ' + (error instanceof Error ? error.message : 'Повтори сохранение.')
      return
    }
    if (!props.taskToEdit) {
      if (another) {
        savedTask = undefined
        savedPayload = ''
        images.value?.reset()
        children.value?.reset()
        showStart.value = false
        emit('refresh')
        loadRepeat()
        formData.value = { ...emptyTask(), category_id, due_date }
        await nextTick()
        adjustHeight()
        descInput.value?.focus()
        return
      }
    }
    emit('saved')
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally { saving.value = false }
}

const deleteTask = async () => {
  if (props.taskToEdit && confirm('Точно удалить задачу?')) {
    try {
      await store.deleteTask(props.taskToEdit.id, props.taskToEdit.revision)
      emit('saved')
    } catch (e) { saveError.value = e instanceof Error ? e.message : String(e) }
  }
}
</script>

<template>
  <div class="modal-overlay" @click.self="!saving && $emit('close')">
    <div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="task-modal-title" @paste="images?.paste($event)">
      <div class="modal-header">
        <h2 id="task-modal-title">{{ taskToEdit ? 'Редактировать задачу' : 'Новая задача' }}</h2>
        <button class="close-btn" type="button" aria-label="Закрыть" @click="!saving && $emit('close')" title="Закрыть (Esc)">&times;</button>
      </div>

      <div class="modal-body" :inert="saving">
        <div class="filter-group">
          <textarea 
            ref="descInput"
            placeholder="Текст задачи"
            aria-label="Текст задачи"
            v-model="formData.description" 
            class="form-control auto-resize-textarea" 
            rows="1" 
            required
            @input="adjustHeight"
            @keydown.ctrl.enter="saveTask()"
            @keydown.meta.enter="saveTask()"
          ></textarea>
          <TaskImages ref="images" :task="taskToEdit" :busy="saving" />
        </div>

        <TaskChildren v-if="!taskToEdit?.parent_task_id" ref="children" :task="taskToEdit" :project="formData.category_id" />
        <div class="filter-group">
          <CategoryCombobox v-model="formData.category_id" :categories="store.categories" />
        </div>

        <div class="task-datetime-row" :class="{ period: showStart }">
          <div v-if="showStart">
            <div class="date-title">
              <label for="task-start">Начало</label>
              <button type="button" aria-label="Убрать начало" title="Убрать начало" @click="showStart = false; formData.start_date = ''">×</button>
            </div>
            <input id="task-start" type="date" aria-label="Дата начала" class="form-control" v-model="formData.start_date" @click="showNativePicker" />
          </div>
          <div>
            <div class="date-title">
              <label for="task-due">Срок</label>
              <button v-if="!showStart" type="button" @click="showStart = true">+ Дата начала</button>
            </div>
            <input id="task-due" type="date" class="form-control" v-model="formData.due_date" @click="showNativePicker" />
          </div>
          <div class="due-time">
            <label class="date-title" for="task-time">Время</label>
            <input id="task-time" type="time" class="form-control" v-model="formData.due_time" @click="showNativePicker" />
          </div>
        </div>

        <div class="filter-group">
          <div class="repeat-row">
            <select id="frequency" aria-label="Повтор" :value="freq" @change="setFrequency" class="form-control">
              <option value="">Без повтора</option>
              <option value="DAILY">Каждый день</option>
              <option value="WEEKLY">Каждую неделю</option>
              <option value="MONTHLY">Каждый месяц</option>
              <option value="YEARLY">Каждый год</option>
            </select>
            <template v-if="freq">
              <span>Раз в</span>
              <input aria-label="Интервал" class="form-control" type="number" min="1" max="9999" v-model.number="interval">
              <span>{{ units[freq] }}</span>
            </template>
          </div>
          <div v-if="freq==='WEEKLY'" class="week" role="group" aria-label="Дни недели">
            <button type="button" v-for="(day,i) in weekdays" :key="day" :aria-pressed="days.includes(day)"
              @click="days = days.includes(day) ? days.filter(d=>d!==day) : [...days,day]">{{ labels[i] }}</button>
          </div>
          <div v-if="freq==='MONTHLY'" class="repeat-row">
            <label for="monthday">Число месяца</label>
            <select id="monthday" class="form-control" v-model.number="monthDay">
              <option :value="0">По сроку</option>
              <option v-for="n in 31" :key="n" :value="n">{{n}}</option>
            </select>
          </div>
          <small v-if="freq==='MONTHLY' && monthDay>28">В коротком месяце — в последний день.</small>
          <small v-if="freq==='WEEKLY' && !days.length">День недели определяется по сроку.</small>
          <small v-if="firstDate !== formData.due_date">Первая дата — {{ firstDate.split('-').reverse().join('.') }}</small>
        </div>

        <div class="filter-group">
          <div class="priority-selector" role="group" aria-label="Приоритет">
            <button 
              v-for="priority in TASK_PRIORITIES"
              :key="priority.value"
              type="button" 
              class="priority-circle"
              :class="[priority.value, { selected: formData.priority === priority.value }]"
              :aria-label="priority.label"
              :aria-pressed="formData.priority === priority.value"
              :title="priority.label"
              @click="formData.priority = priority.value"
            ></button>
          </div>
        </div>

        <div v-if="formData.status !== 'cancelled'" class="reminder-row">
          <label class="checkbox-label">
            <input type="checkbox" v-model="formData.reminder_enabled" />
            Напомнить за
          </label>
          <input type="number" v-model.number="formData.reminder_minutes" class="form-control"
            min="0" inputmode="numeric" aria-label="Минут до срока" :disabled="!formData.reminder_enabled" />
          <span>мин до срока</span>
        </div>
      </div>

      <div class="modal-footer-container">
        <p v-if="saveError" role="alert">{{saveError}}</p>
        <small v-if="taskToEdit && formData.status === 'cancelled' && freq" class="modal-hint">Отмена остановит все следующие повторы.</small>
        <div class="modal-footer" :class="{ editing: taskToEdit }">
          <div v-if="taskToEdit" class="modal-delete-slot">
            <button v-if="taskToEdit" class="btn btn-danger modal-delete-button" :disabled="saving" type="button" @click="deleteTask" title="Удалить" aria-label="Удалить задачу">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/></svg>
            </button>
          </div>
          <select v-if="taskToEdit" v-model="formData.status" class="task-status" :disabled="saving" aria-label="Статус задачи" title="Статус задачи">
            <option v-for="option in statusOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <div class="modal-footer-actions" :class="{ creating: !taskToEdit }">
            <button class="btn btn-secondary" type="button" @click="!saving && $emit('close')">Отмена</button>
            <button v-if="!taskToEdit" class="btn btn-secondary" type="button" :disabled="saving || !formData.description.trim()" title="Создать и добавить ещё одну задачу с тем же проектом и датой" @click="saveTask(true)">Создать +</button>
            <button class="btn btn-primary" type="button" :disabled="saving" @click="saveTask()">{{saving ? 'Сохранение…' : 'Сохранить'}}</button>
          </div>
        </div>
        <div class="modal-hint">Ctrl+Enter для сохранения</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.task-datetime-row {display:grid; grid-template-columns:minmax(0,1.4fr) minmax(0,1fr)}
.task-datetime-row.period {grid-template-columns:repeat(2,minmax(0,1fr)) minmax(104px,.75fr)}
.task-datetime-row input {min-width:0; padding-inline:6px; font-size:14px}
.date-title {display:flex; align-items:center; justify-content:space-between; height:26px; font-size:13px}
.date-title button {background:none; border:0; color:#74daba; font:inherit; cursor:pointer; padding:0}
.period .date-title button {font-size:19px; width:26px}
@media(max-width:475px) {
  .task-datetime-row.period {grid-template-columns:repeat(2,minmax(0,1fr))}
  .period .due-time {grid-column:1/-1; display:flex; align-items:center; gap:10px}
  .period .due-time input {flex:1}
  .date-title button {font-size:12px}
  .task-datetime-row input {padding-inline:3px}
}
.editing { gap:8px }
.editing .btn, .task-status { height:44px; padding-block:0; font-size:15px }
.editing .modal-delete-button { width:44px; padding:0 }
.editing .modal-footer-actions { flex:none }
.task-status {
  min-width:0; flex:1; padding-inline:10px; cursor:pointer; color-scheme:dark;
  color:var(--color-heading); background:var(--color-background-mute);
  border:1px solid var(--color-border-hover); border-radius:8px;
}
@media (max-width:420px) {
  .editing, .editing .modal-footer-actions { gap:5px }
  .editing .modal-footer-actions .btn { width:auto; padding-inline:7px; font-size:14px }
  .task-status { padding-inline:4px; font-size:14px }
}
@media (max-width:350px) {
  .editing .modal-footer-actions .btn { padding-inline:4px; font-size:12px }
  .task-status { padding-inline:1px; font-size:13px }
}
.creating { margin-left:auto; flex-wrap:wrap; justify-content:flex-end; }
@media (max-width:720px) {
  .modal-footer-actions.creating { gap:5px; }
  .modal-footer-actions.creating .btn { flex:1 0 auto; width:auto; padding-inline:6px; white-space:nowrap; font-size:14px; }
}
.reminder-row {
  display:flex;
  align-items:center;
  gap:7px;
  width:fit-content;
  max-width:100%;
  padding:4px 11px;
  border-radius:10px;
  background:rgba(255,255,255,.045);
  white-space:nowrap;
  font-size:clamp(12px, 3.75vw, 13px);
}
.reminder-row:has(:checked) { background:rgba(101,219,177,.08) }
.reminder-row .checkbox-label { font:inherit; gap:8px; min-height:30px }
.reminder-row input[type=checkbox] {
  appearance:none;
  display:grid;
  place-items:center;
  margin:0;
  width:19px;
  height:19px;
  border:1.5px solid #87938e;
  border-radius:5px;
  cursor:pointer;
}
.reminder-row input:checked { background:#65dbb1; border-color:#65dbb1 }
.reminder-row input:checked::after {
  content:"";
  width:6px;
  height:10px;
  border:solid #103d30;
  border-width:0 2px 2px 0;
  transform:translateY(-1px) rotate(45deg);
}
.reminder-row input:focus-visible { outline:2px solid #65dbb1; outline-offset:0 }
.reminder-row .form-control {
  appearance:textfield;
  width:52px;
  min-width:0;
  min-height:0;
  height:28px;
  padding:0 2px;
  text-align:center;
  font-variant-numeric:tabular-nums;
}
.reminder-row input::-webkit-inner-spin-button,
.reminder-row input::-webkit-outer-spin-button { appearance:none; margin:0 }
.reminder-row .form-control:disabled { opacity:.5 }
.repeat-row {display:flex;align-items:center;gap:6px;white-space:nowrap;font-size:13px}
.repeat-row .form-control {min-width:0;width:auto;flex:1;padding:6px;font-size:14px;height:36px}
.repeat-row input.form-control {flex:0 0 52px}
.week {display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px}
.week button {cursor:pointer;border:1px solid var(--color-border);border-radius:8px;color:inherit;background:var(--color-background-mute);padding:0;height:36px}
.week button[aria-pressed=true] {background:#65dbb1;color:#10271e;font-weight:700}
.modal-body {gap:10px}
.modal-header {margin-bottom:12px}
</style>
