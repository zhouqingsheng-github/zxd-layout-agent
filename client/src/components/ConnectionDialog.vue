<script setup>
import { ref, watch } from 'vue'
import { layoutApi } from '../api/layout'
import { useWorkspace } from '../stores/workspace'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open'])
const store = useWorkspace()
const url = ref('')
const token = ref('')
const saving = ref(false)
const failure = ref('')
watch(() => props.open, async (open) => {
  if (!open) return
  failure.value = ''; token.value = ''
  try { const value = await layoutApi.connection(); url.value = value.url }
  catch (error) { failure.value = error.message }
})
async function save() {
  saving.value = true; failure.value = ''
  try {
    await layoutApi.configure({ url: url.value, token: token.value })
    emit('update:open', false)
    await store.initialize()
  } catch (error) { failure.value = error.message }
  finally { saving.value = false }
}
</script>

<template>
  <a-modal :open="open" title="服务连接" :width="480" :footer="null" @cancel="emit('update:open', false)">
    <div class="connection-form">
      <p class="muted-copy">桌面客户端通过 HTTP 接口连接独立排房服务。图纸、求解任务与结果由该服务管理。</p>
      <template v-if="layoutApi.isDesktop">
        <label class="stacked-field"><span>服务地址</span><a-input v-model:value="url" placeholder="http://127.0.0.1:8765" /></label>
        <label class="stacked-field"><span>访问令牌</span><a-input-password v-model:value="token" autocomplete="off" placeholder="地址不变时留空可保留已存令牌" /></label>
        <p class="field-note">令牌只保存于桌面主进程配置，不回传给画布页面。</p>
        <a-alert v-if="failure" type="error" :message="failure" />
        <a-button type="primary" block :loading="saving" @click="save">验证并连接</a-button>
      </template>
      <template v-else><p class="connection-address">当前通过开发代理连接本机服务。</p><a-button type="primary" block @click="store.initialize(); emit('update:open', false)">刷新连接</a-button></template>
    </div>
  </a-modal>
</template>
