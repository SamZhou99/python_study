<template>
  <a-config-provider :theme="theme">
  <div class="wrap">
    <!-- 顶栏 -->
    <div class="topbar">
      <div class="brand">
        <h1>复盘选股工具</h1>
        <span class="sub">
          三日涨停 · 竞价换手 · 封单 · 资金流 · 连板梯队
        </span>
      </div>
      <div>
        <a-tooltip :title="whTip">
          <span class="wh-badge" :class="{ busy: wh.running, warn: !wh.ready, stale: whStale }" @click="onWhClick">
            <span class="dot" :class="{ busy: wh.running }"></span>
            <template v-if="wh.running">采集 {{ wh.pct || 0 }}%<template v-if="wh.progress?.done"> · {{ wh.progress.done }}/{{ wh.progress.total }}</template></template>
            <template v-else-if="wh.ready">数据仓 {{ (wh.last_date || '').slice(5) }}</template>
            <template v-else>数据仓未建</template>
          </span>
        </a-tooltip>
        <span class="dot" :class="{ busy: scanning }"></span>
        <span class="dim" style="font-size:12px">
          {{ scanning ? '选股进行中' : '空闲' }}
          <template v-if="scan && scan.trade_date && scan.trade_date !== 'pending'">
            ｜ 当前批次 #{{ scan.id }} · {{ fmtDate(scan.trade_date) }}
            <span class="mode-badge" :class="scan.data_mode === 'hist' ? 'hist' : scan.data_mode === 'auto' ? 'auto' : 'live'">
              {{ scan.data_mode === 'hist' ? '历史回看' : scan.data_mode === 'auto' ? '仅龙虎榜' : '实时' }}
            </span>
          </template>
          <a v-if="scanning" class="abort-link" @click="abortWait">停止等待</a>
        </span>
      </div>
    </div>

    <a-row :gutter="16">
      <!-- 左主区 -->
      <a-col :xs="24" :lg="18">
        <ScanPanel
          :scanning="scanning"
          :scan="scan"
          :defaults="defaults"
          @start="onStart"
        />

        <StatsCards v-if="stats && stats.count" :stats="stats" />

        <div class="notes-bar" v-if="scan && scan.notes">
          <span class="notes-mark">i</span>
          <span>{{ scan.notes }}</span>
        </div>

        <AutoBillboard
          :scan-date="scan?.trade_date || ''"
          :bb-count="scan?.bb_count || 0"
          @refresh="reloadCurrent"
        />

        <div class="panel" v-if="results.length || billboard.length">
          <a-tabs v-model:activeKey="tab">
            <a-tab-pane key="result" :tab="`选股结果 ${results.length}`">
              <ResultTable :rows="results" @kline="openKline" />
            </a-tab-pane>
            <a-tab-pane key="billboard" :tab="`龙虎榜 ${billboard.length}`">
              <BillboardTable :rows="billboard" @kline="openKline" />
            </a-tab-pane>
            <a-tab-pane key="ladder" :tab="`连板梯队 ${ladder.length}`">
              <LadderView :groups="ladder" @kline="openKline" />
            </a-tab-pane>
            <a-tab-pane key="hotmoney" tab="游资动向">
              <HotMoneyPanel
                v-if="tab === 'hotmoney'"
                :key="hmKey"
                :scan-id="scan?.id || 0"
                :scan-date="scan?.trade_date || ''"
                @kline="openKline"
              />
            </a-tab-pane>
          </a-tabs>
        </div>

        <div class="panel empty" v-else-if="!scanning">
          还没有数据。点右上角「开始选股」，或从右侧历史批次里选一个。
        </div>
      </a-col>

      <!-- 右侧 -->
      <a-col :xs="24" :lg="6">
        <div class="panel">
          <div class="panel-title">历史批次</div>
          <div v-if="!history.length" class="dim" style="font-size:13px">暂无</div>
          <div
            v-for="h in history"
            :key="h.id"
            class="list-item"
            :class="{ active: scan && scan.id === h.id }"
            @click="loadScan(h.id)"
          >
            <span>
              #{{ h.id }} · {{ fmtDate(h.trade_date) }}
              <span v-if="h.data_mode === 'hist'" class="tag-mini hist-mini">历史</span>
              <span v-else-if="h.data_mode === 'auto'" class="tag-mini auto-mini">仅榜</span>
              <span class="tag-mini" style="margin-left:6px">
                {{ h.data_mode === 'auto' ? (h.bb_count || 0) + '榜' : (h.final_count || 0) + '只' }}
              </span>
            </span>
            <span class="li-right">
              <a-tag
                :color="h.status === 'done' ? 'green' : h.status === 'failed' ? 'red' : 'gold'"
                style="margin:0;font-size:11px"
              >
                {{ h.status === 'done' ? '完成' : h.status === 'failed' ? '失败' : '进行' }}
              </a-tag>
              <a-popconfirm
                :title="`删除批次 #${h.id}？结果和席位数据一起删掉，不可恢复`"
                ok-text="删除"
                cancel-text="取消"
                placement="left"
                @confirm="onDelete(h)"
              >
                <a class="li-del" title="删除此批次" @click.stop>×</a>
              </a-popconfirm>
            </span>
          </div>
        </div>

        <div class="panel">
          <div class="panel-title">评分维度</div>
          <div class="bars">
            <div class="bar-row" v-for="d in dims" :key="d.name">
              <span class="dim">{{ d.name }}</span>
              <div class="bar-track">
                <div class="bar-fill" :style="{ width: (d.w / 22 * 100) + '%' }"></div>
              </div>
              <span class="num">{{ d.w }}</span>
            </div>
          </div>
          <div class="dim" style="font-size:11px;margin-top:10px;line-height:1.7">
            满分 100。连板高度与封单强度权重最高，二者是游资接力最看重的两个因子。
          </div>
        </div>
      </a-col>
    </a-row>

    <KlineModal v-model:open="klineOpen" :stock="klineStock" />
  </div>
  </a-config-provider>
