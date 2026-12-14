<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { Segmented } from 'ant-design-vue'
import { ArrowUpOutlined, CheckOutlined, CloseOutlined, LoadingOutlined, SettingOutlined, StopOutlined } from '@ant-design/icons-vue'
import { layoutApi } from '../api/layout'
import { useWorkspace } from '../stores/workspace'
import MarkdownIt from 'markdown-it'

const emit = defineEmits(['model'])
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
const items = computed(() => active.value ? [...messages.value, { ...active.value, role: 'assistant' }] : messages.value)
function render(content) { return markdown.render(content || '') }
function relatedJob(item) {
  const event = item.events?.find((event) => event.job_id)
  return event && store.jobs.find((job) => job.id === event.job_id)
}
const jobLabels = { queued: '等待中', running: '生成中', completed: '已完成', canceled: '已取消', failed: '失败', timed_out: '超时', unknown: '待核实' }

async function scrollToEnd() { await nextTick(); if (list.value) list.value.scrollTop = list.value.scrollHeight }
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
        await store.refreshFromServer()
        await scrollToEnd()
      } else schedule()
    } catch (error) { failure.value = `对话连接中断：${error.message}。刷新后可继续核实原会话。` }
  }, 700)
}

async function send(text) {
  const content = typeof text === 'string' ? text : draft.value.trim()
  if (!content || active.value || sending.value || !store.selectedId) return
  sending.value = true; failure.value = ''
  const id = store.selectedId
  try {
    const run = await layoutApi.chatSend(id, content, model.value?.default_mode ? mode.value : undefined)
    if (id !== store.selectedId) return
    messages.value.push({ id: run.id + '-user', role: 'user', content })
    active.value = run; draft.value = ''; refreshedEvents = 0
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
    <div class="chat-messages" ref="list" aria-live="polite">
      <a-spin v-if="loading" class="chat-history-loading" />
      <div v-else-if="!items.length" class="chat-welcome"><h3>一起调整这张图</h3><p>可以问当前床位和空间利用情况，也可以让我检查剩余区域、生成或继续优化布局。</p><button @click="send('先用工具检查这张图当前的床位数、净利用率和剩余面积，不要修改图纸。')" :disabled="!model?.configured">检查当前布局</button><button @click="send('请检查剩余空间，说明哪些区域值得继续优化，不要修改图纸。')" :disabled="!model?.configured">看看剩余空间</button></div>
      <article v-for="item in items" :key="item.id" class="chat-message" :class="item.role">
        <div class="chat-speaker">{{ item.role === 'user' ? '你' : '布局助手' }}
          <span v-if="item.role === 'assistant' && item.model" :title="item.model">{{ item.model }}</span>
          <small v-if="item.read_only">只读</small>
        </div>
        <div class="chat-message-content" v-if="item.content && item.role === 'user'">{{ item.content }}</div>
        <div class="chat-message-content markdown" v-else-if="item.content" v-html="render(item.content)"></div>
        <div v-if="item.events?.some((e) => e.type === 'tool')" class="chat-tool-events"><div v-for="(event, index) in item.events.filter((e) => e.type === 'tool')" :key="index" :class="event.status"><LoadingOutlined v-if="event.status === 'running'" spin /><CloseOutlined v-else-if="event.status === 'failed'" /><CheckOutlined v-else /><span>{{ toolNames[event.name] || event.name }}{{ event.status === 'failed' ? ' · 未完成' : '' }}</span></div></div>
        <div v-if="item.status === 'running'" class="chat-working"><LoadingOutlined spin />{{ item.events?.at(-1)?.name === 'measure_reference_layout' ? '正在本地试排，预算 75 秒…' : item.events?.at(-1)?.label || '正在回复…' }}</div>
        <p v-if="item.error" class="chat-message-error">{{ item.error }}</p>
        <div v-if="relatedJob(item)" class="chat-job-status"><span>排房任务 · {{ jobLabels[relatedJob(item).status] }}</span><strong v-if="relatedJob(item).metrics">{{ relatedJob(item).metrics.beds }} 床</strong><small>{{ relatedJob(item).stage }}</small><a-button v-if="relatedJob(item).id === store.activeJob?.id" size="small" @click="store.cancelJob">取消排房</a-button></div>
      </article>
      <div v-if="failure" class="chat-failure" role="alert">{{ failure }}<button @click="load">刷新会话</button></div>
    </div>
    <div class="chat-composer">
      <p v-if="!model?.configured" class="field-note">先配置模型后开始对话。<button @click="emit('model')">打开模型配置</button></p>
      <a-textarea v-model:value="draft" placeholder="说说你想怎样调整布局…" :auto-size="{ minRows: 3, maxRows: 6 }" :maxlength="12000" :disabled="!model?.configured || !store.selectedId || loading" @keydown="keyDown" />
      <div class="chat-composer-actions">
        <span>Enter 发送 · Shift+Enter 换行</span>
        <a-button v-if="active" size="small" @click="cancel"><StopOutlined />停止</a-button>
        <a-button v-else type="primary" size="small" aria-label="发送对话" :loading="sending" :disabled="!draft.trim() || !model?.configured" @click="send()"><ArrowUpOutlined /></a-button>
      </div>
    </div>
  </div>
</template>
