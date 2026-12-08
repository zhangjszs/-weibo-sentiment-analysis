<template>
  <ErrorPage
    code="404"
    title="页面不存在"
    description="抱歉，您访问的页面不存在或已被删除"
    home-path="/"
  />
</template>

<script setup>
  import ErrorPage from '@/components/Common/ErrorPage.vue'
</script>
