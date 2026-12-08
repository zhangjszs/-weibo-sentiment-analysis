<template>
  <div class="error-page" :class="`error-page--${variant}`">
    <div class="error-content">
      <div class="error-code">{{ code }}</div>
      <div class="error-title">{{ title }}</div>
      <p class="error-desc">{{ description }}</p>
      <div class="error-actions">
        <el-button v-if="showRefresh" type="primary" @click="refresh"> 刷新页面 </el-button>
        <el-button :type="showRefresh ? 'default' : 'primary'" @click="goHome">
          返回首页
        </el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
  import { useRouter } from 'vue-router'

  const props = defineProps({
    code: { type: String, required: true },
    title: { type: String, required: true },
    description: { type: String, required: true },
    variant: { type: String, default: 'light' },
    homePath: { type: String, default: '/home' },
    showRefresh: { type: Boolean, default: false },
  })

  const router = useRouter()

  const goHome = () => {
    router.push(props.homePath)
  }

  const refresh = () => {
    window.location.reload()
  }
</script>

<style lang="scss" scoped>
  .error-page {
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    background: #f5f7fa;

    &--warm {
      background: linear-gradient(135deg, #ff9a56 0%, #ff6b6b 100%);
      color: #fff;
    }

    &--purple {
      background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
      color: #fff;
    }
  }

  .error-content {
    text-align: center;
  }

  .error-code {
    font-size: 120px;
    font-weight: bold;
    line-height: 1;
    color: #667eea;
    margin-bottom: 16px;

    .error-page--warm &,
    .error-page--purple & {
      color: #fff;
      text-shadow: 4px 4px 0 rgba(0, 0, 0, 0.1);
    }
  }

  .error-title {
    font-size: 28px;
    font-weight: 500;
    margin: 16px 0 10px;
  }

  .error-desc {
    font-size: 16px;
    color: #999;
    margin-bottom: 30px;

    .error-page--warm &,
    .error-page--purple & {
      color: inherit;
      opacity: 0.9;
    }
  }

  .error-actions {
    display: flex;
    gap: 16px;
    justify-content: center;
  }
</style>
