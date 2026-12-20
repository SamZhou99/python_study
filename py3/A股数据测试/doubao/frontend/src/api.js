import axios from 'axios'

const http = axios.create({ baseURL: '/api', timeout: 60000 })

export const api = {
  health: () => http.get('/health').then(r => r.data),
  defaultParams: () => http.get('/params/default').then(r => r.data),
  startScan: (params) => http.post('/scan', params).then(r => r.data),
  scan: (id) => http.get(`/scan/${id}`, { timeout: 8000 }).then(r => r.data),
  abortScan: (id) => http.post(`/scan/${id}/abort`, null, { timeout: 8000 }).then(r => r.data),
  scans: (limit = 30) => http.get('/scans', { params: { limit } }).then(r => r.data),
  removeScan: (id) => http.delete(`/scan/${id}`).then(r => r.data),
  results: (id) => http.get(`/scan/${id}/results`).then(r => r.data),
  billboard: (id) => http.get(`/scan/${id}/billboard`).then(r => r.data),
  stats: (id) => http.get(`/scan/${id}/stats`).then(r => r.data),
  ladder: (id) => http.get(`/scan/${id}/ladder`).then(r => r.data),
  latest: () => http.get('/latest').then(r => r.data),
  kline: (code, days = 120) => http.get(`/kline/${code}`, { params: { days } }).then(r => r.data),
  minute: (code, days = 1) => http.get(`/minute/${code}`, { params: { days } }).then(r => r.data),
  hotmoney: (id) => http.get(`/scan/${id}/hotmoney`).then(r => r.data),
  seats: (id, params = {}) => http.get(`/scan/${id}/seats`, { params }).then(r => r.data),
  seatRank: (id) => http.get(`/scan/${id}/seat-rank`).then(r => r.data),
  hotMoneyMap: () => http.get('/hotmoney/map').then(r => r.data),
  addHotMoney: (body) => http.post('/hotmoney/map', body).then(r => r.data),
  delHotMoney: (id) => http.delete(`/hotmoney/map/${id}`).then(r => r.data),
  recalcHotMoney: (scanId = 0) =>
    http.post('/hotmoney/recalc', null, { params: { scan_id: scanId }, timeout: 120000 }).then(r => r.data),
  scheduler: () => http.get('/scheduler').then(r => r.data),
  saveScheduler: (body) => http.post('/scheduler/config', body).then(r => r.data),
  runScheduler: (date = '', force = false) =>
    http.post('/scheduler/run', null, { params: { date, force }, timeout: 180000 }).then(r => r.data),
  whStatus: () => http.get('/warehouse/status', { timeout: 8000 }).then(r => r.data),
  whDaily: (code, days = 250) =>
    http.get(`/warehouse/daily/${code}`, { params: { days } }).then(r => r.data),
  whRun: (mode = '', days = 0) => {
    const params = { mode }
    if (days) params.days = days
    return http.post('/warehouse/run', null, { params }).then(r => r.data)
  },
  whLog: (lines = 30) => http.get('/warehouse/log', { params: { lines } }).then(r => r.data),
}

// 龙虎榜未出时的提示语：算好「现在几点、该等还是该点」
export function boardTip(sched, scanDate, bbCount) {
  if (!sched) return ''
  if (Number(bbCount) > 0) return ''
  const now = new Date()
  const today = now.getFullYear() * 10000 + (now.getMonth() + 1) * 100 + now.getDate()
  const hm = now.getHours() * 60 + now.getMinutes()
  const [h, m] = String(sched.run_time || '18:30').split(':').map(Number)
  const runMin = h * 60 + m
  const [dh, dm] = String(sched.deadline || '23:30').split(':').map(Number)
  const dlMin = dh * 60 + dm

  if (!scanDate || scanDate === 'pending') return ''
  if (Number(scanDate) !== today) {
    return `该批次日期（${scanDate}）没有龙虎榜数据。自动抓取只补当天，历史日可手动点「立即抓取」。`
  }
  if (!sched.enabled) return '自动抓取已关闭，收盘后需要手动点「立即抓取」。'
  const wk = now.getDay()
  if (wk === 0 || wk === 6) return '今天休市，龙虎榜要到下一个交易日 18:00 前后才有。'
  if (hm < runMin) {
    return `今日龙虎榜通常 18:00 前后发布（深市稍晚），系统会在 ${sched.run_time} 自动抓取，到点刷新即可，不用手动跑选股。`
  }
  if (hm <= dlMin) {
    return `还没拿到数据，系统每 ${sched.retry_min} 分钟自动重试一次（截止 ${sched.deadline}），不用手动点。`
  }
  return `今天到 ${sched.deadline} 仍未取到数据，可点「立即抓取」再试一次。`
}

// 金额：元 -> 亿/万
export function money(v) {
  if (v === null || v === undefined || v === '') return '-'
  const n = Number(v)
  if (!isFinite(n)) return '-'
  const a = Math.abs(n)
  if (a >= 1e8) return (n / 1e8).toFixed(2) + '亿'
  if (a >= 1e4) return (n / 1e4).toFixed(1) + '万'
  return n.toFixed(0)
}

export function cap(v) {
  if (!v) return '-'
  return (Number(v) / 1e8).toFixed(1)
}

export const tierColor = {
  极高: '#cf1322',
  高: '#d46b08',
  中: '#096dd9',
  低: '#8c8c8c',
}