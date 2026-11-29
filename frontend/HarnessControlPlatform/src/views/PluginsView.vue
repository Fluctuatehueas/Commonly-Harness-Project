<script setup lang="ts">
// 插件市场：单页展示全部插件，卡片点开右侧可拖拽抽屉
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { UploadFile } from 'element-plus'
import { Compass, Plus, Search, Upload } from '@element-plus/icons-vue'
import TopNav from '@/components/console/TopNav.vue'
import PluginCard from '@/components/plugins/PluginCard.vue'
import PluginDetailDrawer from '@/components/plugins/PluginDetailDrawer.vue'
import PluginJobBar from '@/components/plugins/PluginJobBar.vue'
import {
  deletePlugin,
  fetchMyPublishes,
  fetchPluginCatalog,
  fetchPluginJobs,
  fetchPlugins,
  fetchPluginUpdates,
  importDshSkill,
  inspectPluginPackage,
  publishPluginPackage,
  restartPlugin,
  startPluginInstall,
  togglePlugin,
  updatePlugin,
  updatePublishedPlugin,
  yankPublishedVersion,
} from '@/api/plugins'
import type {
  PluginCardModel,
  PluginInstalledItem,
  PluginJob,
  PluginMarketItem,
  PluginPublishDraft,
  PluginPublishMetadata,
  PluginPublishRow,
  PluginUpdateItem,
} from '@/types/plugins'

const CAPABILITIES = ['tool', 'resource', 'prompt', 'hook', 'ui', 'integration']
const SOURCES = [
  { value: '', label: '全部来源' },
  { value: 'builtin', label: '系统内置' },
  { value: 'user', label: '用户安装' },
  { value: 'community', label: '社区' },
  { value: 'private', label: '私有市场' },
  { value: 'public', label: '公共市场' },
  { value: 'market', label: '本机市场' },
  { value: 'local', label: '本地目录' },
  { value: 'dsh', label: 'DSH 转译' },
  { value: 'remote', label: '远程服务' },
]

const catalog = ref<PluginMarketItem[]>([])
const installed = ref<PluginInstalledItem[]>([])
const updates = ref<PluginUpdateItem[]>([])
const loading = ref(false)
const error = ref('')
const catalogStale = ref(false)
const catalogFetchedAt = ref('')

const keyword = ref('')
const capability = ref('')
const source = ref('')
const sort = ref<'popular' | 'latest' | 'name'>('popular')

// 前端分页：目录一次拉取后在本地过滤排序，再按页渲染
const page = ref(1)
const pageSize = ref(10)

const drawerOpen = ref(false)
const active = ref<PluginCardModel | null>(null)

const activeJobs = ref<PluginJob[]>([])
const jobsClosed = ref(false)
let jobTimer: number | undefined

const busyId = ref('')
const updateMap = computed(() => {
  const map = new Map<string, PluginUpdateItem>()
  for (const item of updates.value) map.set(item.plugin_id, item)
  return map
})

const installedCount = computed(() => installed.value.length)
const updateCount = computed(() => updates.value.length)

function isUpdate(item: PluginCardModel): boolean {
  if (!item.installed) return false
  return updateMap.value.has(item.plugin_id)
}

function mergedCards(): PluginCardModel[] {
  const map = new Map<string, PluginCardModel>()
  for (const market of catalog.value) {
    map.set(market.plugin_id, { ...market })
  }
  for (const row of installed.value) {
    const patch: Partial<PluginCardModel> = {
      installed: true,
      installed_version: row.version,
      enabled: row.enabled,
      builtin: row.builtin,
      deletable: row.deletable,
      status: row.status,
      has_ui: row.has_ui,
      ui_slots: row.ui_slots,
      health: row.health,
      tool_count: row.tool_count,
      path: row.path,
      error: row.error,
      versions: row.versions,
      author: row.author || { name: 'Local' },
      tag: row.tag || [],
      license: row.license || '',
    }
    const existing = map.get(row.plugin_id)
    if (existing) {
      Object.assign(existing, patch)
      continue
    }
    map.set(row.plugin_id, {
      plugin_id: row.plugin_id,
      name: row.name,
      version: row.version,
      description: row.description,
      source: row.source,
      capabilities: row.capabilities,
      permissions: row.permissions,
      runtime: row.runtime,
      transport: row.transport,
      protocolVersion: row.protocolVersion,
      ui: { slots: row.ui_slots },
      versions: row.versions,
      installable: false,
      ...patch,
    })
  }
  return [...map.values()]
}

