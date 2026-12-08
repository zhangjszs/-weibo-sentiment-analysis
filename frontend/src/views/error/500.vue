<template>
  <ErrorPage
    code="500"
    title="服务器错误"
    description="抱歉，服务器出现了一些问题，请稍后再试"
    variant="purple"
    show-refresh
  />
</template>

<script setup>
  import ErrorPage from '@/components/Common/ErrorPage.vue'
</script>