</template>

<script setup>
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { message, theme as antTheme } from 'ant-design-vue'
import { api } from './api'
import ScanPanel from './components/ScanPanel.vue'
import StatsCards from './components/StatsCards.vue'
import ResultTable from './components/ResultTable.vue'
import BillboardTable from './components/BillboardTable.vue'
import LadderView from './components/LadderView.vue'
import KlineModal from './components/KlineModal.vue'
import HotMoneyPanel from './components/HotMoneyPanel.vue'
import AutoBillboard from './components/AutoBillboard.vue'

const theme = {
  algorithm: antTheme.darkAlgorithm,
  token: {
    colorPrimary: '#6b7dff',
    colorBgBase: '#0e1117',
    colorBgContainer: '#161b26',
    colorBgElevated: '#1d2432',
    colorBorder: '#262d3d',
    colorBorderSecondary: '#1f2634',
    borderRadius: 8,
    fontSize: 14,
  },
}

const scanning = ref(false)
const scan = ref(null)
const stats = ref(null)
const results = ref([])
const billboard = ref([])
const ladder = ref([])
const history = ref([])
const defaults = ref({ date: '', min_chg: 5, max_cap: 300, bid_pct: 29.25, bid_abs: 0, bid_pressure: true })
const tab = ref(new URLSearchParams(location.search).get('tab') || 'result')

const klineOpen = ref(false)
const klineStock = ref({})

const sched = ref(null)
const hmKey = ref(0)
const wh = ref({ ready: false, running: false, last_date: '', rows: 0, stocks: 0 })
const whLog = ref([])

