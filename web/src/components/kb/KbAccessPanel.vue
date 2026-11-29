<script setup lang="ts">
/**
 * 知识库权限面板（052 权限增强，设计稿 §5.1）：详情页「权限」页签。
 * - 库级默认可见性：全员 / 指定角色（roles 多选；visibility_json 与应用分发同口径，
 *   NULL=all 存量零漂移）；保存走 PUT /kb/bases/{id}/access 全量替换（审计落账）
 * - 点状授权清单（kb_grant scope=base）：user/role × read/write/manage，只放不收；
 *   新增 POST /kb/grants（UQ 幂等）、撤销 DELETE /kb/grants/{id}
 * - 拥有者只读展示（转移拥有者 P2）
 * 文案全部来自 texts.json access 段（JSON 豁免硬编码扫描同既有口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { getKbAccess, addKbGrant, deleteKbGrant, putKbAccess } from '../../api/kb'
import { listRoles, listUsers } from '../../api/user'
import { useToast } from '../../composables/useToast'
import { kbToastText, kbTexts } from './kbShared'
import type { KbAccess, KbGrantItem } from '../../types'
import { fmtDateTime } from '../../utils/format'

const props = defineProps<{ baseId: number }>()
const toast = useToast()
const t = kbTexts

const access = ref<KbAccess | null>(null)
const loaded = ref(false)
const loading = ref(false)

/** 可见性编辑态：mode=all | roles；roles 选中集合（role id） */
const visMode = ref<'all' | 'roles'>('all')
const visRoleIds = ref<number[]>([])
const savingVis = ref(false)

/** 角色与用户候选（授权添加表单） */
const roles = ref<Array<{ id: number; code: string; name: string }>>([])
const users = ref<Array<{ id: number; username: string; name: string }>>([])

/** 新增授权表单态 */
const addOpen = ref(false)
const addSubjectType = ref<'role' | 'user'>('role')
const addSubjectId = ref<number | null>(null)
const addPerm = ref<'read' | 'write' | 'manage'>('read')
const adding = ref(false)

/** 撤销进行中的授权 id */
const revokingId = ref<number | null>(null)

const isRolesMode = computed(() => visMode.value === 'roles')

function parseVisibility(): void {
  const raw = access.value?.visibility_json
  visMode.value = 'all'
  visRoleIds.value = []
  if (!raw) return
  try {
    const rule = JSON.parse(raw) as { mode?: string; role_codes?: string[] }
    if (rule && rule.mode === 'roles') {
      visMode.value = 'roles'
      const codes = new Set(rule.role_codes ?? [])
      visRoleIds.value = roles.value.filter((r) => codes.has(r.code)).map((r) => r.id)
    }
  } catch {
    /* 坏 JSON 按全员展示（服务端 fail-safe 判不可见，保存覆盖即修复） */
  }
}

