import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { Alert, Button, Checkbox, ConfigProvider, Input, InputNumber, Modal, Select, Spin } from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import App from './App.vue'
import './styles.css'

const app = createApp(App)
app.use(createPinia())
for (const component of [Alert, Button, Checkbox, ConfigProvider, Input, InputNumber, Modal, Select, Spin]) app.use(component)
app.mount('#app')
