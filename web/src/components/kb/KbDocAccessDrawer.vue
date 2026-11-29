<script setup lang="ts">
/**
 * 文档权限抽屉（054，设计稿 §5.2）：单篇文档的可见范围收紧。
 * - 模式：继承库级（visibility_json=NULL）/ 全员 / 指定角色（可空=仅拥有者+授权）
 * - scope=doc 点状授权清单（添加/撤销）
 * - 收紧后检索/下载/分块预览/对话 RAG 注入四处一致生效（候选阶段过滤）
 * 文案来自 texts.json docAccess 段。
 */
import { computed, onMounted, ref } from 'vue'
import {
  addKbDocGrant,
  deleteKbGrant,
  getKbDocAccess,
  putKbDocAccess,
} from '../../api/kb'
import { listRoles, listUsers } from '../../api/user'
import { useToast } from '../../composables/useToast'
import { kbTexts, kbToastText } from './kbShared'
import type { KbAccess, KbGrantItem } from '../../types'
import { fmtDateTime } from '../../utils/format'

const props = defineProps<{ doc: { id: number; file_name: string; base_id?: number } }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const toast = useToast()
const t = kbTexts

const access = ref<KbAccess | null>(null)
const loaded = ref(false)
const loading = ref(false)
const saving = ref(false)

/** 编辑态：inherit（继承库级）/ all / roles（可空=仅拥有者+授权） */
const mode = ref<'inherit' | 'all' | 'roles'>('inherit')
const roleIds = ref<number[]>([])

const roles = ref<Array<{ id: number; code: string; name: string }>>([])
const users = ref<Array<{ id: number; username: string; name: string }>>([])

const addOpen = ref(false)
const addSubjectType = ref<'role' | 'user'>('user')
const addSubjectId = ref<number | null>(null)
const adding = ref(false)
const revokingId = ref<number | null>(null)

function parseVisibility(): void {
  const raw = access.value?.visibility_json
  mode.value = 'inherit'
  roleIds.value = []
  if (!raw) return
  try {
    const rule = JSON.parse(raw) as { mode?: string; role_codes?: string[] }
    if (rule && rule.mode === 'roles') {
      mode.value = 'roles'
      const codes = new Set(rule.role_codes ?? [])
      roleIds.value = roles.value.filter((r) => codes.has(r.code)).map((r) => r.id)
    } else if (rule && rule.mode === 'all') {
      mode.value = 'all'
    }
  } catch {
    /* 坏 JSON 按继承展示（服务端 fail-safe 判不可见，保存覆盖即修复） */
  }
}

async function fetchAll(): Promise<void> {
  loading.value = true
  try {
    access.value = await getKbDocAccess(props.doc.id)
    try {
      roles.value = (await listRoles()).items
    } catch {
      roles.value = []
    }
    try {
      users.value = (await listUsers({ size: 200 })).items
    } catch {
      users.value = []
    }
    parseVisibility()
    loaded.value = true
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    loading.value = false
  }
}

function userNameById(id: number): string {
  return users.value.find((u) => u.id === id)?.name ?? `#${id}`
}

function subjectCandidates(): Array<{ id: number; label: string }> {
  if (addSubjectType.value === 'role') {
    return roles.value.map((r) => ({ id: r.id, label: `${r.name}（${r.code}）` }))
  }
  return users.value.map((u) => ({ id: u.id, label: `${u.name}（${u.username}）` }))
}

const isRolesMode = computed(() => mode.value === 'roles')

async function save(): Promise<void> {
  if (saving.value) return
  saving.value = true
  try {
    const visibility =
      mode.value === 'inherit'
        ? null
        : mode.value === 'all'
          ? { mode: 'all' as const, role_ids: [] }
          : { mode: 'roles' as const, role_ids: [...roleIds.value] } // 空数组=仅拥有者+授权
    access.value = await putKbDocAccess(props.doc.id, { visibility })
    parseVisibility()
    toast.show(t.docAccess.save_success, 'success')
    emit('saved')
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    saving.value = false
  }
}

async function submitGrant(): Promise<void> {
  if (adding.value) return
  if (addSubjectId.value === null) {
    toast.show(t.access.v_subject_required, 'error')
    return
  }
  adding.value = true
  try {
    const res = await addKbDocGrant({
      base_id: props.doc.base_id ?? 0,
      doc_id: props.doc.id,
      subject_type: addSubjectType.value,
      subject_id: addSubjectId.value,
      perm: 'read',
    })
    toast.show(res.added ? t.access.grant_added : t.access.grant_dup, 'success')
    addOpen.value = false
    addSubjectId.value = null
    access.value = await getKbDocAccess(props.doc.id)
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    adding.value = false
  }
}

async function revokeGrant(grant: KbGrantItem): Promise<void> {
  if (revokingId.value !== null) return
  revokingId.value = grant.id
  try {
    await deleteKbGrant(grant.id)
    toast.show(t.access.grant_revoked, 'success')
    access.value = await getKbDocAccess(props.doc.id)
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    revokingId.value = null
  }
}

onMounted(() => {
  void fetchAll()
})
</script>