// 工作日却没有今天的行情 → 标黄提醒（15:40 后会自动补上）
const whStale = computed(() => {
  const d = wh.value.last_date
  if (!d || !wh.value.ready || wh.value.running) return false
  const n = new Date()
  const t = `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
  if (d === t) return false
  const wd = n.getDay()
  return wd !== 0 && wd !== 6
})

const whTip = computed(() => {
  const w = wh.value
  if (w.running) {
    const p = w.progress || {}
    const tail = p.done && p.total ? `（${p.done}/${p.total} 只）` : ''
    const sec = p.elapsed ? `，已跑 ${Math.floor(p.elapsed / 60)} 分 ${p.elapsed % 60} 秒` : ''
    return `正在采集${tail}${sec}。完成前页面读到的仍是旧数据，点一下看日志。`
  }
  if (!w.ready) return '数据仓还没建立。点击开始建仓（约 6 分钟），之后看 K 线不再走网络。'
  const parts = [
    `数据到 ${w.last_date}`,
    `${w.stocks} 只 / ${w.rows} 行`,
    `范围 ${w.first_date} ~ ${w.last_date}`,
  ]
  if (w.plan_why) parts.push(`今天计划：${w.plan_why}`)
  if (w.last_rebuild) parts.push(`上次全量 ${fmtDate(w.last_rebuild)}`)
  if (whStale.value) parts.push('今日行情还没入库，15:40 后自动补，也可以点这里立刻补')
  else parts.push('点一下立即补一次')
  return parts.join(' · ')
})

async function loadWh() {
  try {
    const w = await api.whStatus()
    // 进度直接读采集进程写的进度文件，不再解析日志
    // （日志在 Windows 管道下是 GBK，正则匹配不上，会一直显示 0%）
    w.pct = w.running ? (w.progress?.pct ?? 0) : 0
    w.eta = w.running ? (w.progress?.elapsed ?? 0) : 0
    wh.value = w
  } catch (e) { /* 仓库接口不可用不影响主流程 */ }
}

async function onWhClick() {
  if (wh.value.running) {
    const r = await api.whLog(12)
    message.info((r.lines || []).slice(-6).join('\n') || '采集中，暂无日志', 6)
    return
  }
  try {
    const r = await api.whRun()          // 不传 mode：按当天计划，平日只补增量
    if (r.skipped) {
      message.info(r.msg || '仓库已是最新')
      await loadWh()
      return
    }
    const tag = r.mode === 'rebuild' ? '全量重建' : '增量补数'
    message.success(`${tag}已启动，${r.msg || ''}`)
    await loadWh()
  } catch (e) {
    message.error(e?.response?.data?.detail || '启动失败，看看 logs/warehouse.log')
  }
}

async function reloadCurrent() {
  if (scan.value?.id) await loadScan(scan.value.id)
  await loadHistory()
  hmKey.value++
  message.success('龙虎榜已更新')
}

function openKline(record) {
  klineStock.value = { ...record }
  klineOpen.value = true
}

// 支持 http://127.0.0.1:8000/?kline=600280 直接打开某只票的日线
function openKlineByCode(code) {
  if (!code) return
  const r = results.value.find((x) => x.code === code)
  openKline(r || { code })
}

const dims = [
  { name: '连板', w: 22 },
  { name: '封单', w: 20 },
  { name: '首封', w: 10 },
  { name: '封板质量', w: 8 },
  { name: '换手', w: 8 },
  { name: '市值', w: 10 },
  { name: '龙虎榜', w: 6 },
  { name: '主力', w: 10 },
  { name: '题材', w: 10 },
]

let timer = null
let whTimer = null

function fmtDate(d) {
  if (!d || d === 'pending' || d.length !== 8) return d || '-'
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}`
}

async function loadLatest() {
  try {
    const d = await api.latest()
    if (d.scan) {
      scan.value = d.scan
      stats.value = d.stats
      results.value = d.results || []
      billboard.value = d.billboard || []
      await loadLadder(d.scan.id)
      if (!results.value.length && billboard.value.length && tab.value === 'result') {
        tab.value = 'billboard'
      }
    }
  } catch (e) { /* 首次没有数据，忽略 */ }
}

async function loadHistory() {
  try { history.value = await api.scans() } catch (e) { /* ignore */ }
}

async function loadLadder(id) {
  try { ladder.value = await api.ladder(id) } catch (e) { ladder.value = [] }
}

async function onDelete(h) {
  const isCurrent = scan.value && scan.value.id === h.id
  if (isCurrent && scanning.value) {
    // 正在看的就是这个批次，且它还在跑：先停掉再删，免得线程对着已删的行写状态
    clearInterval(timer)
    scanning.value = false
    try { await api.abortScan(h.id) } catch (e) {}
  }
  try {
    await api.removeScan(h.id)
    message.success(`已删除批次 #${h.id}`)
    if (isCurrent) {
      scan.value = null
      results.value = []
      billboard.value = []
      ladder.value = []
      stats.value = null
      await loadLatest()
    }
    await loadHistory()
  } catch (e) {
    message.error('删除失败：' + (e?.response?.data?.detail || e.message))
  }
}

async function loadScan(id) {
  const s = await api.scan(id)
  scan.value = s
  hmKey.value++
  if (s.status === 'done') {
    stats.value = await api.stats(id)
    results.value = await api.results(id)
    billboard.value = await api.billboard(id)
    await loadLadder(id)
    if (!results.value.length && billboard.value.length && tab.value === 'result') {
      tab.value = 'billboard'
    }
  } else if (s.status === 'running') {
    attachPolling(id)
  }
}

function attachPolling(id) {
  scanning.value = true
  clearInterval(timer)
  let fail = 0
  timer = setInterval(async () => {
    try {
      const s = await api.scan(id)
      fail = 0
      scan.value = s
      if (s.status === 'done') {
        clearInterval(timer)
        scanning.value = false
        stats.value = await api.stats(id)
        results.value = await api.results(id)
        billboard.value = await api.billboard(id)
        await loadLadder(id)
        await loadHistory()
        message.success(`选股完成，入选 ${s.final_count} 只`)
      } else if (s.status === 'failed') {
        clearInterval(timer)
        scanning.value = false
        message.error('选股失败：' + (s.message || '未知错误'))
        await loadHistory()
      }
    } catch (e) {
      // 偶尔一次失败当网络抖动重试；连续失败说明后端已经不可达，必须停下来报错
      fail++
      if (fail >= 3) {
        clearInterval(timer)
        scanning.value = false
        message.error({
          content: '连不上后端（端口 8000 没响应）。请检查服务窗口是否还在运行，或重新运行「启动.bat」，然后刷新页面。',
          duration: 10,
        })
      }
    }
  }, 1500)
}

async function abortWait() {
  const id = scan.value?.id
  clearInterval(timer)
  scanning.value = false
  if (id) {
    try { await api.abortScan(id) } catch (e) { /* 后端已不可达，也照样停止等待 */ }
  }
  message.info('已停止等待。后端如果还在跑，跑完的结果仍会留在历史批次里。')
  await loadHistory()
}

async function onStart(params) {
  if (scanning.value) return
  try {
    const r = await api.startScan(params)
    scanning.value = true
    results.value = []
    billboard.value = []
    ladder.value = []
    stats.value = null
    attachPolling(r.scan_id)
    await loadHistory()
  } catch (e) {
    const msg = e?.response?.data?.detail || e.message
    message.error(msg)
  }
}

onMounted(async () => {
  try { defaults.value = { ...defaults.value, ...(await api.defaultParams()) } } catch (e) {}
  await loadLatest()
  await loadHistory()
  loadWh()
  whTimer = setInterval(loadWh, 15000)
  try {
    const h = await api.health()
    if (h.running && h.current_scan) attachPolling(h.current_scan)
  } catch (e) {}
  const kc = new URLSearchParams(location.search).get('kline')
  if (kc) setTimeout(() => openKlineByCode(kc), 300)
})

onUnmounted(() => {
  clearInterval(timer)
  if (whTimer) clearInterval(whTimer)
})
</script>