<script setup lang="ts">
import { onMounted, ref } from 'vue'
import WorkspaceHeader from '../components/WorkspaceHeader.vue'
import { useUserStore } from '../stores/user'

const user = useUserStore()
const displayName = ref(user.profile?.first_name ?? '')
const nameStatus = ref('')
const savingName = ref(false)

async function saveName() {
  if (savingName.value || !displayName.value.trim()) return
  savingName.value = true
  const result = await user.updateProfile({ first_name: displayName.value.trim() })
  if (result.ok) displayName.value = user.profile?.first_name ?? ''
  nameStatus.value = result.ok ? 'Имя сохранено' : result.error || 'Не удалось сохранить имя'
  savingName.value = false
}

const hotkey = ref(user.profile?.task_hotkey || 'ctrl+q')
const message = ref('')
const invite = ref('')
const inviteMessage = ref('')
const inviting = ref(false)

type RolloverMode = 'off' | 'undated' | 'today'
const rolloverMode = ref<RolloverMode>('off')
const savedRolloverMode = ref<RolloverMode>('off')
const rolloverReady = ref(false)
const rolloverBusy = ref(false)
const rolloverError = ref('')
const rolloverMessage = ref('')

async function rolloverSettings(saveMode?: RolloverMode) {
  rolloverBusy.value = true
  rolloverError.value = ''
  rolloverMessage.value = ''
  try {
    const response = await fetch('/api/settings/overdue-rollover', saveMode === undefined ? undefined : {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: saveMode }),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Не удалось получить настройки переноса')
    rolloverMode.value = savedRolloverMode.value = data.mode
    rolloverReady.value = true
    if (saveMode !== undefined) rolloverMessage.value = 'Настройка сохранена'
  } catch (error) {
    rolloverError.value = error instanceof Error ? error.message : 'Сервер недоступен'
  } finally {
    rolloverBusy.value = false
  }
}

onMounted(() => rolloverSettings())

async function save() {
  const result = await user.updateProfile({ task_hotkey: hotkey.value.trim() })
  message.value = result.ok ? 'Сохранено' : result.error || 'Ошибка'
}

async function createInvite() {
  inviting.value = true
  inviteMessage.value = ''
  try {
    const response = await fetch('/api/invites', { method: 'POST' })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Не удалось создать приглашение')
    invite.value = data.url
  } catch (error) {
    inviteMessage.value = error instanceof Error ? error.message : 'Сервер недоступен'
  } finally {
    inviting.value = false
  }
}

async function copyInvite() {
  try {
    await navigator.clipboard.writeText(invite.value)
    inviteMessage.value = 'Ссылка скопирована'
  } catch {
    inviteMessage.value = 'Выдели и скопируй ссылку из поля.'
  }
}
</script>

<template>
  <main>
    <WorkspaceHeader />
    <h1>Настройки</h1>
    <div class="grid">
    <section>
      <h2><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 7 0 0 1 16 0"/></svg>Профиль</h2>
      <form @submit.prevent="saveName">
        <label for="display-name">Имя в JetPlan</label>
        <div class="row">
          <input id="display-name" v-model="displayName" autocomplete="nickname" maxlength="60" required :disabled="savingName" @input="nameStatus = ''" />
          <button :disabled="savingName || !displayName.trim() || displayName.trim() === user.profile?.first_name">{{ savingName ? 'Сохраняю…' : 'Сохранить' }}</button>
        </div>
        <p v-if="nameStatus" role="status">{{ nameStatus }}</p>
      </form>
    </section>
    <section class="rollover" aria-labelledby="rollover-title">
      <h2 id="rollover-title"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-13 5h8m-3-3 3 3-3 3"/></svg>Перенос просроченных задач</h2>
      <p>Каждый день после полуночи по Самаре JetPlan проверяет открытые задачи с истёкшим сроком.</p>
      <form v-if="rolloverReady" @submit.prevent="rolloverSettings(rolloverMode)">
        <fieldset :disabled="rolloverBusy" @change="rolloverMessage = ''; rolloverError = ''">
          <legend>Что делать с просроченными задачами?</legend>
          <label><input v-model="rolloverMode" type="radio" value="off" name="mode" /> <span><b>Оставлять как есть</b><small>Срок останется в прошлом.</small></span></label>
          <label><input v-model="rolloverMode" type="radio" value="undated" name="mode" /> <span><b>Убирать дату</b><small>Задачи перейдут в список без срока.</small></span></label>
          <label><input v-model="rolloverMode" type="radio" value="today" name="mode" /> <span><b>Переносить на сегодня</b><small>Срок изменится на текущую дату.</small></span></label>
        </fieldset>
        <p v-if="rolloverMode !== 'off'">Повторяющиеся задачи сохраняют срок до выполнения или пропуска. Затем выбирается ближайший будущий срок по расписанию.</p>
        <p v-if="rolloverMode !== savedRolloverMode && !rolloverBusy && !rolloverError" role="status">Изменения не сохранены</p>
        <button type="submit" :disabled="rolloverBusy || rolloverMode === savedRolloverMode">{{ rolloverBusy ? 'Сохраняем…' : 'Сохранить перенос' }}</button>
      </form>
      <p v-if="rolloverBusy && !rolloverReady" role="status">Загружаю настройку…</p>
      <p v-if="rolloverError" role="alert">{{ rolloverError }}</p>
      <button v-if="!rolloverReady && rolloverError" type="button" @click="rolloverSettings()">Повторить загрузку</button>
      <p v-if="rolloverMessage" role="status">{{ rolloverMessage }}</p>
    </section>
    <section>
      <h2><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8"/></svg>Горячие клавиши</h2>
      <form @submit.prevent="save">
        <label for="hotkey">Сочетание клавиш для новой задачи</label>
        <div class="row"><input id="hotkey" v-model="hotkey" placeholder="ctrl+q" required @input="message = ''" /><button>Сохранить</button></div>
        <p v-if="message" role="status">{{ message }}</p>
      </form>
    </section>
    <section v-if="user.profile?.is_owner">
      <h2><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="4"/><path d="M2 20v-1a7 6 0 0 1 14 0v1m0-10h6m-3-3v6"/></svg>Приглашение в JetPlan</h2>
      <p>Ссылка действует 24 часа и позволяет зарегистрировать один аккаунт.</p>
      <button :disabled="inviting" @click="createInvite">{{ inviting ? 'Создаём…' : 'Создать приглашение' }}</button>
      <div v-if="invite" class="row">
        <input aria-label="Ссылка приглашения" :value="invite" readonly @focus="($event.target as HTMLInputElement).select()" />
        <button @click="copyInvite">Копировать</button>
      </div>
      <p v-if="inviteMessage" role="status">{{ inviteMessage }}</p>
    </section>
    </div>
  </main>
