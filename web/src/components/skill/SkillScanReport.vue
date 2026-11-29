<script setup lang="ts">
/**
 * 技能扫描报告卡（迭代 10，PRD §7.2「扫描报告卡」；契约 §7.4 scan_report 字段守卫渲染）。
 * 渲染：结论徽标（pass/reject）+ 命中明细表 + 扫描规则清单 + 文件指纹表 + 错误明细。
 * 结构随扫描器版本演进——一律经 parseScanReport 守卫，缺段不渲染对应区块。
 * 文案全部来自 ./texts.json（JSON 豁免硬编码扫描同 kb 先例）。
 */
import { computed } from 'vue'
import { parseScanReport, skillTexts } from './skillShared'

const props = defineProps<{
  /** 原始 scan_report（契约 §7.4；null=无报告） */
  report: Record<string, unknown> | null
}>()

const t = skillTexts
const view = computed(() => parseScanReport(props.report))
</script>

<template>
  <div class="rounded-card border border-line">
    <div class="flex items-center gap-2 border-b border-line bg-sidebar px-4 py-2.5">
      <span class="text-[13px] font-medium text-ink">{{ t.scan.title }}</span>
      <span
        v-if="view !== null"
        class="rounded-full px-2 py-0.5 text-[11px] font-medium"
        :class="
          view.verdict === 'pass'
            ? 'bg-[#ecfdf3] text-[#12805c]'
            : view.verdict === 'reject'
              ? 'bg-[#fef2f2] text-[#c0342b]'
              : 'bg-muted text-ink-faint'
        "
      >
        {{
          view.verdict === 'pass'
            ? t.scan.verdict_pass
            : view.verdict === 'reject'
              ? t.scan.verdict_reject
              : t.scan.verdict_unknown
        }}
      </span>
      <span
        v-if="view?.hasScripts"
        class="rounded-full bg-[#fffaeb] px-2 py-0.5 text-[11px] font-medium text-[#b25e09]"
      >
        {{ t.list.has_scripts_badge }}
      </span>
    </div>

    <div class="flex flex-col gap-4 px-4 py-3">
      <div v-if="view === null" class="py-4 text-center text-[12px] text-ink-faint">
        {{ t.scan.empty }}
      </div>

      <template v-else>
        <!-- 命中明细（零命中出绿字口径行） -->
        <div>
          <div class="mb-1.5 text-[12px] font-medium text-ink-secondary">{{ t.scan.hits_title }}</div>
          <div
            v-if="view.hits.length === 0"
            class="rounded-control bg-[#ecfdf3] px-3 py-2 text-[12px] text-[#12805c]"
          >
            {{ t.scan.hits_empty }}
          </div>
          <table v-else class="w-full border-collapse text-[12px]">
            <thead>
              <tr class="bg-sidebar text-left text-ink-secondary">
                <th class="px-3 py-1.5 font-medium">{{ t.scan.col_hit_rule }}</th>
                <th class="px-3 py-1.5 font-medium">{{ t.scan.col_hit_file }}</th>
                <th class="w-16 px-3 py-1.5 font-medium">{{ t.scan.col_hit_line }}</th>
                <th class="px-3 py-1.5 font-medium">{{ t.scan.col_hit_snippet }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(hit, i) in view.hits" :key="i" class="border-t border-line">
                <td class="px-3 py-1.5 text-[#c0342b]">{{ hit.rule }}</td>
                <td class="px-3 py-1.5 text-ink">{{ hit.file }}</td>
                <td class="px-3 py-1.5 text-ink">{{ hit.line_no }}</td>
                <td class="max-w-[260px] truncate px-3 py-1.5 text-ink-secondary">{{ hit.snippet }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 扫描规则清单 -->
        <div v-if="view.rules.length > 0">
          <div class="mb-1.5 text-[12px] font-medium text-ink-secondary">{{ t.scan.rules_title }}</div>
          <div class="flex flex-wrap gap-1.5">
            <span
              v-for="rule in view.rules"
              :key="rule.name"
              class="rounded-full bg-sidebar px-2.5 py-1 text-[11px] text-ink-secondary"
              :title="rule.desc"
            >
              {{ rule.name }}
            </span>
          </div>
        </div>

        <!-- 文件指纹 -->
        <div v-if="view.files.length > 0">
          <div class="mb-1.5 text-[12px] font-medium text-ink-secondary">{{ t.scan.files_title }}</div>
          <table class="w-full border-collapse text-[12px]">
            <thead>
              <tr class="bg-sidebar text-left text-ink-secondary">
                <th class="px-3 py-1.5 font-medium">{{ t.scan.col_file_path }}</th>
                <th class="w-20 px-3 py-1.5 font-medium">{{ t.scan.col_file_bytes }}</th>
                <th class="px-3 py-1.5 font-medium">{{ t.scan.col_file_sha }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="file in view.files" :key="file.path" class="border-t border-line">
                <td class="px-3 py-1.5 text-ink">{{ file.path }}</td>
                <td class="px-3 py-1.5 text-ink">{{ file.bytes }}</td>
                <td class="max-w-[220px] truncate px-3 py-1.5 font-mono text-[11px] text-ink-faint">
                  {{ file.sha256 }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 错误明细 -->
        <div v-if="view.errors.length > 0">
          <div class="mb-1.5 text-[12px] font-medium text-ink-secondary">{{ t.scan.errors_title }}</div>
          <div
            v-for="(err, i) in view.errors"
            :key="i"
            class="rounded-control bg-[#fef2f2] px-3 py-1.5 text-[12px] text-[#c0342b]"
          >
            {{ err }}
          </div>
        </div>
      </template>
    </div>
  </div>
</template>
