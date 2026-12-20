<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="1000"
    :destroy-on-close="true"
    wrap-class-name="kline-wrap"
    @cancel="close"
    @after-open-change="onAfterOpenChange"
  >
    <template #title>
      <div class="kl-head">
        <span class="kl-name">{{ stock.name || minuteInfo.name || stock.code }}</span>
        <span v-if="stock.name || minuteInfo.name" class="kl-code">{{ stock.code }}</span>
        <span v-if="isNum(stock.chg)" class="kl-chg" :class="stock.chg >= 0 ? 'up' : 'down'">
          {{ stock.chg > 0 ? '+' : '' }}{{ stock.chg.toFixed(2) }}%
        </span>
        <span v-if="stock.lbc > 1" class="lb" :class="'lb' + Math.min(stock.lbc, 5)">
          {{ stock.lbc }}板
        </span>
        <span v-if="isNum(stock.score)" class="kl-score">
          妖股分 <b>{{ stock.score }}</b>
        </span>
      </div>
    </template>

    <div class="kl-toolbar">
      <a-radio-group v-model:value="mode" size="small" button-style="solid" @change="onModeChange">
        <a-radio-button value="day">日线</a-radio-button>
        <a-radio-button value="min">分时</a-radio-button>
      </a-radio-group>
      <a-radio-group
        v-if="mode === 'day'"
        v-model:value="days"
        size="small"
        button-style="solid"
        @change="reload"
      >
        <a-radio-button :value="60">60日</a-radio-button>
        <a-radio-button :value="120">120日</a-radio-button>
        <a-radio-button :value="250">250日</a-radio-button>
      </a-radio-group>
      <span class="dim kl-tip">
        <template v-if="mode === 'min'">
          {{ minuteInfo.date }} 分时 · 成交量按手
          <template v-if="isNum(preClose)">
            · 昨收 {{ preClose.toFixed(2) }}
            <template v-if="isNum(lastPx)">
              · 现价 {{ lastPx.toFixed(2) }}
              <span :class="lastPx >= preClose ? 'up' : 'down'">
                {{ ((lastPx - preClose) / preClose * 100).toFixed(2) }}%
              </span>
            </template>
          </template>
        </template>
        <template v-else>
          <template v-if="src === 'qq'">前复权 · </template>
          <template v-else>不复权 · </template>
          红涨绿跌 · 滚轮缩放 / 拖动平移
        </template>
      </span>
    </div>

    <a-spin :spinning="loading" :tip="mode === 'min' ? '加载分时…' : '加载日线…'">
      <div ref="box" class="kl-box"></div>
    </a-spin>

    <div class="kl-foot dim">
      <span v-if="err" class="down">{{ err }}</span>
      <span v-else-if="mode === 'min'">
        数据源：{{ minSrc === 'qq' ? '腾讯分时（备用，东财限流时自动切换）' : '东财分时' }}（1 分钟） · 共 {{ bars.length }} 根 ·
        价格线按当日涨跌着色（红涨绿跌） · 橙线为当日均价 · 灰虚线为昨收（落在可视范围内才显示）
      </span>
      <span v-else>数据源：{{ srcLabel }}
        <template v-if="bars.length"> · 共 {{ bars.length }} 根 · {{ firstDay }} ~ {{ lastDay }}</template>
      </span>
    </div>
  </a-modal>
</template>

<script setup>
import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { init, dispose, registerIndicator } from 'klinecharts'
import { api } from '../api'