const cards = computed(() => {
  let list = mergedCards()
  const needle = keyword.value.trim().toLowerCase()
  if (needle) {
    list = list.filter((item) =>
      [item.plugin_id, item.name, item.description, ...(item.tag || [])]
        .join(' ')
        .toLowerCase()
        .includes(needle),
    )
  }
  if (capability.value) {
    list = list.filter((item) => (item.capabilities || []).includes(capability.value))
  }
  if (source.value) {
    list = list.filter((item) => String(item.source || '') === source.value)
  }
  if (sort.value === 'latest') {
    list.sort((a, b) => String(b.version).localeCompare(String(a.version)))
  } else if (sort.value === 'name') {
    list.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  } else {
    list.sort(
      (a, b) =>
        Number(b.downloadCount || b.like || 0) -
        Number(a.downloadCount || a.like || 0),
    )
  }
  return list
})

const totalCards = computed(() => cards.value.length)
const pagedCards = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return cards.value.slice(start, start + pageSize.value)
})

watch([keyword, capability, source, sort, pageSize], () => {
  page.value = 1
})

watch(totalCards, (value) => {
  const maxPage = Math.max(Math.ceil(value / pageSize.value), 1)
  if (page.value > maxPage) page.value = maxPage
})

function flash(message: string, type: 'ok' | 'err' = 'ok') {
  if (type === 'err') ElMessage.error(message)
  else ElMessage.success(message)
}

function notifyChanged() {
  window.dispatchEvent(new Event('harness:plugins-changed'))
}

function formatTime(iso: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString('zh-CN', { hour12: false })
}

async function loadCatalog(force = false) {
  const first = await fetchPluginCatalog({ page: 1, page_size: 100, refresh: force })
  if (first.pages <= 1) return first
  // 目录可能超过单页上限：把剩余页一并取回，再交给本地分页
  const rest = await Promise.all(
    Array.from({ length: first.pages - 1 }, (_, index) =>
      fetchPluginCatalog({ page: index + 2, page_size: 100 }),
    ),
  )
  return { ...first, items: [first, ...rest].flatMap((page) => page.items) }
}

async function loadAll(force = false) {
  loading.value = true
  error.value = ''
  const [catalogResult, installedResult, updatesResult] = await Promise.allSettled([
    loadCatalog(force),
    fetchPlugins(),
    fetchPluginUpdates(),
  ])
  if (catalogResult.status === 'fulfilled') {
    catalog.value = catalogResult.value.items
    catalogStale.value = catalogResult.value.stale
    catalogFetchedAt.value = catalogResult.value.fetched_at || ''
  } else {
    error.value = (catalogResult.reason as Error).message
  }
  installed.value =
    installedResult.status === 'fulfilled' ? installedResult.value.items : []
  updates.value =
    updatesResult.status === 'fulfilled' ? updatesResult.value.items : []
  loading.value = false
}

async function discover() {
  await loadAll(true)
  if (!error.value) flash('插件目录已刷新')
}

async function loadJobs() {
  try {
    activeJobs.value = await fetchPluginJobs()
  } catch {
    // 任务轮询失败不打断页面。
  }
}

function ensureJobPolling() {
  if (jobTimer) return
  jobTimer = window.setInterval(async () => {
    await loadJobs()
    const running = activeJobs.value.some(
      (job) => job.status === 'queued' || job.status === 'running',
    )
    if (running) return
    if (jobTimer) window.clearInterval(jobTimer)
    jobTimer = undefined
    await loadAll()
    notifyChanged()
  }, 1200)
}

