<script setup lang="ts">
/**
 * 用户-数据源授权面板（迭代 13 / 021 DDL）：DS 卡片内展开的第三个 Tab。
 * - 授权清单：用户 / 姓名 / 授权时间 / 移除（二次确认同视图注销口径）
 * - 添加行：候选用户下拉（启用状态）+「添加授权」；重复绑定 40901 走 dsErrorText
 * - 第二道闸说明：持 datasource:read 的用户仅可使用被授权数据源，datasource:manage 豁免
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import * as dsApi from '../../api/datasources'
import texts from './texts.json'
import type { DatasourceGrantItem, GrantUserItem } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

const loading = ref(false)
const grants = ref<DatasourceGrantItem[]>([])
const users = ref<GrantUserItem[]>([])
const pickedUserId = ref<number>(0)
const submitting = ref(false)
/** 移除二次确认进行中的授权行 id */
const confirmingRemoveId = ref<number | null>(null)
const removing = ref(false)

/** 已授权用户 id 集合（下拉中过滤已授权候选，避免 40901 无效提交） */
const grantedUserIds = computed(() => new Set(grants.value.map((g) => g.user_id)))
const availableUsers = computed(() => users.value.filter((u) => !grantedUserIds.value.has(u.id)))

function formatTime(iso: string): string {
  const ts = new Date(iso).getTime()
  return Number.isNaN(ts) ? '' : new Date(ts).toLocaleString()
}

async function load(): Promise<void> {
  if (store.viewsForId === null) return
  const dsId = store.viewsForId
  loading.value = true
  try {
    const [grantRows, userRows] = await Promise.all([
      dsApi.listGrants(dsId),
      users.value.length > 0 ? Promise.resolve(users.value) : dsApi.listGrantUsers(),
    ])
    grants.value = grantRows
    users.value = userRows
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    loading.value = false
  }
}

async function addGrant(): Promise<void> {
  if (pickedUserId.value <= 0 || store.viewsForId === null || submitting.value) return
  submitting.value = true
  try {
    await dsApi.bindGrant(store.viewsForId, pickedUserId.value)
    toast.show(t.grants.add_success, 'success')
    pickedUserId.value = 0
    await load()
    void store.refreshGrantCount(store.viewsForId)
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    submitting.value = false
  }
}

async function confirmRemove(g: DatasourceGrantItem): Promise<void> {
  if (removing.value || store.viewsForId === null) return
  removing.value = true
  try {
    await dsApi.unbindGrant(store.viewsForId, g.id)
    confirmingRemoveId.value = null
    toast.show(t.grants.remove_success, 'success')
    await load()
    void store.refreshGrantCount(store.viewsForId)
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    removing.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="rounded-card border border-line bg-sidebar/60 p-3">
    <!-- 面板头：标题 + 添加授权行 -->
    <div class="flex flex-wrap items-end gap-3">
      <span class="text-[13px] font-medium text-ink">{{ t.grants.title }}</span>
      <label class="flex flex-col gap-1">
        <select
          v-model="pickedUserId"
          class="rounded-control border border-line bg-white px-2.5 py-1.5 text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
        >
          <option :value="0" disabled>{{ t.grants.pick_user }}</option>
          <option v-for="u in availableUsers" :key="u.id" :value="u.id">
            {{ u.username }}<template v-if="u.display_name">（{{ u.display_name }}）</template>
          </option>
        </select>
      </label>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="pickedUserId <= 0 || submitting"
        @click="addGrant"
      >
        {{ t.grants.btn_add }}
      </button>
    </div>

    <!-- 加载态 -->
    <div v-if="loading" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.grants.loading }}
    </div>

    <!-- 空态 -->
    <div v-else-if="grants.length === 0" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.grants.empty }}
    </div>

    <!-- 授权表格 -->
    <div v-else class="mt-2 overflow-x-auto">
      <table class="w-full border-collapse text-[12px]">
        <thead>
          <tr class="text-left text-ink-faint">
            <th class="px-2 py-1.5 font-medium">{{ t.grants.col_user }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.grants.col_display_name }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.grants.col_granted_at }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.grants.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="g in grants" :key="g.id">
            <tr class="border-t border-line text-ink">
              <td class="px-2 py-2">{{ g.username }}</td>
              <td class="px-2 py-2 text-ink-secondary">{{ users.find((u) => u.id === g.user_id)?.display_name ?? '-' }}</td>
              <td class="whitespace-nowrap px-2 py-2 text-ink-faint">{{ formatTime(g.created_at) }}</td>
              <td class="whitespace-nowrap px-2 py-2">
                <template v-if="confirmingRemoveId === g.id">
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-2 py-1 text-[11px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                    :disabled="removing"
                    @click="confirmRemove(g)"
                  >
                    {{ t.card.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="ml-1 rounded-control border border-line bg-white px-2 py-1 text-[11px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingRemoveId = null"
                  >
                    {{ t.card.delete_confirm_no }}
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-[#c0342b]"
                  @click="confirmingRemoveId = g.id"
                >
                  {{ t.grants.btn_remove }}
                </button>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>
