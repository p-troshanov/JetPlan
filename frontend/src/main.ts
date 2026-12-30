// frontend/src/main.ts
import './assets/main.css'

import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'

const app = createApp(App)

app.use(createPinia())
app.use(router)

// Safari на iOS может игнорировать ограничения масштаба viewport.
if (window.matchMedia('(pointer: coarse)').matches) {
  document.addEventListener('gesturestart', event => event.preventDefault(), { passive: false })
}

app.mount('#app')

// Новая сборка или перезапуск API автоматически обновляет открытую страницу.
let loadedVersion = ''
setInterval(async () => {
  try {
    const response = await fetch('/api/version', { cache: 'no-store' })
    if (!response.ok) return
    const { version } = await response.json()
    if (loadedVersion && loadedVersion !== version) {
      // Не прерываем ввод в форме: обновление произойдёт после выхода из поля.
      const active = document.activeElement
      if (document.querySelector('#task-modal-title, dialog.note-sheet[open]') || active?.matches('input, textarea, [contenteditable="true"]')) return
      window.location.reload()
    }
    loadedVersion = version
  } catch { /* API кратковременно недоступен при перезапуске. */ }
}, 3000)
