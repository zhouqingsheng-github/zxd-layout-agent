<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Segmented } from 'ant-design-vue'
import { ArrowUpOutlined, CheckOutlined, CloseOutlined, LoadingOutlined, SettingOutlined, StopOutlined } from '@ant-design/icons-vue'
import { layoutApi } from '../api/layout'
import { useWorkspace } from '../stores/workspace'
import MarkdownIt from 'markdown-it'
import CanvasAction from './CanvasAction.vue'

const emit = defineEmits(['model', 'view'])
const store = useWorkspace()
const markdown = new MarkdownIt({ html: false, breaks: true, linkify: false }).disable('image')
const messages = ref([])
const active = ref(null)
const draft = ref('')
const model = ref(null)
const mode = ref('normal')
const modes = computed(() => [
  { value: 'auto', label: '自动', title: '按问题选择模型', disabled: !model.value?.deep_model },
  { value: 'normal', label: '普通', title: model.value?.model },
  { value: 'deep', label: '深度分析', title: model.value?.deep_model || '请先配置深度模型', disabled: !model.value?.deep_model },
])
const loading = ref(false)
const sending = ref(false)
const failure = ref('')
const list = ref(null)
let timer
let sequence = 0
let refreshedEvents = 0
const toolNames = { get_project: '读取图纸与布局', inspect_unused_regions: '检查剩余空间', inspect_rooms: '读取房间', inspect_layout_strategy: '分析重排区域与相邻房间', measure_reference_layout: '按样例试排并校验', verify_layout: '独立几何核验', start_layout: '提交排房任务', get_layout_job: '读取任务进度', cancel_layout: '取消排房任务', draw_public_area: '绘制公区', erase_object: '抹除对象', undo_edit: '撤销编辑' }
const writes = new Set(['start_layout', 'cancel_layout', 'draw_public_area', 'erase_object', 'undo_edit'])
Object.assign(toolNames, { inspect_canvas: '检查底图对象', inspect_room_merge: '试算房间合并', prepare_canvas: '生成画布预览' })
const pendingCanvas = computed(() => {
  const last = messages.value.at(-1)
  return !active.value && last?.role === 'assistant' && last.status === 'completed' &&
    last.events?.find(event => event.type === 'canvas' && event.status === 'pending')
})
const mergeOptions = computed(() => {
  if (active.value || !store.layout) return null
  return messages.value.at(-1)?.events?.find(event =>
    event.type === 'merge_choices' && event.result_id === store.layout.result_id)?.options
})

async function decideCanvas(decision) {
  if (!pendingCanvas.value || sending.value) return
  const id = store.selectedId, run = messages.value.at(-1).id
  sending.value = true
  failure.value = ''
  try {
    const result = await layoutApi.decideCanvas(id, run, decision)
    if (id !== store.selectedId) return
    const item = messages.value.find(m => m.id === run)
    if (item) Object.assign(item, { content: result.content, events: result.events })
    if (decision.decision === 'apply') {
      await store.refreshFromServer()
      if (id === store.selectedId && !store.selectedMark) store.markId = ''
    }
    await scrollToEnd()
  } catch (error) { failure.value = error.message }
  finally { sending.value = false }
}
const items = computed(() => active.value ? [...messages.value, { ...active.value, role: 'assistant' }] : messages.value)
function render(content) { return markdown.render(content || '') }
function relatedJob(item) {
  const event = item.events?.find((event) => event.job_id)
  return event && store.jobs.find((job) => job.id === event.job_id)
}
const jobLabels = { queued: '等待中', running: '生成中', completed: '已完成', canceled: '已取消', failed: '失败', timed_out: '超时', unknown: '待核实' }

