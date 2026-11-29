<script setup lang="ts">
/**
 * 技能详情抽屉（迭代 10，PRD §7.2「SKILL.md 渲染 + 扫描报告 + 绑定智能体清单 + 授权角色清单」）。
 * GET /skills/{id}（契约 §7.4，挂 skill:manage）；SKILL.md 经 renderMarkdown+DOMPurify 渲染（同 MessageBubble D2-10）。
 * 加载失败内联错误行（40301/40401 按 code 分支文案）；抽屉只读，操作回列表行。
 * 文案全部来自 ./texts.json（JSON 豁免硬编码扫描同 kb 先例）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { getSkillDetail } from '../../api/skill'
import { renderMarkdown } from '../../utils/markdown'
import { fmtDateTime } from '../../utils/format'
import { skillErrorText, skillTexts } from './skillShared'
import SkillScanReport from './SkillScanReport.vue'
import type { SkillDetail } from '../../types'

const props = defineProps<{
  skillId: number
}>()

const emit = defineEmits<{
  close: []
}>()

const t = skillTexts
const detail = ref<SkillDetail | null>(null)
const loading = ref(false)
const errorCode = ref<number | null>(null)

const skillMdHtml = computed(() => (detail.value ? renderMarkdown(detail.value.skill_md) : ''))

async function fetchDetail(): Promise<void> {
  loading.value = true
  try {
    detail.value = await getSkillDetail(props.skillId)
    errorCode.value = null
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

const sourceText = computed(() => {
  if (!detail.value) return ''
  const map = {
    upload: t.list.source_upload,
    dialog: t.list.source_dialog,
    market: t.list.source_market,
    suite: t.list.source_suite,
  } as const
  return map[detail.value.source]
})

const reviewText = computed(() => {
  if (!detail.value) return ''
  const map = {
    pending: t.list.review_pending,
    approved: t.list.review_approved,
    rejected: t.list.review_rejected,
  } as const
  return map[detail.value.review_status]
})

onMounted(() => {
  void fetchDetail()
})
</script>

<template>
  <!-- 抽屉遮罩 + 右侧面板（同 KbBaseFormDrawer 先例布局） -->
  <div class="fixed inset-0 z-40 bg-black/20" @click="emit('close')"></div>
  <aside class="drawer drawer--wide">
    <div class="flex items-center gap-2 border-b border-line px-5 py-3.5">
      <span class="text-title text-ink">{{ t.detail.title }}</span>
      <span v-if="detail" class="text-[12px] text-ink-faint">{{ detail.name }}</span>
      <span class="flex-1"></span>
      <button
        type="button"
        class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
        @click="emit('close')"
      >
        {{ t.common.close }}
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div v-if="loading" class="py-16 text-center text-body text-ink-faint">{{ t.common.loading }}</div>

      <div v-else-if="errorCode !== null" class="flex flex-col items-center py-16">
        <div class="text-body text-ink-secondary">{{ skillErrorText(errorCode) }}</div>
        <button
          type="button"
          class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="fetchDetail"
        >
          {{ t.common.retry }}
        </button>
      </div>

      <div v-else-if="detail" class="flex flex-col gap-4">
        <!-- 元信息字段行 -->
        <div class="grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-card border border-line px-4 py-3 text-[12px]">
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_code }}</span>
            <span class="text-ink">{{ detail.code }}</span>
          </div>
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_version }}</span>
            <span class="text-ink">{{ detail.version }}</span>
          </div>
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_source }}</span>
            <span class="text-ink">{{ sourceText }}</span>
          </div>
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_created }}</span>
            <span class="text-ink">{{ fmtDateTime(detail.created_at) }}</span>
          </div>
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_review }}</span>
            <span class="text-ink">{{ reviewText }}</span>
          </div>
          <div class="flex gap-2">
            <span class="w-16 shrink-0 text-ink-faint">{{ t.detail.field_status }}</span>
            <span class="text-ink">
              {{ detail.status === 'enabled' ? t.list.status_enabled : t.list.status_disabled }}
            </span>
          </div>
        </div>

        <!-- SKILL.md 渲染 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">
            {{ t.detail.section_skillmd }}
          </div>
          <div class="md-body px-4 py-3" v-html="skillMdHtml"></div>
        </div>

        <!-- 扫描报告 -->
        <SkillScanReport :report="detail.scan_report" />

        <!-- 绑定智能体清单 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">
            {{ t.detail.section_bindings }}
          </div>
          <div class="px-4 py-3">
            <div v-if="detail.bindings.length === 0" class="py-2 text-[12px] text-ink-faint">
              {{ t.detail.bindings_empty }}
            </div>
            <div v-else class="flex flex-col gap-1.5">
              <div
                v-for="b in detail.bindings"
                :key="b.agent_id"
                class="flex items-center gap-2 text-[12px]"
              >
                <span class="font-medium text-ink">{{ b.agent_name }}</span>
                <span class="text-ink-faint">{{ b.agent_code }}</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 授权角色清单 -->
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">
            {{ t.detail.section_grants }}
          </div>
          <div class="px-4 py-3">
            <div v-if="detail.grants.length === 0" class="py-2 text-[12px] text-ink-faint">
              {{ t.detail.grants_empty }}
            </div>
            <div v-else class="flex flex-wrap gap-1.5">
              <span
                v-for="g in detail.grants"
                :key="g.role_id"
                class="rounded-full bg-sidebar px-2.5 py-1 text-[11px] text-ink-secondary"
                :title="g.role_code"
              >
                {{ g.role_name }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </aside>
</template>

<style scoped>
/* SKILL.md 渲染样式（v-html 内容需 :deep；与 MessageBubble 同 Apple 浅色体系） */
.md-body {
  @apply break-words text-[13px] leading-relaxed;
}
.md-body :deep(p) {
  @apply my-2;
}
.md-body :deep(h1),
.md-body :deep(h2),
.md-body :deep(h3),
.md-body :deep(h4) {
  @apply mb-1.5 mt-3 font-semibold text-ink;
}
.md-body :deep(h1) {
  @apply text-[17px];
}
.md-body :deep(h2) {
  @apply text-[16px];
}
.md-body :deep(h3) {
  @apply text-[15px];
}
.md-body :deep(ul) {
  @apply my-2 list-disc pl-5;
}
.md-body :deep(ol) {
  @apply my-2 list-decimal pl-5;
}
.md-body :deep(li) {
  @apply my-0.5;
}
.md-body :deep(strong) {
  @apply font-semibold;
}
.md-body :deep(a) {
  @apply text-primary underline;
}
.md-body :deep(blockquote) {
  @apply my-2 border-l-[3px] border-line pl-3 text-ink-secondary;
}
.md-body :deep(code) {
  @apply rounded bg-primary-soft px-1 py-0.5 text-[12.5px];
}
.md-body :deep(pre) {
  @apply my-2 overflow-x-auto rounded-control bg-primary-soft p-3 text-[12px];
}
.md-body :deep(table) {
  @apply my-2 w-full border-collapse text-[13px];
}
.md-body :deep(th),
.md-body :deep(td) {
  @apply border border-line px-2.5 py-1.5 text-left;
}
.md-body :deep(th) {
  @apply bg-primary-soft font-semibold;
}
</style>