function afterStartJob(job: PluginJob | null | undefined) {
  jobsClosed.value = false
  if (job) {
    activeJobs.value = [job, ...activeJobs.value.filter((item) => item.job_id !== job.job_id)]
  }
  void loadJobs()
  ensureJobPolling()
}

function openDetail(item: PluginCardModel) {
  active.value = item
  drawerOpen.value = true
}

async function installItem(item: PluginCardModel) {
  if (item.installable === false || item.unsupported) return
  try {
    const result = await startPluginInstall({
      source: 'market',
      plugin_id: item.plugin_id,
      version: item.version,
    })
    afterStartJob(result.job)
    drawerOpen.value = false
    flash(`已开始安装 ${item.name}`)
  } catch (err) {
    flash((err as Error).message, 'err')
  }
}

async function importDshItem(item: PluginCardModel) {
  try {
    const result = await importDshSkill(item.plugin_id, item.version)
    afterStartJob(result.job)
    drawerOpen.value = false
    flash(`已开始转译 ${item.name}，完成后可在技能页查看`)
  } catch (err) {
    flash((err as Error).message, 'err')
  }
}

// ---------- 发布到市场 ----------

const publishOpen = ref(false)
const publishBusy = ref(false)
const publishFile = ref<File | null>(null)
const publishDraft = ref<PluginPublishDraft | null>(null)
const publishForm = ref({
  name: '',
  description: '',
  authorName: '',
  authorHomepage: '',
  license: '',
  tags: [] as string[],
  capabilities: [] as string[],
  permissions: [] as string[],
  harnessMin: '1.1.0',
  harnessMax: '1.x',
})

const tagEditing = ref(false)
const tagDraft = ref('')
const tagInputRef = ref<{ focus: () => void } | null>(null)

const myOpen = ref(false)
const myBusy = ref(false)
const myRows = ref<PluginPublishRow[]>([])

const editOpen = ref(false)
const editBusy = ref(false)
const editRow = ref<PluginPublishRow | null>(null)
const editForm = ref({
  name: '',
  description: '',
  authorName: '',
  authorHomepage: '',
  license: '',
  tags: '',
})

function pickPublish() {
  publishOpen.value = true
}

function resetPublish() {
  publishFile.value = null
  publishDraft.value = null
  publishForm.value = {
    name: '',
    description: '',
    authorName: '',
    authorHomepage: '',
    license: '',
    tags: [],
    capabilities: [],
    permissions: [],
    harnessMin: '1.1.0',
    harnessMax: '1.x',
  }
  tagEditing.value = false
  tagDraft.value = ''
}

function startTag() {
  tagEditing.value = true
  nextTick(() => tagInputRef.value?.focus())
}

function commitTag() {
  const value = tagDraft.value.trim()
  if (value && !publishForm.value.tags.includes(value)) {
    publishForm.value.tags.push(value)
  }
  tagDraft.value = ''
  tagEditing.value = false
}

function removeTag(index: number) {
  publishForm.value.tags.splice(index, 1)
}

async function onPublishFileChange(uploadFile: UploadFile) {
  const file = uploadFile.raw
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    flash('只支持 ZIP 插件包', 'err')
    return
  }
  publishBusy.value = true
  try {
    const info = await inspectPluginPackage(file)
    publishFile.value = file
    publishDraft.value = info.draft
    publishForm.value = {
      name: info.draft.name || '',
      description: info.draft.description || '',
      authorName: info.draft.author?.name || '',
      authorHomepage: info.draft.author?.homepage || '',
      license: info.draft.license || '',
      tags: [...(info.draft.tags || [])],
      capabilities: [...(info.draft.capabilities || [])],
      permissions: [...(info.draft.permissions || [])],
      harnessMin: info.draft.harnessVersion?.min || '1.1.0',
      harnessMax: info.draft.harnessVersion?.max || '1.x',
    }
  } catch (err) {
    publishFile.value = null
    publishDraft.value = null
    flash((err as Error).message, 'err')
  } finally {
    publishBusy.value = false
  }
}