// 调宽后每条消息的行数会变，按正在阅读的消息恢复位置。没有锚点时跟随最新回复。
let reading = null
let listWidth, listHeight
function trackScroll({ target }) {
  // 浏览器重新排版触发的滚动可能早于 ResizeObserver。
  if (!target.clientHeight || target.clientWidth !== listWidth || target.clientHeight !== listHeight) return
  const top = target.scrollTop
  reading = null
  if (target.scrollHeight - target.clientHeight - top < 2) return
  const item = Array.from(target.children).find(child => child.offsetTop + child.offsetHeight > top)
  if (item) reading = { item, fraction: (top - item.offsetTop) / item.offsetHeight }
}
watch(list, (element, _, onCleanup) => {
  if (!element) return
  const observer = new ResizeObserver(() => {
    listWidth = element.clientWidth
    listHeight = element.clientHeight
    if (!listHeight) return
    element.scrollTop = reading && element.contains(reading.item)
      ? reading.item.offsetTop + reading.item.offsetHeight * reading.fraction
      : element.scrollHeight
  })
  observer.observe(element)
  onCleanup(() => observer.disconnect())
})
async function scrollToEnd() {
  await nextTick()
  reading = null
  if (list.value) list.value.scrollTop = list.value.scrollHeight
}
async function load() {
  const current = ++sequence
  const id = store.selectedId
  clearTimeout(timer); active.value = null; messages.value = []; failure.value = ''; loading.value = true; refreshedEvents = 0
  if (!id) { loading.value = false; return }
  try {
    const [history, settings] = await Promise.all([layoutApi.chatHistory(id), layoutApi.modelSettings()])
    if (current !== sequence) return
    messages.value = history.messages; model.value = settings
    mode.value = settings.default_mode || 'normal'
    if (history.active_run_id) { active.value = await layoutApi.chatRun(id, history.active_run_id); schedule() }
    await scrollToEnd()
  } catch (error) { if (current === sequence) failure.value = error.message }
  finally { if (current === sequence) loading.value = false }
}

function schedule() {
  clearTimeout(timer)
  if (!active.value || active.value.status !== 'running') return
  const current = sequence
  const id = store.selectedId
  const runId = active.value.id
  timer = setTimeout(async () => {
    try {
      const run = await layoutApi.chatRun(id, runId)
      if (current !== sequence) return
      active.value = run
      const changed = run.events.filter((e) => e.type === 'tool' && e.status === 'completed' && writes.has(e.name)).length
      if (changed > refreshedEvents) { refreshedEvents = changed; await store.refreshFromServer() }
      await scrollToEnd()
      if (run.status !== 'running') {
        const history = await layoutApi.chatHistory(id)
        if (current !== sequence) return
        messages.value = history.messages; active.value = null
        const view = run.events.find(event => event.type === 'canvas' && event.status === 'view')
        if (view) emit('view', view)
        else await store.refreshFromServer()
        await scrollToEnd()
      } else schedule()
    } catch (error) { failure.value = `对话连接中断：${error.message}。刷新后可继续核实原会话。` }
  }, 700)
}

const canOptimize = computed(() => store.canGenerate && !active.value && !sending.value && !loading.value)
const canAnalyze = computed(() => canOptimize.value && model.value?.configured)
const markJob = computed(() => store.jobs.find(job => job.mark_numbers?.length && (
  job.result_id === store.layout?.result_id || (job.baseline_result_id === store.layout?.result_id &&
  (job.retained_previous || !job.result_id)))))
const appliedMarkJob = computed(() => Boolean(store.layout && markJob.value?.result_id === store.layout.result_id))
const markSummary = computed(() => {
  const activeNumbers = new Set(store.marks.map(mark => mark.number))
  return (markJob.value?.marked_changes || []).map(change => {
    const canceled = appliedMarkJob.value && !activeNumbers.has(change.number)
    return `标记 ${change.number} +${change.gain}${canceled ? '（已取消）' : ''}`
  }).join(' · ')
})
const allMarksDraft = computed(() => store.marks.length && /^(?:请|帮我|请帮我)?(?:整体分析|分析全部标记|综合分析|分析所有标记)/.test(draft.value.trim()))

async function send(text, attachMark = typeof text !== 'string', retry = null) {
  const content = typeof text === 'string' ? text : draft.value.trim()
  if (!content || active.value || sending.value || !store.selectedId) return
  sending.value = true; failure.value = ''
  const id = store.selectedId
  const mark = retry ? { ...retry.waste_mark } : (attachMark === 'all'
    ? { scope: 'all', result_id: store.layout.result_id }
    : attachMark && store.selectedMark ? { mark_id: store.selectedMark.id, result_id: store.layout.result_id } : undefined)
  try {
    const run = await layoutApi.chatSend(id, content, retry?.mode || (model.value?.default_mode ? mode.value : undefined), mark)
    if (id !== store.selectedId) return
    messages.value.push({ id: run.id + '-user', role: 'user', content: run.message || content })
    active.value = run; refreshedEvents = 0
    if (typeof text !== 'string') draft.value = ''
    schedule(); await scrollToEnd()
  } catch (error) { failure.value = error.message }
  finally { sending.value = false }
}

