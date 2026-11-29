<script setup lang="ts">
/**
 * 帮助中心抽屉（2026-09-13 迭代）：左下角 UserCard 帮助按钮唤起，替换原型占位 toast。
 * 纯静态内容（快速上手/常用操作速查/常见问题/故障速查/关于与支持），无后端依赖；
 * 文案全部来自 ./texts.json（JSON 豁免硬编码扫描同 kb 先例）；
 * 抽屉壳与分区卡布局同 SkillDetailDrawer 先例；只读，关闭即销毁。
 */
import texts from './texts.json'

const emit = defineEmits<{
  close: []
}>()

const t = texts
</script>

<template>
  <!-- 抽屉遮罩 + 右侧面板（同 SkillDetailDrawer 先例布局） -->
  <div class="fixed inset-0 z-40 bg-black/20" @click="emit('close')"></div>
  <aside class="drawer">
    <div class="flex items-center gap-2 border-b border-line px-5 py-3.5">
      <span class="text-title text-ink">{{ t.drawer.title }}</span>
      <span class="flex-1"></span>
      <button
        type="button"
        class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
        @click="emit('close')"
      >
        {{ t.drawer.close }}
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div class="flex flex-col gap-4">
        <!-- 快速上手 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">{{ t.quick.title }}</div>
          <ol class="flex flex-col gap-2.5 px-4 py-3">
            <li v-for="(s, i) in t.quick.steps" :key="s.title" class="flex gap-2.5">
              <span class="mt-px flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sidebar text-[11px] font-semibold text-ink-secondary">{{ i + 1 }}</span>
              <p class="text-[12px] leading-[1.7] text-ink-secondary">
                <span class="font-medium text-ink">{{ s.title }}</span>
                <span class="ml-1.5">{{ s.desc }}</span>
              </p>
            </li>
          </ol>
        </div>

        <!-- 常用操作速查 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">{{ t.ops.title }}</div>
          <div class="flex flex-col gap-2 px-4 py-3">
            <div v-for="r in t.ops.rows" :key="r.op" class="flex gap-3 text-[12px] leading-[1.7]">
              <span class="w-28 shrink-0 font-medium text-ink">{{ r.op }}</span>
              <span class="text-ink-secondary">{{ r.desc }}</span>
            </div>
          </div>
        </div>

        <!-- 常见问题 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">{{ t.faq.title }}</div>
          <div class="flex flex-col gap-3 px-4 py-3">
            <div v-for="item in t.faq.items" :key="item.q">
              <p class="text-[12.5px] font-medium text-ink">{{ item.q }}</p>
              <p class="mt-1 text-[12px] leading-[1.7] text-ink-secondary">{{ item.a }}</p>
            </div>
          </div>
        </div>

        <!-- 故障速查 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">{{ t.trouble.title }}</div>
          <div class="flex flex-col gap-2.5 px-4 py-3">
            <div v-for="r in t.trouble.rows" :key="r.symptom">
              <p class="text-[12.5px] font-medium text-ink">{{ r.symptom }}</p>
              <p class="mt-0.5 text-[12px] leading-[1.7] text-ink-secondary">{{ r.fix }}</p>
            </div>
          </div>
        </div>

        <!-- 关于与支持 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">{{ t.about.title }}</div>
          <div class="flex flex-col gap-1.5 px-4 py-3">
            <p v-for="l in t.about.lines" :key="l" class="text-[12px] leading-[1.7] text-ink-secondary">{{ l }}</p>
          </div>
        </div>
      </div>
    </div>
  </aside>
</template>
