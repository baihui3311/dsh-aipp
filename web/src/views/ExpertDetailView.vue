<script setup lang="ts">
/**
 * 专家整页详情（2026-10-16 能力目录改版，设计稿 §9-2 `/dev/experts/:id`）。
 * 核心诉求「人设卡要能读」：改版前 persona 三段/系统提示词/模型参数只有进编辑抽屉才看得到，
 * 而契约 §7.10 列表行不下发这三段、也无 GET /experts/{id}——本视图读前端 detail 缓存
 * （POST/PUT 出参按 id 落 localStorage，与 ExpertCenterView 同一份；键名两边各自内联，避免为两个视图新增共享文件）。
 * 只读：「编辑」按钮只唤起现有 ExpertFormDrawer，写操作仍在抽屉里完成。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { listModelChannels } from '../api/channel'
import { listExperts } from '../api/expert'
import { listKbBases } from '../api/kb'
import { listSkills } from '../api/skill'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import ExpertFormDrawer, {
  type ExpertDetailCache,
  type ExpertRowView,
} from '../components/expert/ExpertFormDrawer.vue'
import { expertErrorText, expertTexts } from '../components/expert/expertShared'
import { fmtDateTime } from '../utils/format'
import type { KbBase, SkillItem } from '../types'

const route = useRoute()
const router = useRouter()
const t = expertTexts
const d = t.detail

const expert = ref<ExpertRowView | null>(null)
const skillOptions = ref<SkillItem[]>([])
const kbOptions = ref<KbBase[]>([])
const modelOptions = ref<string[]>([])
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')
const formOpen = ref(false)

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'persona', label: d.tab_persona },
  { key: 'prompt', label: d.tab_prompt },
  { key: 'skills', label: d.tab_skills },
  { key: 'usage', label: d.tab_usage },
]

/** 人设/提示词/模型参数直接取 GET /experts 行字段（2026-10-16 起列表即出全量只读字段） */
const detail = ref<ExpertRowView | null>(null)

const persona = computed(() => detail.value?.persona ?? null)

/** 模型参数只展示配置项：键名疑似密钥/凭证的一律不回显（同通道页零回显口径） */
const SECRET_KEY_RE = /(key|token|secret|password|passwd|credential|authorization|cookie)/i
const modelParamsJson = computed(() => {
  const raw = detail.value?.model_params
  if (!raw) return ''
  const safe: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(raw)) safe[k] = SECRET_KEY_RE.test(k) ? d.secret_redacted : v
  return JSON.stringify(safe)
})

const promptText = computed(() => detail.value?.system_prompt ?? '')

const skillRows = computed(() => {
  const e = expert.value
  if (!e) return []
  return e.skills.map((s) => ({
    code: s.code,
    name: s.name,
    triggers: skillOptions.value.find((x) => x.code === s.code)?.triggers ?? [],
  }))
})
const triggerTotal = computed(() => skillRows.value.reduce((n, s) => n + s.triggers.length, 0))

function kbLabel(id: number | null): string {
  if (id === null) return d.kb_none
  return kbOptions.value.find((k) => k.id === id)?.name ?? String(id)
}

const statusTags = computed<CatalogTag[]>(() => {
  const e = expert.value
  if (!e) return []
  return [
    {
      text: e.status === 'active' ? t.list.status_active : t.list.status_disabled,
      tone: e.status === 'active' ? 'ok' : 'muted',
    },
  ]
})

const heroSub = computed(() => {
  const e = expert.value
  if (!e) return ''
  return d.hero_sub
    .replace('{code}', e.code)
    .replace('{skills}', String(e.skills.length))
    .replace('{kb}', e.kb_base_id === null ? d.kb_none : '1')
    .replace('{model}', e.model_name ?? t.common.platform_default)
})

async function fetchAll(): Promise<void> {
  loading.value = true
  errorText.value = ''
  const id = Number(route.params.id)
  try {
    const rows = (await listExperts()) as unknown as ExpertRowView[]
    const hit = rows.find((r) => r.id === id) ?? null
    if (!hit) {
      errorText.value = d.not_found
      return
    }
    expert.value = hit
    detail.value = hit
  } catch (e) {
    errorText.value = e instanceof ApiError ? expertErrorText(e.code) : d.not_found
    return
  } finally {
    loading.value = false
  }
  // 技能触发词/知识库名/模型候选只服务展示与抽屉回填，失败不阻塞详情主体
  try {
    skillOptions.value = (await listSkills({ page: 1, size: 100 })).items
  } catch {
    skillOptions.value = []
  }
  try {
    kbOptions.value = (await listKbBases('', 1, 100)).items
  } catch {
    kbOptions.value = []
  }
  try {
    modelOptions.value = [...new Set((await listModelChannels()).map((x) => x.model_name))]
  } catch {
    modelOptions.value = []
  }
}

function back(): void {
  void router.push('/dev/experts')
}

function drawerDetail(): ExpertDetailCache | null {
  const e = detail.value
  if (!e || !e.persona) return null
  return { persona: e.persona, system_prompt: e.system_prompt ?? '', model_params: e.model_params ?? null }
}

/** 保存后重拉列表即可拿到新 persona 与时间戳（列表已含全量只读字段，无需前端暂存） */
function onSaved(): void {
  void fetchAll()
}

onMounted(() => {
  void fetchAll()
})
</script>

