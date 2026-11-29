import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { onSessionExpired } from './api/http'
import { useAuthStore } from './stores/auth'
import { useCatalogStore } from './stores/catalog'
import { useChatStore } from './stores/chat'
import { useDatasourceStore } from './stores/datasource'
import { useLocaleStore } from './stores/locale'
import './styles/main.css'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

// 会话过期（refresh 失败）：清登录态与目录/对话缓存 → 跳登录页（防串号）
onSessionExpired(() => {
  const auth = useAuthStore(pinia)
  const catalog = useCatalogStore(pinia)
  const chat = useChatStore(pinia)
  const datasource = useDatasourceStore(pinia)
  auth.forceLogout()
  catalog.reset()
  chat.reset()
  datasource.reset()
  if (router.currentRoute.value.path !== '/login') {
    router.replace({ path: '/login' }).catch(() => {})
  }
})

// 042 多语言：启动即拉当前语言 bundle（免鉴权 /i18n/bundle，登录页可切换）
useLocaleStore(pinia).init().catch(() => {})

app.mount('#app')
