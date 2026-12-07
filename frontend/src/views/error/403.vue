<template>
  <ErrorPage
    code="403"
    title="访问被拒绝"
    description="抱歉，您没有权限访问此页面"
    variant="warm"
  />
</template>

<script setup>
  import ErrorPage from '@/components/Common/ErrorPage.vue'
</script>