<template>
  <CatalogDetail
    :title="expert?.name ?? '—'"
    :subtitle="heroSub"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.expert"
    :icon-class="CAT_ICON_CLASS.expert"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchAll"
  >
    <template #actions>
      <button v-if="expert" type="button" class="cat-btn cat-btn--dark" @click="formOpen = true">
        {{ d.op_edit }}
      </button>
    </template>

    <template #content>
      <template v-if="expert">
        <div v-if="tab === 'overview'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_persona }}<span>3</span></div>
            <div class="cat-sec__b">
              <template v-if="persona">
                <p><b>{{ d.sec_role }}</b>：{{ persona.role }}</p>
                <p class="mt-1"><b>{{ d.sec_tone }}</b>：{{ persona.tone }}</p>
                <p class="mt-1"><b>{{ d.sec_boundary }}</b>：{{ persona.boundary }}</p>
              </template>
              <p v-else class="text-ink-faint">{{ d.sec_persona_missing }}</p>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_skills }}<span>{{ expert.skills.length }}</span>
            </div>
            <div class="cat-sec__b" :class="{ 'text-ink-faint': expert.skills.length === 0 }">
              <template v-if="expert.skills.length > 0">
                <div class="flex flex-wrap gap-1">
                  <span v-for="s in skillRows" :key="s.code" class="cat-tag bg-[#f7f0fd] text-[#6b3fd4] font-mono">@{{ s.code }}</span>
                </div>
                <p class="mt-2 text-[11.5px] text-ink-faint">{{ d.sec_triggers }}：{{ triggerTotal }}</p>
              </template>
              <span v-else>{{ d.sec_skills_empty }}</span>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.tab_usage }}</div>
            <div class="cat-sec__b text-[12.5px] leading-relaxed">{{ d.usage_bind }}</div>
          </div>
        </div>

        <div v-if="tab === 'persona'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_role }}</div>
            <div class="cat-sec__b whitespace-pre-wrap" :class="{ 'text-ink-faint': !persona }">
              {{ persona?.role ?? d.sec_persona_missing }}
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_tone }}</div>
            <div class="cat-sec__b whitespace-pre-wrap" :class="{ 'text-ink-faint': !persona }">
              {{ persona?.tone ?? d.sec_persona_missing }}
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_boundary }}</div>
            <div class="cat-sec__b whitespace-pre-wrap" :class="{ 'text-ink-faint': !persona }">
              {{ persona?.boundary ?? d.sec_persona_missing }}
            </div>
          </div>
        </div>

        <div v-if="tab === 'prompt'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_prompt }}<span>{{ promptText.length }}</span>
            </div>
            <div class="cat-sec__b whitespace-pre-wrap font-mono text-[12px] leading-relaxed" :class="{ 'text-ink-faint': !promptText }">
              {{ promptText || d.sec_prompt_missing }}
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_model_params }}</div>
            <div class="cat-sec__b font-mono text-[12px]" :class="{ 'text-ink-faint': !modelParamsJson }">
              {{ modelParamsJson || d.sec_model_params_empty }}
            </div>
          </div>
        </div>

        <div v-if="tab === 'skills'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_skills }}<span>{{ expert.skills.length }}</span>
          </div>
          <div class="cat-sec__b">
            <p class="text-[11.5px] text-ink-faint">{{ d.sec_skills_hint }}</p>
            <div v-if="skillRows.length === 0" class="mt-2 text-[12px] text-ink-faint">{{ d.sec_skills_empty }}</div>
            <ul v-else class="mt-2 flex flex-col gap-2">
              <li v-for="s in skillRows" :key="s.code" class="flex flex-col gap-1">
                <div class="flex items-center gap-2">
                  <span class="cat-tag bg-[#f7f0fd] text-[#6b3fd4] font-mono">@{{ s.code }}</span>
                  <span class="flex-1 truncate text-[12.5px]">{{ s.name }}</span>
                  <button type="button" class="cat-btn" @click="router.push(`/dev/skills/${s.code}`)">{{ d.skill_view }}</button>
                </div>
                <div class="flex flex-wrap gap-1 pl-0.5">
                  <span v-if="s.triggers.length === 0" class="text-[11.5px] text-ink-faint">{{ d.sec_triggers_empty }}</span>
                  <span v-for="tr in s.triggers" :key="tr" class="cat-tag">{{ tr }}</span>
                </div>
              </li>
            </ul>
          </div>
        </div>

        <div v-if="tab === 'usage'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_usage_bind }}</div>
            <div class="cat-sec__b text-[12.5px] leading-relaxed">{{ d.usage_bind }}</div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_usage_suite }}</div>
            <div class="cat-sec__b text-[12.5px] leading-relaxed">{{ d.usage_suite }}</div>
            <div class="cat-sec__b mt-1 text-[11.5px] leading-relaxed text-ink-faint">{{ t.list.install_hint }}</div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_usage_perm }}</div>
            <div class="cat-sec__b text-[12.5px] leading-relaxed">{{ d.usage_perm_detail }}</div>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="expert" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ expert.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ statusTags[0]?.text }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_kb }}</div>
          <div class="cat-kv__v">{{ kbLabel(expert.kb_base_id) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_model }}</div>
          <div class="cat-kv__v">{{ expert.model_name ?? d.model_default }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_skill_count }}</div>
          <div class="cat-kv__v">{{ expert.skills.length }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v">{{ detail?.created_at ? fmtDateTime(detail.created_at) : t.common.none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ detail?.updated_at ? fmtDateTime(detail.updated_at) : t.common.none }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>

  <!-- 编辑仍走现有抽屉：候选数据本页自给（与列表页同一批只读接口） -->
  <ExpertFormDrawer
    v-if="formOpen && expert"
    :expert="expert"
    :detail="drawerDetail()"
    :skill-options="skillOptions"
    :kb-options="kbOptions"
    :model-options="modelOptions"
    @close="formOpen = false"
    @saved="onSaved"
  />
</template>
