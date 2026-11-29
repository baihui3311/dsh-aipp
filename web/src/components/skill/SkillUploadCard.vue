<script setup lang="ts">
/**
 * 技能上传卡（迭代 10，PRD §7.2 上传流「zip 选择→解析结果卡→扫描报告卡→[含 scripts 强制]人工确认→安装」）。
 * 契约 §7.4：POST /skills/upload 一步完成解析→扫描→落库（pending+disabled），返回 parse+scan_report；
 * 页面据此依次渲染解析结果卡（frontmatter 字段+文件清单）与扫描报告卡。
 * [含 scripts 强制]人工确认：has_scripts 包落库即「待审核+停用」，本卡出强制提示条——
 * 人工核查动作=列表行「通过」操作的二次确认条（拍板⑧），启用闸在服务端 review_status='approved'。
 * 上传失败（40001 对抗包/超限等）按 code 分支 toast 并留在选择态；成功 emits installed 由列表刷新。
 * 文案全部来自 ./texts.json（JSON 豁免硬编码扫描同 kb 先例）。
 */
import { ref } from 'vue'
import { uploadSkill } from '../../api/skill'
import { useToast } from '../../composables/useToast'
import { skillTexts, skillToastText } from './skillShared'
import SkillScanReport from './SkillScanReport.vue'
import type { SkillUploadOut } from '../../types'

const emit = defineEmits<{
  installed: []
  close: []
}>()

const toast = useToast()
const t = skillTexts

const fileInput = ref<HTMLInputElement | null>(null)
const pickedFile = ref<File | null>(null)
const uploading = ref(false)
/** 上传成功载荷（驱动解析结果卡+扫描报告卡） */
const result = ref<SkillUploadOut | null>(null)

function pickFile(): void {
  fileInput.value?.click()
}

function onFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  pickedFile.value = input.files && input.files.length > 0 ? input.files[0] : null
}

async function submit(): Promise<void> {
  if (pickedFile.value === null || uploading.value) return
  uploading.value = true
  try {
    result.value = await uploadSkill(pickedFile.value)
    // 042 追加：成功提示携带上传的技能文件名（便于多包连续上传时对账）
    toast.show(`${pickedFile.value.name} ${t.upload.install_success}`, 'success')
    emit('installed')
  } catch (e) {
    // 40001 对抗包/frontmatter 缺项/超限：服务端场景明细直显（按 code 分支）
    toast.show(skillToastText(e), 'error')
  } finally {
    uploading.value = false
  }
}

function reset(): void {
  result.value = null
  pickedFile.value = null
  if (fileInput.value) fileInput.value.value = ''
}
</script>

<template>
  <div class="rounded-card border border-line">
    <div class="flex items-center gap-2 border-b border-line bg-sidebar px-4 py-2.5">
      <span class="text-[13px] font-medium text-ink">{{ t.upload.card_title }}</span>
      <span class="flex-1"></span>
      <button
        type="button"
        class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-primary"
        @click="emit('close')"
      >
        {{ t.common.close }}
      </button>
    </div>

    <div class="flex flex-col gap-3 px-4 py-3">
      <!-- zip 选择态 -->
      <template v-if="result === null">
        <div class="flex items-center gap-3">
          <input
            ref="fileInput"
            type="file"
            accept=".zip"
            class="hidden"
            @change="onFileChange"
          />
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="pickFile"
          >
            {{ t.upload.pick_file }}
          </button>
          <span class="text-[12px] text-ink">{{ pickedFile?.name ?? t.common.none }}</span>
          <span class="flex-1"></span>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="pickedFile === null || uploading"
            @click="submit"
          >
            {{ uploading ? t.upload.uploading : t.upload.submit }}
          </button>
        </div>
        <div class="text-[12px] text-ink-faint">{{ t.upload.file_hint }}</div>
      </template>

      <!-- 解析结果卡 + 扫描报告卡（上传成功即已落库 pending+disabled） -->
      <template v-else>
        <div class="rounded-card border border-line">
          <div class="border-b border-line bg-sidebar px-4 py-2 text-[13px] font-medium text-ink">
            {{ t.upload.parse_title }}
          </div>
          <div class="flex flex-col gap-1.5 px-4 py-3 text-[12px]">
            <div class="flex gap-2">
              <span class="w-24 shrink-0 text-ink-faint">{{ t.upload.parse_field_name }}</span>
              <span class="text-ink">{{ result.parse.frontmatter.name }}</span>
            </div>
            <div class="flex gap-2">
              <span class="w-24 shrink-0 text-ink-faint">{{ t.upload.parse_field_description }}</span>
              <span class="text-ink">{{ result.parse.frontmatter.description }}</span>
            </div>
            <div class="flex gap-2">
              <span class="w-24 shrink-0 text-ink-faint">{{ t.upload.parse_field_version }}</span>
              <span class="text-ink">{{ result.parse.frontmatter.version }}</span>
            </div>
            <div class="flex gap-2">
              <span class="w-24 shrink-0 text-ink-faint">{{ t.upload.parse_field_triggers }}</span>
              <span class="text-ink">{{ result.parse.frontmatter.triggers.join('、') }}</span>
            </div>
            <div class="mt-1 text-ink-faint">{{ t.upload.parse_files_title }}</div>
            <div class="flex flex-wrap gap-1.5">
              <span
                v-for="path in result.parse.files"
                :key="path"
                class="rounded-full bg-sidebar px-2.5 py-1 text-[11px] text-ink-secondary"
              >
                {{ path }}
              </span>
            </div>
          </div>
        </div>

        <SkillScanReport :report="result.scan_report" />

        <!-- [含 scripts 强制] 人工确认提示条（拍板⑧分级口径） -->
        <div
          v-if="result.need_review && result.scan_report?.has_scripts === true"
          class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-4 py-2.5 text-[12px] text-[#b25e09]"
        >
          {{ t.upload.scripts_warn }}
        </div>

        <div class="flex justify-end">
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
            @click="reset"
          >
            {{ t.upload.done }}
          </button>
        </div>
      </template>
    </div>
  </div>
</template>