async function cancel() {
  if (!active.value) return
  try { await layoutApi.chatCancel(store.selectedId, active.value.id); schedule() }
  catch (error) { failure.value = error.message }
}

async function refreshModel() {
  try {
    model.value = await layoutApi.modelSettings()
    mode.value = model.value.default_mode || 'normal'
  } catch (error) { failure.value = error.message }
}
function keyDown(event) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send() }
}
defineExpose({ refreshModel })
watch(() => store.selectedId, load, { immediate: true })
onBeforeUnmount(() => { clearTimeout(timer); sequence++ })
</script>

<template>
  <div class="chat-panel">
    <div class="chat-model-row">
      <Segmented v-if="model?.configured && model.default_mode" v-model:value="mode" aria-label="助手模式"
        :options="modes" :disabled="Boolean(active || sending || loading)" block />
      <span v-else>{{ model?.model || '模型待配置' }}</span>
      <a-button type="text" size="small" aria-label="模型配置" @click="emit('model')"><SettingOutlined /></a-button>
    </div>
    <div class="chat-messages" ref="list" aria-live="polite" @scroll="trackScroll">
      <a-spin v-if="loading" class="chat-history-loading" />
      <div v-else-if="!items.length" class="chat-welcome"><h3>一起调整这张图</h3><p>可以问当前床位和空间利用情况，也可以让我检查剩余区域、生成或继续优化布局。</p><button @click="send('先用工具检查这张图当前的床位数、净利用率和剩余面积，不要修改图纸。')" :disabled="!model?.configured">检查当前布局</button><button @click="send('请检查剩余空间，说明哪些区域值得继续优化，不要修改图纸。')" :disabled="!model?.configured">看看剩余空间</button></div>
      <article v-for="item in items" :key="item.id" class="chat-message" :class="item.role">
        <div class="chat-speaker">{{ item.role === 'user' ? '你' : '布局助手' }}
          <span v-if="item.role === 'assistant' && item.model" :title="item.model">{{ item.model }}</span>
          <small v-if="item.read_only">只读</small>
        </div>
        <div class="chat-message-content" v-if="item.content && item.role === 'user'">{{ item.content }}</div>
        <div class="chat-message-content markdown" v-else-if="item.content" v-html="render(item.content)"></div>
        <CanvasAction v-if="pendingCanvas && item.id === messages.at(-1)?.id" :key="item.id" :plan="pendingCanvas" :sending="sending" @decide="decideCanvas" />
        <div v-if="mergeOptions && item.id === messages.at(-1)?.id" class="merge-options">
          <a-button v-for="(option, letter) in mergeOptions" :key="letter" size="small"
            :disabled="!canOptimize" @click="send('预览方案 ' + letter, false)">
            预览 {{ letter }} · {{ option.room_ids.join(' + ') }}
          </a-button>
        </div>
        <a-button v-if="!active && item.id === messages.at(-1)?.id && item.events?.some(e => e.type === 'canvas' && e.can_expand)"
          type="link" size="small" :disabled="sending" @click="send('预览整张底图清理', false)">预览整图清理</a-button>
        <div v-if="item.events?.some((e) => e.type === 'tool')" class="chat-tool-events"><div v-for="(event, index) in item.events.filter((e) => e.type === 'tool')" :key="index" :class="event.status"><LoadingOutlined v-if="event.status === 'running'" spin /><CloseOutlined v-else-if="event.status === 'failed'" /><CheckOutlined v-else /><span>{{ toolNames[event.name] || event.name }}{{ event.status === 'failed' ? ' · 未完成' : '' }}</span></div></div>
        <div v-if="item.status === 'running'" class="chat-working"><LoadingOutlined spin />{{ item.events?.at(-1)?.name === 'measure_reference_layout' ? '正在本地试排，预算 75 秒…' : item.events?.at(-1)?.label || '正在回复…' }}</div>
        <p v-if="item.error" class="chat-message-error">{{ item.error }}
          <a-button v-if="item.retry && item.retry.waste_mark.result_id === store.layout?.result_id && store.marks.some(m => item.retry.waste_mark.scope === 'all' || m.id === item.retry.waste_mark.mark_id)"
            size="small" type="link" :disabled="!canAnalyze" @click="send(item.retry.text, false, item.retry)">重试分析</a-button>
        </p>
        <div v-if="relatedJob(item)" class="chat-job-status"><span>排房任务 · {{ jobLabels[relatedJob(item).status] }}</span><strong v-if="relatedJob(item).metrics">{{ relatedJob(item).metrics.beds }} 床</strong><small>{{ relatedJob(item).stage }}</small><a-button v-if="relatedJob(item).id === store.activeJob?.id" size="small" @click="store.cancelJob">取消排房</a-button></div>
      </article>
      <div v-if="failure" class="chat-failure" role="alert">{{ failure }}<button @click="load">刷新会话</button></div>
    </div>
    <div class="chat-composer">
      <section v-if="store.marks.length || appliedMarkJob" class="waste-picker attached" aria-label="当前方案的浪费标记">
        <div v-if="store.marks.length" class="waste-row">
          <select v-model="store.markId" aria-label="选择浪费标记">
            <option value="">已标记 {{ store.marks.length }} 处 · 不附带标记</option>
            <option v-for="m in store.marks" :key="m.id" :value="m.id">标记 {{ m.number }} · {{ m.location }}</option>
          </select>
          <button v-if="store.selectedMark" type="button" class="waste-remove" :disabled="!canOptimize" @click="store.editMark({ action: 'remove', mark_id: store.markId })">移除标记</button>
        </div>
        <div v-if="store.selectedMark" class="waste-row">
          <div aria-live="polite">
            <strong>空余 {{ store.selectedMark.unused_m2.toFixed(2) }} ㎡</strong>
            <span v-if="store.selectedMark.unused_m2 > 0">最大连片 {{ store.selectedMark.largest_m2.toFixed(2) }} ㎡</span>
            <span v-else>框内已占用，可分析布局</span>
          </div>
          <span>共 {{ store.marks.length }} 处</span>
        </div>
        <div v-if="store.selectedMark" class="waste-row">
          <a-button size="small" :disabled="!canAnalyze" @click="send('这里感觉有些浪费，请结合框内空余、相邻房间和走廊分析如何优化，只给建议。', true)">分析此处</a-button>
          <a-button size="small" type="primary" :disabled="!canOptimize" @click="store.generate('refine', null, 'single')">优化此处</a-button>
        </div>
        <div v-if="store.marks.length" class="waste-row waste-all">
          <a-button size="small" :disabled="!canAnalyze" @click="send('整体分析全部浪费标记，逐处说明空间利用建议、可联动的房间和优化优先级，只给建议。', 'all')">分析全部标记</a-button>
          <a-button size="small" type="primary" :disabled="!canOptimize" @click="store.generate('refine', null, 'all')">优化全部标记</a-button>
        </div>
        <div v-if="markJob" class="mark-outcome" role="status">
          <strong>{{ markJob.stage }}</strong>
          <span v-if="markSummary">{{ markSummary }}</span>
          <button v-if="appliedMarkJob && store.selected?.can_undo" class="waste-remove" :disabled="!canOptimize" @click="store.editDrawing({action: 'undo'})">恢复至 {{ markJob.baseline_beds }} 床</button>
        </div>
      </section>
      <p v-if="!model?.configured" class="field-note">可直接使用画布指令。<button @click="emit('model')">配置模型进行分析</button></p>
      <a-textarea v-model:value="draft" :placeholder="store.selectedMark ? '清理此处、画禁区或分析空间…' : '清理底图、调整布局或提问…'" :auto-size="{ minRows: 3, maxRows: 6 }" :maxlength="12000" :disabled="!store.selectedId || loading" @keydown="keyDown" />
      <div class="chat-composer-actions">
        <span v-if="allMarksDraft">全部 {{ store.marks.length }} 处标记 · 仅分析</span>
        <span v-else-if="store.selectedMark">标记 {{ store.selectedMark.number }} · 说“帮我加床”执行重排</span>
        <span v-else>Enter 发送 · Shift+Enter 换行</span>
        <a-button v-if="active" size="small" @click="cancel"><StopOutlined />停止</a-button>
        <a-button v-else type="primary" size="small" aria-label="发送对话" :loading="sending" :disabled="!draft.trim() || !store.selectedId" @click="send()"><ArrowUpOutlined /></a-button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.merge-options { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.merge-options .ant-btn { color: var(--accent); font-size: 12px; }
</style>