function publishMetadata(): PluginPublishMetadata {
  const form = publishForm.value
  return {
    name: form.name.trim() || undefined,
    description: form.description.trim() || undefined,
    author_name: form.authorName.trim() || undefined,
    author_homepage: form.authorHomepage.trim() || undefined,
    license: form.license.trim() || undefined,
    tags: form.tags,
    capabilities: form.capabilities,
    permissions: form.permissions,
    harness_min: form.harnessMin.trim() || undefined,
    harness_max: form.harnessMax.trim() || undefined,
  }
}

async function submitPublish(overwrite = false) {
  if (!publishFile.value || publishBusy.value) return
  publishBusy.value = true
  try {
    await publishPluginPackage(publishFile.value, publishMetadata(), overwrite)
    flash(`已发布 ${publishForm.value.name} ${publishDraft.value?.version || ''}`)
    publishOpen.value = false
    resetPublish()
    await loadAll(true)
    if (myOpen.value) await loadMyPublishes()
  } catch (err) {
    flash((err as Error).message, 'err')
  } finally {
    publishBusy.value = false
  }
}

async function loadMyPublishes() {
  myBusy.value = true
  try {
    myRows.value = await fetchMyPublishes()
  } catch (err) {
    flash((err as Error).message, 'err')
  } finally {
    myBusy.value = false
  }
}

async function openMyPublishes() {
  myOpen.value = true
  await loadMyPublishes()
}

function openEditPublish(raw: unknown) {
  const row = raw as PluginPublishRow
  editRow.value = row
  editForm.value = {
    name: row.name || '',
    description: row.description || '',
    authorName: row.author?.name || '',
    authorHomepage: row.author?.homepage || '',
    license: row.license || '',
    tags: (row.tags || []).join(', '),
  }
  editOpen.value = true
}

async function saveEditPublish() {
  if (!editRow.value || editBusy.value) return
  editBusy.value = true
  try {
    await updatePublishedPlugin(editRow.value.plugin_id, editRow.value.version, {
      name: editForm.value.name.trim() || undefined,
      description: editForm.value.description.trim() || undefined,
      author_name: editForm.value.authorName.trim() || undefined,
      author_homepage: editForm.value.authorHomepage.trim() || undefined,
      license: editForm.value.license.trim() || undefined,
      tags: editForm.value.tags
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
    })
    flash('发布信息已更新')
    editOpen.value = false
    await loadMyPublishes()
    await loadAll(true)
  } catch (err) {
    flash((err as Error).message, 'err')
  } finally {
    editBusy.value = false
  }
}

