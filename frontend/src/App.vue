<script setup lang="ts">
import { notice, festive, holidays, colors } from './taskFeedback'
import './taskFeedback.css'
import { RouterView } from 'vue-router'
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useUserStore } from './stores/user'

const user = useUserStore()
const winter = computed(() => holidays && user.profile?.is_owner && festive.value)
const celebrate = computed(() => winter.value && notice.value.text === 'Задача выполнена')
const wishes = ['Ещё одно дело позади. Время мандаринки! 🍊', 'Паша, ты сегодня в ударе! ✨', 'На одно дело меньше до каникул 🎄', 'Есть повод налить себе какао ☕']
const ready = ref(false)
const busy = ref(false)
const message = ref('')
const request = ref<{ request_id: string; code: string; telegram_url?: string }>()
const invite = new URLSearchParams(window.location.hash.slice(1)).get('invite') ?? ''
let timer: ReturnType<typeof setTimeout> | undefined
let generation = 0

watchEffect(() => {
  document.title = user.profile ? `JetPlan · ${user.profile.first_name || user.profile.username}` : 'JetPlan'
})

async function loginRequest(path: string, body: object) {
  const response = await fetch('/api/login/' + path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok) throw new Error(data.detail || 'Ошибка входа')
  return data
}

function schedulePoll() {
  const current = generation
  timer = setTimeout(() => { if (current === generation) void poll(current) }, 2000)
}

function enter() {
  if (location.pathname === '/login') location.replace('/')
  else location.reload()
}

async function poll(current: number) {
  try {
    const data = await loginRequest('status', { request_id: request.value?.request_id ?? '' })
    if (current !== generation) return
    if (data.status === 'approved') return enter()
    if (data.status === 'pending' && data.request_id) {
      request.value = data
      message.value = ''
    } else {
      if (request.value) message.value = 'Запрос закрыт или истёк. Начни вход заново.'
      request.value = undefined
    }
  } catch {
    if (current === generation) message.value = 'Сервер недоступен. Попробуй ещё раз.'
  }
  if (current === generation && request.value) schedulePoll()
}

async function start() {
  busy.value = true
  message.value = ''
  try {
    request.value = await loginRequest('request', { invite })
    schedulePoll()
  } catch (error) {
    message.value = error instanceof Error ? error.message : 'Ошибка входа'
  } finally {
    busy.value = false
  }
}

function cancel() {
  generation++
  clearTimeout(timer)
  request.value = undefined
  message.value = ''
}

onMounted(async () => {
  await user.fetchProfile()
  if (user.profile && location.pathname === '/login') return enter()
  if (!user.profile) await poll(generation)
  ready.value = true
})
onUnmounted(cancel)
</script>

<template>
  <div class="app-wrapper">
    <div v-if="winter" class="snow" aria-hidden="true">
      <i v-for="n in 26" :key="n" :style="{left:(n*37%100)+'%',animationDelay:-(n*7%17)+'s',animationDuration:(13+n%9)+'s',fontSize:(7+n%7)+'px'}">{{ n%4 ? '•' : '❄' }}</i>
    </div>
    <div role="status" aria-live="polite" aria-atomic="true">
      <div v-if="notice.text" :key="notice.id" class="status-notice" :class="{ failed: notice.failed }">
        <span aria-hidden="true">{{ notice.failed ? '!' : '✓' }}</span>
        <aside v-if="celebrate" aria-hidden="true" class="burst">
          <i v-for="n in 24" :key="n" :style="{background:colors[n%5], '--x':(n-12.5)*12+'px','--y':-(55+n*31%84)+'px'}"></i>
        </aside>
        <div>{{ celebrate ? wishes[(notice.id-1)%wishes.length] : notice.text }}<small>{{ notice.title }}</small></div>
      </div>
    </div>
    <RouterView v-if="ready && user.profile" />
    <section v-else-if="ready" class="login-shell">
      <h1>JetPlan</h1>
      <p>{{ invite ? 'Регистрация по приглашению через Айзека.' : 'Вход через Айзека в Telegram.' }}</p>
      <button v-if="!request" :disabled="busy" @click="start">
        {{ busy ? 'Загрузка…' : invite ? 'Начать регистрацию' : 'Войти через Telegram' }}
      </button>
      <template v-else>
        <p>Сверь код <strong>{{ request.code }}</strong> и нажми «Впустить» у Айзека.</p>
        <a v-if="request.telegram_url" :href="request.telegram_url" target="_blank" rel="noopener">Открыть Айзека в Telegram</a>
        <button type="button" class="reset" @click="cancel">Начать заново</button>
      </template>
      <p v-if="message" role="status">{{ message }}</p>
    </section>
    <p v-else>Загрузка…</p>
  </div>
</template>

<style scoped>
.login-shell { max-width: 28rem; margin: 12vh auto; padding: 2rem; border: 1px solid var(--color-border); border-radius: 16px; }
.login-shell button, .login-shell a { display: inline-block; margin-top: 1rem; padding: .75rem; border-radius: 8px; font: inherit; }
.login-shell button { background: #007a55; color: white; border: 0; cursor: pointer; }
.login-shell .reset { margin-left: .5rem; background: var(--color-background-mute); color: var(--color-text); }
.login-shell p { margin-top: 1rem; }
.app-wrapper { width: 100%; min-width: 0; min-height: 100dvh; }
.snow {position:fixed;inset:0;pointer-events:none;overflow:hidden;z-index:20;color:#d9f6ff}
.snow i {position:absolute;top:-20px;opacity:.38;font-style:normal;animation:fall linear infinite}
@keyframes fall {0%{transform:translate(-15px,0)}50%{transform:translate(18px,52vh)}100%{transform:translate(-12px,105vh)}}
.burst {position:absolute;left:50%;top:0}
.burst i {position:absolute;width:5px;height:9px;border-radius:2px;animation:pop 1.15s ease-out both}
@keyframes pop {0%{transform:scale(0)}55%{transform:translate(var(--x),var(--y)) rotate(220deg)}100%{transform:translate(var(--x),10px) rotate(480deg);opacity:0}}
@media(max-width:720px){.snow i:nth-child(n+13){display:none}}
@media(prefers-reduced-motion:reduce){.snow,.burst{display:none}}
</style>
