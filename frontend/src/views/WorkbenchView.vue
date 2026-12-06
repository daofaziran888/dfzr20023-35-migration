<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="!meta.readonly"
          class="btn primary"
          data-testid="open-create"
          type="button"
          @click="openCreate"
        >
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <!-- 旧班表：原文只读，旁边给出迁移交接结论与逐行对照 -->
    <div v-if="meta.key === 'schedule_legacy'" class="handover-panel" data-testid="legacy-panel">
      <p v-for="row in rows" :key="String(row.id)" class="legacy-block">
        <strong>{{ row['班表'] }}</strong>
        <span class="legacy-meta">
          终端 {{ row['终端'] }} · 迁移状态 {{ row['迁移状态'] }} · 原文 {{ row['原始行数'] }} 行
        </span>
      </p>
      <div class="page-actions">
        <button
          class="btn primary"
          data-testid="migrate-legacy"
          type="button"
          :disabled="migrating"
          @click="migrateLegacyRow"
        >
          {{ migrating ? '迁移回填中…' : '迁移回填交接号' }}
        </button>
        <button class="btn" data-testid="compare-legacy" type="button" @click="openComparison">
          原文逐行对照
        </button>
      </div>
      <p v-if="comparisonNote" class="status-legend" data-testid="comparison-note">{{ comparisonNote }}</p>
      <div v-if="briefing" class="handover-briefing" data-testid="handover-briefing">
        <strong>接班结论</strong>
        <p>{{ briefing.结论 }}</p>
        <p class="legacy-meta">
          原班 {{ briefing.原班值班人员 || '—' }} ·
          原文未改写：{{ briefing.原文未改写 ? '是' : '否' }}
        </p>
      </div>
    </div>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in availableActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <span v-if="!availableActions(row).length" class="legacy-meta">
              {{ meta.readonly ? '只读原文' : '—' }}
            </span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="actionPrompt" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ actionPrompt.action }} · {{ actionPrompt.row['交接号'] || actionPrompt.row.id }}</h3>
        <p class="legacy-meta">{{ actionPrompt.row['接班指引'] || actionPrompt.row['交接事项'] }}</p>
        <label class="create-field">
          <span>经办人</span>
          <input v-model="actionOperator" data-testid="action-operator" required />
        </label>
        <label class="create-field">
          <span>{{ meta.remarkPlaceholder || '说明' }}</span>
          <input v-model="actionRemark" data-testid="action-remark" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionPrompt = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '处理中…' : '确认' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="comparison" class="modal-backdrop" data-testid="compare-modal">
      <div class="modal compare-modal">
        <h3>{{ comparison.班表 }} · 原文逐行对照</h3>
        <p class="legacy-meta">
          原文摘要 {{ comparison.原文摘要 }} ·
          原文未改写：{{ comparison.原文未改写 ? '是' : '否' }}
        </p>
        <div class="table-scroll"><table class="data-table">
          <thead>
            <tr><th>行号</th><th>原始行（逐字）</th><th>交接号</th><th>移交状态</th></tr>
          </thead>
          <tbody>
            <tr v-for="line in comparison.逐行对照" :key="line.序号">
              <td>{{ line.行号 ?? '—' }}</td>
              <td class="raw-line">{{ line.原始行 }}</td>
              <td>{{ line.交接号 || '—' }}</td>
              <td>{{ line.移交状态 }}</td>
            </tr>
          </tbody>
        </table></div>
        <div class="page-actions">
          <button class="btn" type="button" @click="comparison = null">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadBriefing,
  loadComparison,
  migrateLegacy,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow, HandoverBriefing, LegacyComparison } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const briefing = ref<HandoverBriefing | null>(null)
const comparison = ref<LegacyComparison | null>(null)
const comparisonNote = ref('')
const migrating = ref(false)
const actionPrompt = ref<{ action: string; row: EntryRow } | null>(null)
const actionOperator = ref('')
const actionRemark = ref('')
const acting = ref(false)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

/** 交接动作按当前状态过滤：已签领才能办结，待核验才能核验，待原班核查才能核查。 */
function availableActions(row: EntryRow): string[] {
  if (meta.readonly) return []
  const status = String(row.status)
  return meta.actions.filter((action) => {
    if (action === '签领交接') return status === '待签领'
    if (action === '办结交接') return status === '已签领'
    if (action === '核验已完处置') return status === '待核验'
    if (action === '原班核查') return status === '待原班核查'
    return true
  })
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  if (meta.operatorActions?.includes(action)) {
    actionPrompt.value = { action, row }
    actionOperator.value = ''
    actionRemark.value = ''
    return
  }
  await performAction(action, row)
}

async function performAction(action: string, row: EntryRow) {
  acting.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, {
      operator: actionOperator.value.trim() || undefined,
      remark: actionRemark.value.trim() || undefined,
    })
    if (!result.ok) throw new Error(result.message)
    actionPrompt.value = null
    await reload()
    await refreshLegacyPanels()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

async function submitAction() {
  if (!actionPrompt.value) return
  await performAction(actionPrompt.value.action, actionPrompt.value.row)
}

async function migrateLegacyRow() {
  migrating.value = true
  errorMessage.value = ''
  try {
    for (const row of rows.value) {
      if (row['迁移状态'] !== '已迁移') await migrateLegacy(Number(row.id))
    }
    await reload()
    await refreshLegacyPanels()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移失败'
  } finally {
    migrating.value = false
  }
}

async function openComparison() {
  const legacy = rows.value[0]
  if (!legacy) return
  errorMessage.value = ''
  try {
    comparison.value = await loadComparison(Number(legacy.id))
    comparisonNote.value = comparison.value.原文未改写
      ? '原文逐字未改写，迁移结果只写在结构化交接号上'
      : '注意：原文摘要与登记时不一致，请先停止迁移并核对旧终端原文'
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '原文对照读取失败'
  }
}

async function refreshLegacyPanels() {
  if (meta.key !== 'schedule_legacy' || !rows.value.length) return
  try {
    briefing.value = await loadBriefing(Number(rows.value[0].id))
  } catch {
    briefing.value = null
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
    await refreshLegacyPanels()
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
