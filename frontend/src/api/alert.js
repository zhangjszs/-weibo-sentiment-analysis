import request from '@/api'

export function getAlertRules() {
  return request({
    url: '/api/alert/rules',
    method: 'get',
  })
}

export function createAlertRule(data) {
  return request({
    url: '/api/alert/rules',
    method: 'post',
    data,
  })
}

export function toggleAlertRule(ruleId) {
  return request({
    url: `/api/alert/rules/${ruleId}/toggle`,
    method: 'post',
  })
}

export function getAlertHistory(params = {}) {
  return request({
    url: '/api/alert/history',
    method: 'get',
    params,
  })
}

export function getAlertStats() {
  return request({
    url: '/api/alert/stats',
    method: 'get',
  })
}

export function markAllAlertsRead() {
  return request({
    url: '/api/alert/read-all',
    method: 'post',
  })
}

export function testAlert(data) {
  return request({
    url: '/api/alert/test',
    method: 'post',
    data,
  })
}
