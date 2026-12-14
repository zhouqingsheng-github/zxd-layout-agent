<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message, Segmented } from 'ant-design-vue'
import { layoutApi } from '../api/layout'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open', 'saved'])
const form = reactive({
  base_url: '', api_key: '', default_mode: 'normal', timeout_seconds: 180, max_tokens: 8192,
  model: '', reasoning_effort: 'low', deep_model: '', deep_reasoning_effort: 'high',
})
const profiles = [
  { key: 'model', effort: 'reasoning_effort', label: '普通模型', placeholder: 'qwen3.8-flash' },
  { key: 'deep_model', effort: 'deep_reasoning_effort', label: '深度模型', placeholder: 'qwen4-max' },
]
const efforts = [
  { value: 'none', label: '关闭' }, { value: 'low', label: '低' }, { value: 'medium', label: '中' },
  { value: 'high', label: '高' }, { value: 'xhigh', label: '超高' },
]
const modes = computed(() => [
  { value: 'auto', label: '自动', disabled: !form.deep_model?.trim() },
  { value: 'normal', label: '普通' },
  { value: 'deep', label: '深度分析', disabled: !form.deep_model?.trim() },
])
const status = ref(null)
const loading = ref(false)
const busy = ref('')
const failure = ref('')
const testResult = ref({})
watch(form, () => { testResult.value = {}; failure.value = '' })
watch(() => props.open, async (open) => {
  form.api_key = ''
  if (!open) return
  failure.value = ''; testResult.value = {}; loading.value = true
  status.value = null
  try {
    status.value = await layoutApi.modelSettings()
    if (!status.value.default_mode) throw new Error('请先更新布局服务以配置双模型')
    for (const key of Object.keys(form)) if (key !== 'api_key') form[key] = status.value[key]
  } catch (error) { failure.value = error.message }
  finally { loading.value = false }
})
function values() {
  const value = { ...form }
  if (!value.api_key.trim()) delete value.api_key
  return value
}
async function test(profile) {
  busy.value = profile.key; failure.value = ''
  delete testResult.value[profile.key]
  try {
    const result = await layoutApi.testModel({
      ...values(), model: form[profile.key], reasoning_effort: form[profile.effort], default_mode: 'normal',
    })
    testResult.value[profile.key] = result.ok
  }
  catch (error) { failure.value = error.message }
  finally { busy.value = '' }
}
async function save() {
  busy.value = 'save'; failure.value = ''
  try {
    const result = await layoutApi.saveModel(values())
    form.api_key = ''
    emit('saved', result); emit('update:open', false)
    message.success('模型配置已保存')
  } catch (error) { failure.value = error.message }
  finally { busy.value = '' }
}
</script>

<template>
  <a-modal :open="open" title="模型配置" :width="540" :footer="null" :mask-closable="!busy" @cancel="!busy && emit('update:open', false)">
    <a-spin :spinning="loading"><div class="model-form">
      <template v-if="status?.default_mode">
      <div class="stacked-field"><span>默认模式</span><Segmented v-model:value="form.default_mode" aria-label="默认模式" :options="modes" :disabled="Boolean(busy)" block /></div>
      <div v-for="profile in profiles" :key="profile.key" class="model-profile">
        <label class="stacked-field"><span>{{ profile.label }}</span>
          <a-input v-model:value="form[profile.key]" :aria-label="profile.label" :placeholder="profile.placeholder" :disabled="Boolean(busy)" />
        </label>
        <div class="stacked-field"><span>推理强度</span>
          <a-select v-model:value="form[profile.effort]" :aria-label="profile.label + '推理强度'" :options="efforts" :disabled="Boolean(busy)" />
        </div>
        <a-button :aria-label="'测试' + profile.label" :loading="busy === profile.key"
          :disabled="!form[profile.key].trim() || !form.base_url || (!!busy && busy !== profile.key)" @click="test(profile)">
          {{ testResult[profile.key] ? '已连通' : '测试' }}
        </a-button>
      </div>
      <label class="stacked-field"><span>服务地址</span><a-input v-model:value="form.base_url" placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1" :disabled="Boolean(busy)" /></label>
      <label class="stacked-field"><span>共用 API Key <small>{{ status?.has_api_key ? '已保存，留空沿用' : '尚未配置' }}</small></span><a-input-password v-model:value="form.api_key" autocomplete="new-password" placeholder="更换服务地址时需重新填写" :disabled="Boolean(busy)" /></label>
      <div class="model-options">
        <label class="stacked-field"><span>超时（秒）</span><a-input-number v-model:value="form.timeout_seconds" :min="10" :max="180" :disabled="Boolean(busy)" /></label>
        <label class="stacked-field"><span>最大输出 Token</span><a-input-number v-model:value="form.max_tokens" :min="512" :max="32768" :step="512" :disabled="Boolean(busy)" /></label>
      </div>
      <div class="model-dialog-actions">
        <a-button :disabled="Boolean(busy)" @click="emit('update:open', false)">取消</a-button>
        <a-button type="primary" :loading="busy === 'save'" :disabled="loading || !form.model.trim() || !form.base_url || (form.default_mode !== 'normal' && !form.deep_model.trim()) || (!!busy && busy !== 'save')" @click="save">保存配置</a-button>
      </div>
      </template>
      <a-alert v-if="failure" :message="failure" type="error" show-icon />
    </div></a-spin>
  </a-modal>
</template>