</template>

<style scoped>
main { max-width: 70rem; margin: auto; --accent: #04785a; --wash: #00b68012; }
h1,h2,b,legend { font-weight: 650; color: var(--color-heading); }
h1 { margin: 1.5rem 0 1rem; font-size: 1.85rem; letter-spacing: -.035em; }
.grid { display: grid; grid-template-columns: 1.15fr 1fr; gap: 1rem; align-items: start; grid-template-rows: auto auto 1fr; }
section { min-width: 0; border: 1px solid var(--color-border); border-radius: 18px; padding: clamp(1rem,2.2vw,1.65rem); box-shadow: 0 4px 18px #172f2608; }
.rollover { grid-row: span 3; }
h2 { display: flex; align-items: center; gap: .75rem; font-size: 1.16rem; line-height: 1.3; margin-bottom: .85rem; }
svg { flex: none; width: 40px; height: 40px; padding: 9px; border-radius: 12px; background: var(--wash); stroke: var(--accent); fill: none; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
p,form { font-size: .92rem; }
fieldset { min-width: 0; border: none; padding: 0; margin-top: 1rem; }
legend { padding: 0; }
fieldset label { display: flex; align-items: center; gap: .8rem; margin-top: .55rem; padding: .7rem .85rem; border-radius: 12px; border: 1px solid var(--color-border); cursor: pointer; }
fieldset label:hover { background: var(--color-background-soft); }
fieldset label:has(:checked) { background: var(--wash); border-color: var(--accent); }
small { display: block; font-size: .84rem; }
input,button { font: inherit; }
input[type=radio] { flex: none; width: 18px; height: 18px; accent-color: var(--accent); }
.row { display: flex; gap: .6rem; margin-top: .8rem; flex-wrap: wrap; }
.row input { flex: 1 1 8rem; min-width: 0; background: var(--color-background-soft); color: var(--color-heading); border: 1px solid var(--color-border); border-radius: 10px; padding: .55rem .8rem; font-size: 1rem; }
button { min-height: 44px; padding: .55rem 1rem; border: none; border-radius: 10px; background: #04785a; color: white; font-weight: 600; cursor: pointer; font-size: .9rem; }
button:hover:enabled { background: #055d48; }
button:disabled { background: var(--color-background-mute); color: var(--color-text); cursor: default; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
section > button, form > button, p + p, fieldset + p, [role] { margin-top: .9rem; }
[role=alert] { color: #da4949; }
@media all { main { --accent: #52dcb1; } section { background: var(--color-background-soft); } }
@media (max-width: 800px) { .grid { display: flex; flex-direction: column; align-items: stretch; } }
@media (max-width: 440px) { button,.row input { flex-basis: 100%; width: 100%; } h2 { font-size: 1.06rem; } }
</style>