<template>
  <div class="fixed inset-0 z-40 bg-black/30" @click="emit('close')"></div>
  <aside class="drawer drawer--wide" style="width: 560px">
    <div class="flex items-center gap-3 border-b border-line px-6 py-4">
      <div class="min-w-0 flex-1">
        <div class="text-title text-ink">{{ t.docAccess.title }}</div>
        <div class="mt-0.5 truncate text-[12px] text-ink-faint">{{ doc.file_name }}</div>
      </div>
      <button
        type="button"
        class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div v-if="loading && !loaded" class="py-12 text-center text-body text-ink-faint">
        {{ t.common.loading }}
      </div>

      <template v-else-if="access">
        <!-- 可见范围 -->
        <div class="flex flex-col gap-2.5">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.docAccess.vis_label }}</span>
          <label class="flex cursor-pointer items-center gap-2 text-[13px] text-ink">
            <input v-model="mode" type="radio" value="inherit" class="accent-primary" />
            {{ t.docAccess.mode_inherit }}
          </label>
          <label class="flex cursor-pointer items-center gap-2 text-[13px] text-ink">
            <input v-model="mode" type="radio" value="all" class="accent-primary" />
            {{ t.docAccess.mode_all }}
          </label>
          <label class="flex cursor-pointer items-center gap-2 text-[13px] text-ink">
            <input v-model="mode" type="radio" value="roles" class="accent-primary" />
            {{ t.docAccess.mode_roles }}
          </label>
          <div v-if="isRolesMode" class="flex flex-wrap gap-1.5 pl-6">
            <label
              v-for="r in roles"
              :key="r.id"
              class="flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] transition-colors"
              :class="
                roleIds.includes(r.id)
                  ? 'border-primary bg-primary-light text-ink'
                  : 'border-line text-ink-secondary hover:bg-sidebar'
              "
            >
              <input v-model="roleIds" type="checkbox" :value="r.id" class="hidden" />
              {{ r.name }}
            </label>
            <div v-if="roleIds.length === 0" class="text-[11px] text-ink-faint">
              {{ t.docAccess.roles_empty_hint }}
            </div>
          </div>
          <div class="note rounded-control bg-sidebar px-3 py-2 text-[11.5px] text-ink-secondary">
            {{ t.docAccess.scope_note }}
          </div>
        </div>

        <!-- 拥有者 -->
        <div class="mt-4 flex items-center gap-3 rounded-control border border-line px-3 py-2 text-[13px]">
          <span class="text-ink-secondary">{{ t.access.owner_label }}</span>
          <span class="font-medium text-ink">{{ userNameById(access.owner_user_id) }}</span>
        </div>

        <!-- scope=doc 点状授权 -->
        <div class="mt-4 rounded-card border border-line">
          <div class="flex items-center gap-2 border-b border-line px-4 py-2.5">
            <span class="text-[13px] font-medium text-ink">{{ t.docAccess.grants_title }}</span>
            <button
              type="button"
              class="ml-auto rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="addOpen = !addOpen"
            >
              {{ t.access.grant_add }}
            </button>
          </div>
          <div v-if="addOpen" class="flex flex-wrap items-center gap-2 border-b border-line bg-sidebar px-4 py-3">
            <select
              v-model="addSubjectType"
              class="rounded-control border border-line bg-white px-2 py-1.5 text-[12.5px] text-ink outline-none focus:border-primary"
            >
              <option value="user">{{ t.access.subject_user }}</option>
              <option value="role">{{ t.access.subject_role }}</option>
            </select>
            <select
              v-model="addSubjectId"
              class="min-w-[170px] rounded-control border border-line bg-white px-2 py-1.5 text-[12.5px] text-ink outline-none focus:border-primary"
            >
              <option :value="null" disabled>{{ t.access.subject_placeholder }}</option>
              <option v-for="c in subjectCandidates()" :key="c.id" :value="c.id">{{ c.label }}</option>
            </select>
            <button
              type="button"
              class="rounded-control bg-primary px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
              :disabled="adding"
              @click="submitGrant"
            >
              {{ adding ? t.access.saving : t.access.grant_confirm_add }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary hover:bg-sidebar"
              @click="addOpen = false"
            >
              {{ t.common.cancel }}
            </button>
          </div>
          <table class="tbl w-full border-collapse text-[13px]">
            <tbody>
              <tr v-if="access.grants.length === 0">
                <td class="px-4 py-8 text-center text-body text-ink-faint">{{ t.access.grants_empty }}</td>
              </tr>
              <tr v-for="g in access.grants" :key="g.id" class="border-t border-line">
                <td class="px-4 py-2.5 font-medium text-ink">{{ g.subject_label }}</td>
                <td class="w-24 px-4 py-2.5 text-ink-secondary">
                  {{ g.subject_type === 'role' ? t.access.subject_role : t.access.subject_user }}
                </td>
                <td class="w-44 px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(g.granted_at) }}</td>
                <td class="w-20 px-4 py-2.5">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="revokingId === g.id"
                    @click="revokeGrant(g)"
                  >
                    {{ t.access.grant_revoke }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>

    <div class="flex shrink-0 items-center gap-2 border-t border-line px-6 py-3">
      <span class="mr-auto text-[11px] text-ink-faint">{{ t.docAccess.foot_note }}</span>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="emit('close')"
      >
        {{ t.common.cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="save"
      >
        {{ saving ? t.access.saving : t.common.save }}
      </button>
    </div>
  </aside>
</template>
