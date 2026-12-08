import { InfoFilled, Warning, CircleCloseFilled } from '@element-plus/icons-vue'

/**
 * 预警级别 / 预警类型的展示映射——单一真相源。
 *
 * 收敛前 useAlert.js 与 AlertList.vue 各自维护一份逐字相同的实现，
 * 两份拷贝各自演化、容易漂移；此处收敛为一份，两个消费方共用。
 */

export const getLevelIcon = (level) => {
  const icons = {
    info: InfoFilled,
    warning: Warning,
    danger: CircleCloseFilled,
    critical: CircleCloseFilled,
  }
  return icons[level] || InfoFilled
}

export const getLevelClass = (level) => {
  return `level-${level}`
}

export const getLevelTagType = (level) => {
  const types = {
    info: 'info',
    warning: 'warning',
    danger: 'danger',
    critical: 'danger',
  }
  return types[level] || 'info'
}

export const getLevelLabel = (level) => {
  const labels = {
    info: '信息',
    warning: '警告',
    danger: '危险',
    critical: '严重',
  }
  return labels[level] || level
}

export const getTypeLabel = (type) => {
  const labels = {
    volume_spike: '讨论量激增',
    negative_surge: '负面激增',
    sentiment_shift: '情感突变',
    hot_topic: '热点话题',
    keyword_match: '关键词匹配',
    custom: '自定义',
  }
  return labels[type] || type
}
