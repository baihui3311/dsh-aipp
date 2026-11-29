<script setup lang="ts">
/**
 * 当前用户卡片：头像首字符 / 姓名 / 角色徽标 / 帮助 / 设置 / 退出登录。
 * 展示口径以目录接口 user 块为准（前端唯一业务数据来源），登录档案兜底。
 * 设置齿轮接 /settings 个人设置页（2026-09-05 迭代）；帮助接 HelpCenterDrawer 帮助中心抽屉（2026-09-13 迭代）。
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import { useCatalogStore } from '../../stores/catalog'
import { useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import HelpCenterDrawer from '../help/HelpCenterDrawer.vue'

const auth = useAuthStore()
const catalog = useCatalogStore()
const datasource = useDatasourceStore()
const router = useRouter()
const toast = useToast()
const helpOpen = ref(false)

const displayName = computed(() => catalog.user?.name ?? auth.user?.name ?? '')
const roleLabel = computed(() => catalog.user?.role_label ?? auth.roleLabel)
const avatarText = computed(() => catalog.user?.avatar_text ?? displayName.value.slice(0, 1))

function goSettings(): void {
  router.push('/settings')
}

async function onLogout(): Promise<void> {
  await auth.logout()
  catalog.reset()
  datasource.reset()
  toast.show('已退出登录', 'info')
  await router.replace('/login')
}
</script>

<template>
  <div class="mt-1.5 flex items-center border-t border-line pt-2">
    <!-- 头像（首字符，近黑/品牌蓝渐变随主题） -->
    <div class="avatar-gradient flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[13px] font-semibold text-white">
      {{ avatarText }}
    </div>

    <div class="ml-2.5 min-w-0 flex-1">
      <div class="truncate text-[14px] font-medium text-ink">{{ displayName }}</div>
      <span
        v-if="roleLabel"
        class="mt-0.5 inline-block rounded-lg bg-primary-light px-[7px] py-px text-[10px] text-ink-secondary"
      >{{ roleLabel }}</span>
    </div>

    <div class="flex gap-1.5">
      <button type="button" title="帮助" class="ua-btn" @click="helpOpen = true">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9" /><path d="M9.5 9a2.5 2.5 0 1 1 5 0c0 1.5-2 2-2 4M12 18v.5" /></svg>
      </button>
      <button type="button" title="设置" class="ua-btn" @click="goSettings">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3" /><path d="M12 1v3M12 20v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M1 12h3M20 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" /></svg>
      </button>
      <button type="button" title="退出登录" class="ua-btn" @click="onLogout">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" /></svg>
      </button>
    </div>
  </div>

  <HelpCenterDrawer v-if="helpOpen" @close="helpOpen = false" />
</template>

<style scoped>
.ua-btn {
  @apply flex h-7 w-7 items-center justify-center rounded-md text-ink-faint transition-colors duration-150 hover:bg-muted;
}
</style>