async function yankPublish(raw: unknown) {
  const row = raw as PluginPublishRow
  try {
    await ElMessageBox.confirm(
      `下架 ${row.name}@${row.version}？已安装用户不受影响。`,
      '下架插件',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await yankPublishedVersion(row.plugin_id, row.version)
    flash(`已下架 ${row.name}@${row.version}`)
    await loadMyPublishes()
    await loadAll(true)
  } catch (err) {
    flash((err as Error).message, 'err')
  }
}

function syncInstalled(row: PluginInstalledItem) {
  const index = installed.value.findIndex((item) => item.plugin_id === row.plugin_id)
  if (index >= 0) installed.value[index] = row
  else installed.value.push(row)
  if (active.value?.plugin_id === row.plugin_id) {
    Object.assign(active.value, {
      installed: true,
      installed_version: row.version,
      enabled: row.enabled,
      builtin: row.builtin,
      deletable: row.deletable,
      status: row.status,
      has_ui: row.has_ui,
      ui_slots: row.ui_slots,
      health: row.health,
      tool_count: row.tool_count,
      path: row.path,
      error: row.error,
    })
  }
}

async function onToggle(item: PluginCardModel, enabled: boolean) {
  if (busyId.value) return
  busyId.value = item.plugin_id
  try {
    const result = await togglePlugin(item.plugin_id, enabled)
    syncInstalled(result.plugin)
    flash(enabled ? '插件已启用，下一轮对话生效' : '插件已停用')
    notifyChanged()
  } catch (err) {
    flash((err as Error).message, 'err')
  } finally {
    busyId.value = ''
  }
}

async function onRestart(item: PluginCardModel) {
  if (busyId.value) return
  busyId.value = item.plugin_id
  try {
    const health = await restartPlugin(item.plugin_id)
    item.health = health
    flash(`插件已重启（${health.state}）`)
  } catch (err) {
    flash((err as Error).message, 'err')
  } finally {
    busyId.value = ''
  }
}

async function onUninstall(item: PluginCardModel) {
  try {
    await ElMessageBox.confirm(
      `确定卸载「${item.name}」吗？版本目录会被删除，data/ 与审计记录保留。`,
      '卸载插件',
      { type: 'warning', confirmButtonText: '卸载', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deletePlugin(item.plugin_id)
    drawerOpen.value = false
    flash(`已卸载 ${item.name}`)
    await loadAll()
    notifyChanged()
  } catch (err) {
    flash((err as Error).message, 'err')
  }
}

async function onUpdate(item: PluginCardModel) {
  const update = updateMap.value.get(item.plugin_id)
  const version = update?.latest_version || item.version
  try {
    const result = await updatePlugin(item.plugin_id, version)
    afterStartJob(result.job)
    flash(`已开始更新 ${item.name}`)
  } catch (err) {
    flash((err as Error).message, 'err')
  }
}

onMounted(() => {
  void loadAll()
  void loadJobs()
  ensureJobPolling()
})

onBeforeUnmount(() => {
  if (jobTimer) window.clearInterval(jobTimer)
})
</script>

<template>
  <div class="app-shell">
    <TopNav />

    <div class="page">
      <section class="runtime-strip">
        <div class="runtime-title">
          <span class="title-icon"><el-icon><Compass /></el-icon></span>
          <div>
            <strong>插件市场</strong>
            <small>外设管理 · 安装、启停、更新与权限审计</small>
            <small v-if="catalogFetchedAt" class="config-path">
              目录更新：<code>{{ formatTime(catalogFetchedAt) }}</code>
            </small>
          </div>
        </div>
        <div class="runtime-facts">
          <span><b>{{ cards.length }}</b> 个插件</span>
          <span><b>{{ installedCount }}</b> 已安装</span>
          <span><b>{{ updateCount }}</b> 可更新</span>
          <el-tag v-if="catalogStale" size="small" effect="plain" type="warning">
            缓存快照
          </el-tag>
        </div>
      </section>

      <section class="toolbar">
        <el-input
          v-model="keyword"
          class="search-input"
          placeholder="搜索插件名称、描述或标签…"
          :prefix-icon="Search"
          clearable
        />
        <el-select v-model="capability" class="toolbar-select" placeholder="能力类型">
          <el-option label="全部能力" value="" />
          <el-option v-for="cap in CAPABILITIES" :key="cap" :label="cap" :value="cap" />
        </el-select>
        <el-select v-model="source" class="toolbar-select" placeholder="来源">
          <el-option
            v-for="item in SOURCES"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
        <el-select v-model="sort" class="toolbar-select" placeholder="排序">
          <el-option label="热门" value="popular" />
          <el-option label="最新" value="latest" />
          <el-option label="名称" value="name" />
        </el-select>
        <el-button type="primary" :icon="Compass" :loading="loading" @click="discover">
          发现
        </el-button>
        <el-button type="primary" :icon="Upload" @click="pickPublish">
          发布插件
        </el-button>
        <el-button @click="openMyPublishes">我的发布</el-button>
      </section>

      <p v-if="error" class="error-note">{{ error }}</p>

      <div v-if="loading && cards.length === 0" class="loading-block">
        <el-skeleton animated :rows="6" />
      </div>

      <template v-else-if="cards.length">
        <div v-loading="loading" class="grid">
          <PluginCard
            v-for="item in pagedCards"
            :key="item.plugin_id"
            :item="item"
            :installed="Boolean(item.installed)"
            :update-available="isUpdate(item)"
            @detail="openDetail"
            @install="installItem"
            @import-skill="importDshItem"
            @toggle="onToggle"
            @restart="onRestart"
            @uninstall="onUninstall"
            @update="onUpdate"
          />
        </div>

        <div v-if="totalCards > pageSize" class="pager">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            :total="totalCards"
            layout="total, sizes, prev, pager, next, jumper"
            background
          />
        </div>
      </template>

      <el-empty v-else description="暂无可展示的插件" />
    </div>

    <PluginDetailDrawer
      v-model="drawerOpen"
      :item="active"
      :installed="Boolean(active?.installed)"
      :update-available="active ? isUpdate(active) : false"
      @install="installItem"
      @import-skill="importDshItem"
      @toggle="onToggle"
      @restart="onRestart"
      @uninstall="onUninstall"
      @update="onUpdate"
    />

    <PluginJobBar
      v-if="!jobsClosed && activeJobs.length"
      :jobs="activeJobs"
      @dismiss="jobsClosed = true"
    />

    <el-dialog
      v-model="publishOpen"
      title="发布插件"
      width="760px"
      :close-on-click-modal="false"
      @closed="resetPublish"
    >
      <el-form label-width="88px" label-position="left">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="插件 ID">
              <el-input
                :model-value="publishDraft?.plugin_id || ''"
                disabled
                placeholder="上传后自动填充"
              />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="版本">
              <el-input
                :model-value="publishDraft?.version || ''"
                disabled
                placeholder="上传后自动填充"
              />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="名称">
              <el-input v-model="publishForm.name" maxlength="120" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="作者">
              <el-input v-model="publishForm.authorName" maxlength="120" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="作者主页">
              <el-input v-model="publishForm.authorHomepage" maxlength="300" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="许可证">
              <el-input v-model="publishForm.license" maxlength="120" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="描述">
          <el-input
            v-model="publishForm.description"
            type="textarea"
            :rows="2"
            maxlength="4000"
          />
        </el-form-item>
        <el-form-item label="标签">
          <div class="tag-editor">
            <el-tag
              v-for="(tag, index) in publishForm.tags"
              :key="`${tag}-${index}`"
              closable
              size="small"
              @close="removeTag(index)"
            >
              {{ tag }}
            </el-tag>
            <el-input
              v-if="tagEditing"
              ref="tagInputRef"
              v-model="tagDraft"
              class="tag-input"
              size="small"
              placeholder="输入后回车"
              @keyup.enter="commitTag"
              @blur="commitTag"
            />
            <el-button
              v-else
              class="tag-add"
              round
              size="small"
              :icon="Plus"
              @click="startTag"
            >
              标签
            </el-button>
          </div>
        </el-form-item>
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="能力">
              <el-select
                v-model="publishForm.capabilities"
                multiple
                class="full-width"
              >
                <el-option
                  v-for="cap in CAPABILITIES"
                  :key="cap"
                  :label="cap"
                  :value="cap"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="权限">
              <el-select
                v-model="publishForm.permissions"
                multiple
                allow-create
                filterable
                class="full-width"
              >
                <el-option
                  v-for="perm in [
                    'storage',
                    'secret',
                    'net',
                    'process',
                    'fs:read',
                    'fs:write',
                    'context:read',
                    'ui',
                  ]"
                  :key="perm"
                  :label="perm"
                  :value="perm"
                />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="12">
          <el-col :span="14">
            <el-form-item label="宿主版本">
              <div class="inline-fields">
                <el-input v-model="publishForm.harnessMin" placeholder="1.1.0" />
                <span>~</span>
                <el-input v-model="publishForm.harnessMax" placeholder="1.x" />
              </div>
            </el-form-item>
          </el-col>
          <el-col :span="10">
            <el-form-item label="运行方式">
              <span class="muted">
                {{ publishDraft?.runtime?.kind || '-' }} /
                {{ publishDraft?.transport?.kind || '-' }}
              </span>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="插件包">
          <el-upload
            class="publish-upload"
            drag
            accept=".zip"
            :auto-upload="false"
            :show-file-list="false"
            :on-change="onPublishFileChange"
          >
            <el-icon class="el-icon--upload"><Upload /></el-icon>
            <div class="el-upload__text">
              拖拽 ZIP 到这里，或 <em>点击选择文件</em>
            </div>
            <template #tip>
              <div class="el-upload__tip">
                最大 32 MB · 自动解析清单并回填上方表单
              </div>
            </template>
          </el-upload>
          <div v-if="publishFile" class="publish-file">
            已选择：<code>{{ publishFile.name }}</code>
            <span>{{ Math.ceil(publishFile.size / 1024) }} KB</span>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="publishOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="publishBusy"
          :disabled="!publishFile || !publishDraft"
          @click="submitPublish()"
        >
          发布
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="myOpen" title="我的发布" width="880px">
      <div v-loading="myBusy">
        <el-table v-if="myRows.length" :data="myRows" size="small">
          <el-table-column prop="name" label="名称" min-width="140" />
          <el-table-column prop="plugin_id" label="插件 ID" min-width="150" />
          <el-table-column prop="version" label="版本" width="90" />
          <el-table-column prop="status" label="状态" width="90" />
          <el-table-column label="大小" width="100">
            <template #default="{ row }">
              {{ Math.ceil(Number(row.size_bytes || 0) / 1024) }} KB
            </template>
          </el-table-column>
          <el-table-column label="操作" width="150">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEditPublish(row)">编辑</el-button>
              <el-button link type="danger" @click="yankPublish(row)">下架</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-else description="还没有发布过插件" />
      </div>
    </el-dialog>

    <el-dialog v-model="editOpen" title="编辑发布信息" width="560px">
      <el-form label-width="96px" label-position="left">
        <el-form-item label="名称">
          <el-input v-model="editForm.name" maxlength="120" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="editForm.description" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="作者">
          <el-input v-model="editForm.authorName" maxlength="120" />
        </el-form-item>
        <el-form-item label="作者主页">
          <el-input v-model="editForm.authorHomepage" maxlength="300" />
        </el-form-item>
        <el-form-item label="许可证">
          <el-input v-model="editForm.license" maxlength="120" />
        </el-form-item>
        <el-form-item label="标签">
          <el-input v-model="editForm.tags" placeholder="用英文逗号分隔" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editOpen = false">取消</el-button>
        <el-button type="primary" :loading="editBusy" @click="saveEditPublish">
          保存
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
}
.page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: 100%;
  padding: 14px 18px 24px;
}
.runtime-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 12px 2px;
  border: 0;
  border-top: 1px solid var(--line);
  border-radius: 0;
  background: transparent;
  flex-wrap: wrap;
}
.runtime-title {
  display: flex;
  align-items: center;
  gap: 10px;
}
.title-icon {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  color: var(--accent-cyan);
}
.runtime-title strong {
  display: block;
  font-size: 15px;
}
.runtime-title small {
  display: block;
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-3);
}
.config-path code {
  font-family: var(--font-mono);
  color: var(--text-2);
}
.runtime-facts {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  color: var(--text-3);
  font-size: 11px;
}
.runtime-facts b {
  color: var(--text-1);
  font-weight: 600;
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.search-input {
  width: 320px;
}
.toolbar-select {
  width: 128px;
}
.hidden-input {
  display: none;
}
.error-note {
  margin: 0;
  padding: 8px 10px;
  font-size: 12px;
  color: var(--amber);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: rgba(242, 176, 60, 0.06);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}
.pager {
  display: flex;
  justify-content: center;
  padding: 4px 0 2px;
}
.loading-block {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--bg-panel);
}
.full-width {
  width: 100%;
}
.inline-fields {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}
.muted {
  color: var(--text-muted);
  font-size: 12px;
}
.publish-upload {
  width: 100%;
}
.publish-upload :deep(.el-upload) {
  width: 100%;
}
.publish-file {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--text-muted);
}
.tag-editor {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.tag-input {
  width: 140px;
}
.tag-add {
  border-style: dashed;
}
</style>
