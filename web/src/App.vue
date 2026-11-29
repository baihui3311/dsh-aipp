<script setup lang="ts">
/** 根组件：router-view + 全局 toast 渲染（useToast 单例，见 composables/useToast.ts） */
import { useToast } from './composables/useToast'

const { items } = useToast()
</script>

<template>
  <router-view />

  <!-- 全局 toast（顶部居中，自动消隐） -->
  <div class="pointer-events-none fixed inset-x-0 top-5 z-50 flex flex-col items-center gap-2">
    <transition-group name="toast">
      <div
        v-for="t in items"
        :key="t.id"
        class="pointer-events-auto rounded-full px-4 py-2 text-[13px] shadow-pop"
        :class="{
          'bg-ink text-white': t.kind === 'info',
          'bg-primary text-white': t.kind === 'success',
          'bg-[#c0342b] text-white': t.kind === 'error',
        }"
      >
        {{ t.text }}
      </div>
    </transition-group>
  </div>
</template>

<style scoped>
.toast-enter-active,
.toast-leave-active {
  transition: all 0.25s ease;
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(-8px);
}
</style>
