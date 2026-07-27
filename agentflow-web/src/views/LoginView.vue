<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { FormInstance, FormRules } from 'element-plus'
import { ApiError } from '../api/client'
import { useAuthSession } from '../auth/session'

const route = useRoute()
const router = useRouter()
const auth = useAuthSession()
const formRef = ref<FormInstance>()
const submitting = ref(false)
const errorMessage = ref('')
const form = reactive({
  username: '',
  password: '',
})
const rules: FormRules<typeof form> = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

/** 完成客户端必填校验后登录；页面只显示按错误码映射的受控消息。 */
async function submit(): Promise<void> {
  if (!formRef.value || !(await formRef.value.validate().catch(() => false))) {
    return
  }
  submitting.value = true
  errorMessage.value = ''
  try {
    await auth.login(form.username.trim(), form.password)
    form.password = ''
    await router.replace(safeRedirect(route.query.redirect))
  } catch (error) {
    form.password = ''
    errorMessage.value = loginErrorMessage(error)
  } finally {
    submitting.value = false
  }
}

/** 只接受单斜杠开头的站内路径，拒绝协议相对地址和外部 URL。 */
function safeRedirect(value: unknown): string {
  return typeof value === 'string' && value.startsWith('/') && !value.startsWith('//')
    ? value
    : '/runs'
}

/** 未知服务端异常不直接展示，避免内部错误正文进入登录界面。 */
function loginErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === 'UNAUTHORIZED') {
    return '用户名或密码错误'
  }
  if (error instanceof ApiError && error.code === 'VALIDATION_ERROR') {
    return '请检查用户名和密码'
  }
  if (error instanceof ApiError && error.code === 'NETWORK_ERROR') {
    return '暂时无法连接服务'
  }
  return '登录失败，请稍后重试'
}
</script>

<template>
  <main class="login-page">
    <section class="login-panel" aria-labelledby="login-title">
      <div class="login-brand">
        <span class="brand-mark">AF</span>
        <div>
          <strong>AgentFlow</strong>
          <span>管理控制台</span>
        </div>
      </div>

      <div class="login-heading">
        <h1 id="login-title">登录</h1>
        <p>使用企业账户进入当前租户工作区</p>
      </div>

      <el-alert
        v-if="errorMessage"
        class="login-alert"
        :title="errorMessage"
        type="error"
        :closable="false"
        show-icon
      />

      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @submit.prevent="submit">
        <el-form-item label="用户名" prop="username">
          <el-input
            v-model="form.username"
            autocomplete="username"
            maxlength="128"
            size="large"
          />
        </el-form-item>
        <el-form-item label="密码" prop="password">
          <el-input
            v-model="form.password"
            type="password"
            autocomplete="current-password"
            show-password
            size="large"
            @keyup.enter="submit"
          />
        </el-form-item>
        <el-button
          class="login-submit"
          type="primary"
          size="large"
          native-type="submit"
          :loading="submitting"
        >
          登录
        </el-button>
      </el-form>
    </section>
  </main>
</template>
