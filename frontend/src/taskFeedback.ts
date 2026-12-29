import { reactive, ref } from 'vue'

export const savingStatus = reactive(new Set<string>())
export const notice = ref({ id: 0, text: '', title: '', failed: false })
let timer: ReturnType<typeof setTimeout>

export function show(text: string, title: string, failed = false) {
  clearTimeout(timer)
  notice.value = { id: notice.value.id + 1, text, title, failed }
  timer = setTimeout(() => { notice.value.text = '' }, failed ? 5200 : 2800)
}

export async function saveStatus(id: string, title: string, action: () => Promise<unknown>, restore = false) {
  if (savingStatus.has(id)) return
  savingStatus.add(id)
  try {
    await action()
    show(restore ? 'Задача снова в работе' : 'Задача выполнена', title)
  } catch (error) {
    show('Не удалось изменить статус', error instanceof Error ? error.message : title, true)
    throw error
  } finally {
    savingStatus.delete(id)
  }
}

const day = new Intl.DateTimeFormat('sv-SE', {timeZone:'Europe/Samara'}).format(new Date()).slice(5)
export const holidays = day >= '12-15' || day <= '01-14'
export const festive = ref(true)
try { festive.value = localStorage.getItem('jetplan-winter') !== 'off' } catch {}
export function toggleWinter() {
  festive.value = !festive.value
  try { localStorage.setItem('jetplan-winter', festive.value ? 'on' : 'off') } catch {}
}
export const colors = ['#ffc859','#ff6579','#63e9be','#99caff','#ffab57']
