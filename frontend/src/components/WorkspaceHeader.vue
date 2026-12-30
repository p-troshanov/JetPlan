<script setup lang="ts">
import { useUserStore } from '../stores/user'
import { festive, holidays, toggleWinter, colors } from '../taskFeedback'
const user = useUserStore()
const logout=async()=>{await fetch('/api/login/logout',{method:'POST'});window.location.reload()}
</script>
<!-- frontend/src/components/WorkspaceHeader.vue -->
<!-- Отображает общую навигацию авторизованного рабочего пространства JetPlan. -->


<template>
  <div v-if="holidays && user.profile?.is_owner && festive" class="lights" aria-hidden="true">
    <svg v-for="k in 9" :key="k" width="216" height="28" viewBox="0 0 216 28">
      <path d="M0 2Q108 25 216 2" fill="none" stroke="#487367" stroke-width="1.5"/>
      <g v-for="(x,i) in [18,54,90,126,162,198]" :key="i"
        :transform="'translate('+x+' '+(2+46*x/216*(1-x/216))+') rotate('+(i%2?12:-12)+')'"
        :style="{color:colors[(i+k)%5],animationDelay:-(i*0.68+k)+'s'}">
        <rect x="-2.5" y="-1" width="5" height="5" rx="1" fill="#729388"/>
        <ellipse cy="7" rx="3.6" ry="5" fill="currentColor"/>
        <ellipse cx="-1" cy="6" rx="1" ry="2" fill="white" opacity=".8"/>
      </g>
    </svg>
  </div>
  <header class="workspace-header" :class="{winter: holidays && user.profile?.is_owner}">
    <RouterLink class="workspace-brand" to="/">JetPlan · {{ user.profile?.first_name || user.profile?.username }}</RouterLink>

    <nav class="workspace-nav" aria-label="Разделы рабочего пространства">
      <RouterLink class="workspace-nav-link" to="/">Задачи</RouterLink>
      <RouterLink class="workspace-nav-link" to="/kanban">Канбан</RouterLink>
      <RouterLink class="workspace-nav-link" to="/gantt">Гант</RouterLink>
      <RouterLink class="workspace-nav-link" to="/notes">Заметки</RouterLink>
      <RouterLink class="workspace-nav-link" to="/projects">Проекты</RouterLink>
      <div class="workspace-actions">
        <button v-if="holidays && user.profile?.is_owner" class="workspace-nav-link workspace-icon tree"
          aria-label="Новогоднее настроение" :aria-pressed="festive" :title="festive ? 'Выключить украшения' : 'Включить украшения'" @click="toggleWinter">🎄</button>
        <RouterLink class="workspace-nav-link workspace-icon" to="/settings" aria-label="Настройки" title="Настройки">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h2.5m5 0H20M4 17h8.5m5 0H20"/><circle cx="9" cy="7" r="2.5"/><circle cx="15" cy="17" r="2.5"/></svg>
        </RouterLink>
        <button class="workspace-nav-link workspace-icon" type="button" aria-label="Выйти" title="Выйти" @click="logout">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11 5H5v14h6m-2-7h11m-4-4 4 4-4 4"/></svg>
        </button>
      </div>
    </nav>
  </header>
</template>

<style scoped>
.workspace-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1.5rem;
  width: 100%;
  margin-bottom: 2rem;
  padding: 0 1rem;
}

.workspace-brand {
  overflow-wrap: anywhere;
  padding: 0;
  color: var(--color-heading);
  font-size: 1.2rem;
  font-weight: 800;
}

.workspace-brand:hover {
  background: transparent;
}

.workspace-nav {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.workspace-nav-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 2.5rem;
  padding: 0.5rem 0.85rem;
  color: var(--color-text);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 8px;
  font: inherit;
  font-size: 0.9rem;
  font-weight: 600;
  line-height: 1.4rem;
  cursor: pointer;
  transition: background-color 0.2s ease, border-color 0.2s ease, color 0.2s ease;
}

.workspace-nav-link:hover {
  color: var(--color-heading);
  background: var(--color-background-mute);
  border-color: var(--color-border);
}

.workspace-nav-link:focus-visible {
  outline: 2px solid hsla(160, 100%, 37%, 0.8);
  outline-offset: 2px;
}

.workspace-nav-link.router-link-exact-active {
  color: hsla(160, 100%, 32%, 1);
  background: hsla(160, 100%, 37%, 0.1);
  border-color: hsla(160, 100%, 37%, 0.24);
}

.workspace-actions { display: flex; justify-content: flex-end; gap: .35rem; }
.workspace-nav .workspace-icon { width: 2.75rem; min-height: 2.75rem; padding: 0; border-color: var(--color-border); }
.workspace-icon svg { width: 1.2rem; height: 1.2rem; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }

@media (max-width: 720px) {
  .workspace-header {
    align-items: flex-start;
    flex-direction: column;
    margin-bottom: 1.25rem;
    padding: 0;
  }

  .workspace-nav {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
  }

  .workspace-nav-link {
    width: 100%;
    min-height: 2.75rem;
    text-align: center;
  }
}

@media (max-width: 480px) {
  .workspace-header {
    gap: 1rem;
  }

  .workspace-brand {
    font-size: 1.1rem;
  }

  .workspace-nav {
    gap: 0.35rem;
  }

  .workspace-nav-link {
    padding-inline: 0.55rem;
    font-size: 0.85rem;
  }
}
@media(max-width:720px){
.workspace-header {position:relative; gap:4px; margin-bottom:13px}
.workspace-brand {max-width:calc(100% - 104px); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; line-height:44px}
.workspace-nav {grid-template-columns:1fr 1fr .75fr 1.15fr 1.15fr; gap:2px; font-size:13px}
.workspace-actions {position:absolute; right:0; top:0}
.workspace-nav-link {padding:2px; min-height:42px; font-size:clamp(11px,3.55vw,14px)}
}
.lights { display:flex; overflow:hidden; width:100%; height:32px; pointer-events:none; }
.lights svg { flex:none; overflow:visible }
.lights g { filter:drop-shadow(0 1px 5px currentColor); }
.tree { font-size:20px }
.tree[aria-pressed=false] { filter:grayscale(1); opacity:.65 }
@media(max-width:720px){.winter .workspace-brand {max-width:calc(100% - 150px)}}
@media(prefers-reduced-motion:no-preference){
  .lights g {animation:twinkle 3s ease-in-out infinite alternate}
}
@keyframes twinkle {from{opacity:.52} to{opacity:1}}
</style>