const props = defineProps({
  open: { type: Boolean, default: false },
  stock: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['update:open'])

const box = ref(null)
const loading = ref(false)
const err = ref('')
const days = ref(120)
const src = ref('sina')
const bars = ref([])
const firstDay = ref('')
const lastDay = ref('')
const mode = ref('day')            // day=日线蜡烛 / min=分时走势
const preClose = ref(null)         // 分时用：昨收，画基准虚线
const minSrc = ref('em')           // 分时数据源：em=东财 / qq=腾讯备用
const minuteInfo = ref({ date: '', name: '' })

// 日线来源：本地数据仓 / 新浪 / 腾讯备用
const srcLabel = computed(() => {
  if (src.value === 'warehouse') return '本地数据仓（前复权，收盘后同步）'
  if (src.value === 'qq') return '腾讯前复权日线（备用）'
  return '新浪日线'
})

const lastPx = computed(() => {
  const b = bars.value
  return b.length ? b[b.length - 1].close : null
})

let chart = null
const cache = new Map()

const RED = '#f5425d'
const GREEN = '#16c784'
const GRAY = '#8b93a7'
const LINE = '#262d3d'
const GRID = '#1b2231'

const STYLES = {
  grid: {
    show: true,
    horizontal: { show: true, size: 1, color: GRID },
    vertical: { show: true, size: 1, color: GRID },
  },
  candle: {
    type: 'candle_solid',
    bar: {
      upColor: RED, downColor: GREEN, noChangeColor: GRAY,
      upBorderColor: RED, downBorderColor: GREEN, noChangeBorderColor: GRAY,
      upWickColor: RED, downWickColor: GREEN, noChangeWickColor: GRAY,
    },
    priceMark: {
      high: { color: GRAY, textColor: GRAY, textSize: 10 },
      low: { color: GRAY, textColor: GRAY, textSize: 10 },
      last: {
        upColor: RED, downColor: GREEN, noChangeColor: GRAY,
        line: { show: true, style: 'dashed', dashedValue: [4, 4], size: 1 },
        text: {
          show: true, size: 11, color: '#ffffff', backgroundColor: RED,
          paddingLeft: 4, paddingTop: 2, paddingRight: 4, paddingBottom: 2,
        },
      },
    },
    tooltip: {
      showRule: 'follow_cross', showType: 'standard',
      labelsColor: GRAY, valuesColor: '#e6e8ee', textSize: 12,
    },
  },
  xAxis: {
    show: true, size: 26,
    axisLine: { show: true, color: LINE, size: 1 },
    tickText: { show: true, color: GRAY, size: 11 },
    tickLine: { show: true, size: 1, color: LINE },
  },
  yAxis: {
    show: true, size: 58, position: 'right',
    axisLine: { show: true, color: LINE, size: 1 },
    tickText: { show: true, color: GRAY, size: 11 },
    tickLine: { show: true, size: 1, color: LINE },
  },
  separator: { size: 1, color: LINE },
  crosshair: {
    show: true,
    horizontal: {
      show: true,
      line: { show: true, style: 'dashed', dashedValue: [4, 2], size: 1, color: '#5c6a85' },
      text: { show: true, color: '#ffffff', size: 11, backgroundColor: '#3a4559' },
    },
    vertical: {
      show: true,
      line: { show: true, style: 'dashed', dashedValue: [4, 2], size: 1, color: '#5c6a85' },
      text: { show: true, color: '#ffffff', size: 11, backgroundColor: '#3a4559' },
    },
  },
  indicator: {
    bars: [{ upColor: RED, downColor: GREEN, noChangeColor: GRAY }],
    lines: [
      { color: '#f0a020', size: 1 },
      { color: '#6b7dff', size: 1 },
      { color: '#16c784', size: 1 },
      { color: '#f5425d', size: 1 },
    ],
    tooltip: { text: { color: GRAY, size: 11 } },
    lastValueMark: { show: false },
  },
}

function isNum(v) {
  return typeof v === 'number' && isFinite(v)
}

// 分时图样式：蜡烛换成面积图，去掉高低点标注，配色后面按当日涨跌动态改
const MIN_STYLES = {
  ...STYLES,
  candle: {
    ...STYLES.candle,
    type: 'area',
    area: {
      lineSize: 1.8,
      lineColor: '#4f8cff',
      smooth: false,
      value: 'close',
      backgroundColor: [
        { offset: 0, color: 'rgba(79,140,255,0.32)' },
        { offset: 1, color: 'rgba(79,140,255,0.02)' },
      ],
    },
    priceMark: {
      ...STYLES.candle.priceMark,
      high: { show: false },
      low: { show: false },
    },
  },
}

// 均价线：klinecharts 没有「当日均价」指标，注册一个直接读 bar.avg 的
let avgReady = false
function ensureAvgIndicator() {
  if (avgReady) return
  avgReady = true
  try {
    registerIndicator({
      name: 'AVGPRICE',
      shortName: '均价',
      series: 'price',
      // shortName 已经显示「均价」，figure 的 title 留空，否则会拼成「均价 均价: 5.29」
      figures: [{ key: 'avg', title: '', type: 'line' }],
      // 东财分时的 avg 是当日累计均价；万一字段没带过来就用收盘价兜底
      calc: (data) => data.map((d) => ({ avg: isNum(d.avg) ? d.avg : d.close })),
    })
  } catch (e) { /* 已经注册过就会抛，忽略 */ }
}

function fmtDay(ts) {
  const d = new Date(ts)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function close() {
  emit('update:open', false)
}

function ensureChart() {
  if (chart) return chart
  if (!box.value) return null
  const isMin = mode.value === 'min'
  chart = init(box.value, { styles: isMin ? MIN_STYLES : STYLES, locale: 'zh-CN' })
  if (!chart) return null

  const has = (name, paneId) => {
    try {
      return (chart.getIndicators(paneId) || []).some((i) => i.name === name)
    } catch (e) {
      return false
    }
  }

  if (isMin) {
    // 分时只要均价线 + 成交量，不需要 MA / MACD
    ensureAvgIndicator()
    if (!has('AVGPRICE', 'candle_pane')) {
      chart.createIndicator('AVGPRICE', false, { id: 'candle_pane' })
    }
    if (!has('VOL')) chart.createIndicator('VOL', false, { id: 'vol_pane' })
    try { chart.setPaneOptions({ id: 'vol_pane', height: 82, minHeight: 50 }) } catch (e) { /* 低版本无此方法 */ }
  } else {
    // 主图均线 → 成交量副图 → MACD 副图，顺序决定上下排列
    if (!has('MA', 'candle_pane')) chart.createIndicator('MA', false, { id: 'candle_pane' })
    if (!has('VOL')) chart.createIndicator('VOL', false, { id: 'vol_pane' })
    if (!has('MACD')) chart.createIndicator('MACD', false, { id: 'macd_pane' })
    try {
      chart.setPaneOptions({ id: 'vol_pane', height: 78, minHeight: 50 })
      chart.setPaneOptions({ id: 'macd_pane', height: 88, minHeight: 50 })
    } catch (e) { /* 低版本无此方法，忽略 */ }
  }

  chart.resize()
  return chart
}

// 分时按当日涨跌上色，并画一条昨收基准虚线
function styleMinute(c) {
  const up = isNum(preClose.value) && isNum(lastPx.value)
    ? lastPx.value >= preClose.value
    : true
  try {
    c.setStyles({
      candle: {
        area: {
          lineColor: up ? RED : GREEN,
          backgroundColor: [
            { offset: 0, color: up ? 'rgba(245,66,93,0.30)' : 'rgba(22,199,132,0.30)' },
            { offset: 1, color: up ? 'rgba(245,66,93,0.02)' : 'rgba(22,199,132,0.02)' },
          ],
        },
      },
    })
  } catch (e) { /* 样式设置失败不影响画图 */ }

  try {
    c.removeOverlay()
    if (isNum(preClose.value) && bars.value.length) {
      c.createOverlay({
        name: 'horizontalStraightLine',
        points: [{ timestamp: bars.value[0].timestamp, value: preClose.value }],
        styles: { line: { color: '#8b93a7', size: 1, style: 'dashed', dashedValue: [4, 4] } },
        lock: true,
      })
    }
  } catch (e) { /* overlay 失败就不画基准线，图照常显示 */ }
}

function destroyChart() {
  if (!chart) return
  try { dispose(box.value || chart) } catch (e) { /* 容器已卸载，忽略 */ }
  chart = null
}

async function fetchBars() {
  const code = props.stock?.code
  const key = `${code}_${days.value}`
  if (cache.has(key)) return cache.get(key)
  const d = await api.kline(code, days.value)
  const list = d.bars || []
  cache.set(key, { bars: list, source: d.source })
  return { bars: list, source: d.source }
}

async function waitBox(retry = 24) {
  for (let i = 0; i < retry; i++) {
    if (box.value) return true
    await new Promise((r) => setTimeout(r, 50))
  }
  return false
}

async function load() {
  if (!props.stock?.code) return
  loading.value = true
  err.value = ''
  const isMin = mode.value === 'min'
  try {
    if (isMin) {
      const d = await api.minute(props.stock.code)
      bars.value = d.bars || []
      preClose.value = isNum(d.pre_close) ? d.pre_close : null
      minSrc.value = d.source === 'qq' ? 'qq' : 'em'
      minuteInfo.value = { date: d.date || '', name: d.name || '' }
      if (!bars.value.length) {
        err.value = '没有取到分时数据'
        return
      }
      firstDay.value = minuteInfo.value.date
      lastDay.value = minuteInfo.value.date
    } else {
      const r = await fetchBars()
      bars.value = r.bars || []
      src.value = ['qq', 'warehouse'].includes(r.source) ? r.source : 'sina'
      if (!bars.value.length) {
        err.value = '没有取到日线数据'
        return
      }
      firstDay.value = fmtDay(bars.value[0].timestamp)
      lastDay.value = fmtDay(bars.value[bars.value.length - 1].timestamp)
    }

    await nextTick()
    if (!(await waitBox())) {
      err.value = '图表容器未就绪，请关闭后重试'
      return
    }
    const c = ensureChart()
    if (!c) {
      err.value = '图表容器初始化失败，请关闭后重试'
      return
    }
    c.applyNewData(bars.value)
    if (mode.value === 'min') {
      styleMinute(c)
      // 分时要把当天 241 根全塞进一屏，否则默认只显示后半段
      const w = (box.value && box.value.clientWidth) || 900
      try {
        c.setBarSpace(Math.max(1, Math.floor((w - 66) / Math.max(bars.value.length, 1))))
      } catch (e) { /* 拿不到 barSpace 就保持默认缩放 */ }
    }
    c.resize()
    c.scrollToRealTime(0)
  } catch (e) {
    err.value = e?.response?.data?.detail || e?.message || '加载失败'
  } finally {
    loading.value = false
  }
}

function onModeChange() {
  // 面积图和蜡烛图的指标、样式都不一样，直接重建最省事也最不容易出状态残留
  destroyChart()
  bars.value = []
  err.value = ''
  load()
}

function reload() {
  load()
}

async function onAfterOpenChange(vis) {
  if (vis) {
    await nextTick()
    // 弹窗动画结束后容器尺寸才稳定
    setTimeout(() => {
      if (!chart) ensureChart()
      if (chart) chart.resize()
    }, 60)
  } else {
    destroyChart()
    bars.value = []
    err.value = ''
  }
}

watch(
  () => props.open,
  async (v) => {
    if (v) {
      await nextTick()
      load()
    } else {
      destroyChart()
    }
  },
)

watch(
  () => props.stock?.code,
  () => {
    if (props.open) load()
  },
)

onBeforeUnmount(destroyChart)
</script>