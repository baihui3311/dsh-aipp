<script setup lang="ts">
/** 用户管理折叠区（sys 面板，▶/▼ 切换；菜单数据来自 /app-catalog，按权限下发） */
import { useRouter } from 'vue-router'
import { useCatalogStore } from '../../stores/catalog'
import { useLocaleStore } from '../../stores/locale'
import SvgIcon from '../common/SvgIcon.vue'

const catalog = useCatalogStore()
const localeStore = useLocaleStore()
const router = useRouter()

function onClick(itemRoute: string | null): void {
  if (itemRoute) router.push(itemRoute)
}
</script>

<template>
  <div class="mb-1.5">
    <!-- 折叠头（原型 .user-mgmt-header，标题为 UI 框架文本） -->
    <div class="flex cursor-pointer items-center justify-between" @click="catalog.toggleSys()">
      <span class="text-[12px] font-semibold text-ink-faint">用户管理</span>
      <span class="text-[11px] text-ink-faint">{{ catalog.sysOpen ? '▼' : '▶' }}</span>
    </div>

    <!-- 折叠体（原型 .user-mgmt-body；sys 菜单图标按原型 14px 渲染） -->
    <div v-show="catalog.sysOpen" class="mt-2 flex flex-col">
      <div
        v-for="menu in catalog.sysMenus"
        :key="menu.code"
        class="um-item flex cursor-pointer items-center rounded-lg px-1 py-1.5 text-nav text-ink-secondary transition-colors duration-150 hover:bg-primary-light"
        @click="onClick(menu.route)"
      >
        <span class="mr-2 flex h-4 w-4 shrink-0 items-center justify-center">
          <SvgIcon :svg="menu.icon_svg" :size="14" />
        </span>
        <span class="truncate">{{ localeStore.t('menu', menu.code, menu.name) }}</span>
      </div>
    </div>
  </div>
</template>