async function fetchAll(): Promise<void> {
  loading.value = true
  try {
    access.value = await getKbAccess(props.baseId)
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

async function saveVisibility(): Promise<void> {
  if (savingVis.value) return
  if (isRolesMode.value && visRoleIds.value.length === 0) {
    toast.show(t.access.v_roles_required, 'error')
    return
  }
  savingVis.value = true
  try {
    const payload =
      visMode.value === 'all'
        ? { visibility: null }
        : {
            visibility: {
              mode: 'roles' as const,
              role_ids: [...visRoleIds.value],
            },
          }
    access.value = await putKbAccess(props.baseId, payload)
    parseVisibility()
    toast.show(t.access.save_success, 'success')
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    savingVis.value = false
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

async function submitGrant(): Promise<void> {
  if (adding.value) return
  if (addSubjectId.value === null) {
    toast.show(t.access.v_subject_required, 'error')
    return
  }
  adding.value = true
  try {
    const res = await addKbGrant({
      base_id: props.baseId,
      subject_type: addSubjectType.value,
      subject_id: addSubjectId.value,
      perm: addPerm.value,
    })
    toast.show(res.added ? t.access.grant_added : t.access.grant_dup, 'success')
    addOpen.value = false
    addSubjectId.value = null
    access.value = await getKbAccess(props.baseId)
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
    access.value = await getKbAccess(props.baseId)
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    revokingId.value = null
  }
}

function permLabel(perm: string): string {
  const map: Record<string, string> = {
    read: t.access.perm_read,
    write: t.access.perm_write,
    manage: t.access.perm_manage,
  }
  return map[perm] ?? perm
}

onMounted(() => {
  void fetchAll()
})
</script>

<template>
  <div class="flex flex-col gap-4">
    <div v-if="loading && !loaded" class="py-12 text-center text-body text-ink-faint">
      {{ t.common.loading }}
    </div>

    <template v-else-if="access">
      <!-- 库级默认可见范围 -->
      <div class="rounded-card border border-line">
        <div class="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <span class="text-[13px] font-medium text-ink">{{ t.access.vis_title }}</span>
          <span class="text-[11px] text-ink-faint">{{ t.access.vis_hint }}</span>
        </div>
        <div class="flex flex-col gap-3 px-4 py-3">
          <label class="flex cursor-pointer items-center gap-2 text-[13px] text-ink">
            <input v-model="visMode" type="radio" value="all" class="accent-primary" />
            {{ t.access.vis_all }}
          </label>
          <label class="flex cursor-pointer items-center gap-2 text-[13px] text-ink">
            <input v-model="visMode" type="radio" value="roles" class="accent-primary" />
            {{ t.access.vis_roles }}
          </label>
          <div v-if="isRolesMode" class="flex flex-wrap gap-1.5 pl-6">
            <label
              v-for="r in roles"
              :key="r.id"
              class="flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] transition-colors"
              :class="
                visRoleIds.includes(r.id)
                  ? 'border-primary bg-primary-light text-ink'
                  : 'border-line text-ink-secondary hover:bg-sidebar'
              "
            >
              <input v-model="visRoleIds" type="checkbox" :value="r.id" class="hidden" />
              {{ r.name }}
            </label>
            <span v-if="roles.length === 0" class="text-[12px] text-ink-faint">
              {{ t.access.roles_load_failed }}
            </span>
          </div>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
              :disabled="savingVis"
              @click="saveVisibility"
            >
              {{ savingVis ? t.access.saving : t.access.vis_save }}
            </button>
            <span class="text-[11px] text-ink-faint">{{ t.access.vis_note }}</span>
          </div>
        </div>
      </div>

      <!-- 拥有者（只读展示；转移 P2） -->
      <div class="flex items-center gap-3 rounded-card border border-line px-4 py-2.5 text-[13px]">
        <span class="text-ink-secondary">{{ t.access.owner_label }}</span>
        <span class="font-medium text-ink">{{ userNameById(access.owner_user_id) }}</span>
        <span class="text-[11px] text-ink-faint">{{ t.access.owner_hint }}</span>
      </div>

      <!-- 点状授权清单 -->
      <div class="rounded-card border border-line">
        <div class="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <span class="text-[13px] font-medium text-ink">{{ t.access.grants_title }}</span>
          <span class="text-[11px] text-ink-faint">{{ t.access.grants_hint }}</span>
          <button
            type="button"
            class="ml-auto rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="addOpen = !addOpen"
          >
            {{ t.access.grant_add }}
          </button>
        </div>

        <!-- 新增授权表单 -->
        <div v-if="addOpen" class="flex flex-wrap items-center gap-2 border-b border-line bg-sidebar px-4 py-3">
          <select
            v-model="addSubjectType"
            class="rounded-control border border-line bg-white px-2 py-1.5 text-[12.5px] text-ink outline-none focus:border-primary"
          >
            <option value="role">{{ t.access.subject_role }}</option>
            <option value="user">{{ t.access.subject_user }}</option>
          </select>
          <select
            v-model="addSubjectId"
            class="min-w-[180px] rounded-control border border-line bg-white px-2 py-1.5 text-[12.5px] text-ink outline-none focus:border-primary"
          >
            <option :value="null" disabled>{{ t.access.subject_placeholder }}</option>
            <option v-for="c in subjectCandidates()" :key="c.id" :value="c.id">{{ c.label }}</option>
          </select>
          <select
            v-model="addPerm"
            class="rounded-control border border-line bg-white px-2 py-1.5 text-[12.5px] text-ink outline-none focus:border-primary"
          >
            <option value="read">{{ t.access.perm_read }}</option>
            <option value="write">{{ t.access.perm_write }}</option>
            <option value="manage">{{ t.access.perm_manage }}</option>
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
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="px-4 py-2.5 font-medium">{{ t.access.col_subject }}</th>
              <th class="w-28 px-4 py-2.5 font-medium">{{ t.access.col_type }}</th>
              <th class="w-24 px-4 py-2.5 font-medium">{{ t.access.col_perm }}</th>
              <th class="w-44 px-4 py-2.5 font-medium">{{ t.access.col_granted }}</th>
              <th class="w-20 px-4 py-2.5 font-medium">{{ t.access.col_expire }}</th>
              <th class="w-20 px-4 py-2.5 font-medium">{{ t.access.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="access.grants.length === 0">
              <td colspan="6" class="px-4 py-10 text-center text-body text-ink-faint">
                {{ t.access.grants_empty }}
              </td>
            </tr>
            <tr v-for="g in access.grants" :key="g.id" class="border-t border-line">
              <td class="px-4 py-2.5 font-medium text-ink">{{ g.subject_label }}</td>
              <td class="px-4 py-2.5 text-ink-secondary">
                {{ g.subject_type === 'role' ? t.access.subject_role : t.access.subject_user }}
              </td>
              <td class="px-4 py-2.5">
                <span class="rounded-full bg-primary-light px-2 py-0.5 text-[11px] font-medium text-ink">
                  {{ permLabel(g.perm) }}
                </span>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(g.granted_at) }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                {{ g.expire_at ? fmtDateTime(g.expire_at) : '—' }}
              </td>
              <td class="px-4 py-2.5">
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

      <div class="note rounded-control bg-sidebar px-4 py-2.5 text-[12px] text-ink-secondary">
        {{ t.access.rule_note }}
      </div>
    </template>
  </div>
</template>
