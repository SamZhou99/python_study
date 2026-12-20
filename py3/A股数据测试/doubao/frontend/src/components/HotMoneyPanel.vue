<template>
  <div class="hm-wrap">
    <div class="hm-bar">
      <span class="dim">
        识别出 <b style="color:var(--gold)">{{ items.length }}</b> 位游资
        · 当日席位 {{ seats.length }} 条
        <span v-if="scanDate" style="margin-left:8px">{{ scanDate }}</span>
      </span>
      <div style="display:flex;gap:8px;align-items:center">
        <a-checkbox v-model:checked="onlyHot" style="font-size:12px">只看游资席位</a-checkbox>
        <a-button size="small" @click="mapOpen = true">席位映射</a-button>
      </div>
    </div>

    <div v-if="loading" class="hm-loading"><a-spin /></div>

    <template v-else>
      <div v-if="!items.length" class="empty" style="padding:36px 0">
        这一批没有可用的游资数据。可能是当日龙虎榜还没发布（通常 18:00 前后，个别日子到 19:00 之后），
        或者榜上没有命中已配置的游资席位。
      </div>

      <div v-else class="hm-grid">
        <div
          v-for="h in items"
          :key="h.money_name"
          class="hm-card"
          :class="{ active: cur === h.money_name }"
          @click="cur = cur === h.money_name ? '' : h.money_name"
        >
          <div class="hm-card-head">
            <span class="hm-name">{{ h.money_name }}</span>
            <span class="hm-cnt">{{ h.stock_count }}只</span>
          </div>
          <div class="hm-net num" :class="h.net >= 0 ? 'up' : 'down'">
            {{ h.net >= 0 ? '+' : '' }}{{ (h.net / 1e4).toFixed(0) }}<span class="hm-unit">万</span>
          </div>
          <div class="hm-sub">
            <span class="up">买 {{ (h.buy / 1e4).toFixed(0) }}</span>
            <span class="dim"> · </span>
            <span class="down">卖 {{ (h.sell / 1e4).toFixed(0) }}</span>
          </div>
          <div class="hm-dept dim" :title="(h.depts || []).join('\n')">
            {{ h.dept_count }} 个席位
          </div>
        </div>
      </div>

      <div v-if="curItem" class="hm-detail">
        <div class="hm-sec-title">
          <b>{{ curItem.money_name }}</b> 当日操作
          <span class="dim hm-depts" :title="(curItem.depts || []).join('\n')">
            {{ (curItem.depts || []).join('、') }}
          </span>
        </div>
        <a-table
          :columns="stockCols"
          :data-source="curItem.stocks"
          row-key="code"
          size="small"
          :pagination="false"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'name'">
              <a class="hm-stock" @click="emit('kline', record)">{{ record.name || record.code }}</a>
              <span class="dim" style="font-size:11px;margin-left:6px">{{ record.code }}</span>
            </template>
            <template v-else-if="column.key === 'buy'">
              <span class="num up">{{ (record.buy / 1e4).toFixed(0) }}</span>
            </template>
            <template v-else-if="column.key === 'sell'">
              <span class="num down">{{ (record.sell / 1e4).toFixed(0) }}</span>
            </template>
            <template v-else-if="column.key === 'net'">
              <span class="num" :class="record.net >= 0 ? 'up' : 'down'" style="font-weight:600">
                {{ record.net >= 0 ? '+' : '' }}{{ (record.net / 1e4).toFixed(0) }}
              </span>
            </template>
          </template>
        </a-table>
      </div>

      <div class="hm-rank">
        <div class="hm-sec-title">
          股票席位净额排行
          <span class="dim hm-rank-sub">
            当日全部营业部席位净额合计 · 从大到小 · 只含当日榜 · 点股票看K线
          </span>
        </div>
        <div v-if="!rank.length" class="dim" style="font-size:12px;padding:6px 0">这一批没有席位明细</div>
        <div v-else class="hm-rank-list">
          <div v-for="(r, i) in rank" :key="r.code" class="hm-rank-row">
            <div class="hm-rank-top">
              <span class="hm-rank-no">{{ i + 1 }}</span>
              <a class="hm-stock hm-rank-name" @click="emit('kline', r)">{{ r.name }}</a>
              <span class="dim hm-rank-code">{{ r.code }}</span>
              <span v-if="/^(11|12)/.test(r.code)" class="hm-cat hm-cat-cb">转债</span>
              <span v-else-if="/^(4|8|920)/.test(r.code)" class="hm-cat hm-cat-bj">北交所</span>
              <span class="num hm-rank-net" :class="r.net > 0 ? 'up' : r.net < 0 ? 'down' : 'dim'">
                {{ r.net > 0 ? '+' : '' }}{{ (r.net / 1e4).toFixed(0) }}<span class="hm-unit">万</span>
              </span>
              <span class="hm-rank-own">
                <span v-for="h in r.hot_money" :key="h" class="hm-tag">{{ h }}</span>
                <span v-for="k in r.kinds" :key="k" class="hm-kind">{{ k }}</span>
                <span v-if="!r.hot_money.length && !r.kinds.length" class="dim hm-nokind">未识别</span>
              </span>
              <span class="dim hm-rank-cnt">{{ r.seat_count }} 席</span>
            </div>
            <div class="hm-rank-seats">
              <template v-for="(s, si) in r.seats" :key="s.dept_name">
                <span v-if="si" class="hm-seat-sep">，</span>
                <span class="hm-seat" :title="s.dept_name">{{ s.dept_name }}
                  <span class="num hm-seat-net" :class="s.net > 0 ? 'up' : s.net < 0 ? 'down' : 'dim'">
                    {{ s.net > 0 ? '+' : '' }}{{ (s.net / 1e4).toFixed(0) }}万
                  </span>
                </span>
              </template>
            </div>
          </div>
        </div>
      </div>

      <div class="hm-seats">
        <div class="hm-sec-title">
          营业部席位明细
          <span class="dim" style="font-weight:400;font-size:12px;margin-left:8px">
            只取当日榜，三日累计榜不计入（否则金额会重复翻倍）
          </span>
        </div>
        <a-table
          :columns="seatCols"
          :data-source="shownSeats"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 15, showSizeChanger: false, showTotal: t => `共 ${t} 条` }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'stock'">
              <a class="hm-stock" @click="emit('kline', record)">{{ record.name || record.code }}</a>
              <span class="dim" style="font-size:11px;margin-left:6px">{{ record.code }}</span>
            </template>
            <template v-else-if="column.key === 'dept'">
              <span :title="record.dept_name">{{ record.dept_name }}</span>
            </template>
            <template v-else-if="column.key === 'buy'">
              <span class="num">{{ record.buy ? (record.buy / 1e4).toFixed(0) : '-' }}</span>
            </template>
            <template v-else-if="column.key === 'sell'">
              <span class="num">{{ record.sell ? (record.sell / 1e4).toFixed(0) : '-' }}</span>
            </template>
            <template v-else-if="column.key === 'net'">
              <span class="num" :class="record.net > 0 ? 'up' : record.net < 0 ? 'down' : 'dim'"
                    style="font-weight:600">
                {{ record.net > 0 ? '+' : '' }}{{ (record.net / 1e4).toFixed(0) }}
              </span>
            </template>
            <template v-else-if="column.key === 'tag'">
              <span v-if="record.hot_money" class="hm-tag">{{ record.hot_money }}</span>
              <span v-else class="dim" style="font-size:11px">{{ kindOf(record.dept_name) }}</span>
            </template>
          </template>
        </a-table>
      </div>
    </template>

    <HotMoneyMapModal v-model:open="mapOpen" @saved="reload" />
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { api } from '../api'
import HotMoneyMapModal from './HotMoneyMapModal.vue'

const props = defineProps({
  scanId: { type: Number, default: 0 },
  scanDate: { type: String, default: '' },
})
const emit = defineEmits(['kline'])

const items = ref([])
const seats = ref([])
const rank = ref([])
const loading = ref(false)
const cur = ref('')
const onlyHot = ref(false)
const mapOpen = ref(false)

const curItem = computed(() => items.value.find((x) => x.money_name === cur.value) || null)

const shownSeats = computed(() =>
  onlyHot.value ? seats.value.filter((s) => s.hot_money) : seats.value,
)

const stockCols = [
  { title: '股票', key: 'name', width: 190 },
  { title: '买入(万)', key: 'buy', width: 110, align: 'right' },
  { title: '卖出(万)', key: 'sell', width: 110, align: 'right' },
  { title: '净额(万)', key: 'net', width: 120, align: 'right' },
]

const seatCols = [
  { title: '股票', key: 'stock', width: 150 },
  { title: '营业部', key: 'dept', ellipsis: true },
  { title: '买入(万)', key: 'buy', width: 92, align: 'right' },
  { title: '卖出(万)', key: 'sell', width: 92, align: 'right' },
  { title: '净额(万)', key: 'net', width: 100, align: 'right' },
  { title: '归属', key: 'tag', width: 108 },
]

function kindOf(name) {
  const n = name || ''
  if (n.includes('机构专用')) return '机构'
  if (n.includes('沪股通') || n.includes('深股通')) return '北向'
  if (n.includes('自然人') || n.includes('投资者')) return '汇总'
  return '未识别'
}

async function reload() {
  if (!props.scanId) {
    items.value = []
    seats.value = []
    rank.value = []
    return
  }
  loading.value = true
  try {
    const [h, s, r] = await Promise.all([
      api.hotmoney(props.scanId),
      api.seats(props.scanId),
      api.seatRank(props.scanId),
    ])
    items.value = h || []
    seats.value = s || []
    rank.value = r || []
    if (cur.value && !items.value.some((x) => x.money_name === cur.value)) cur.value = ''
  } catch (e) {
    items.value = []
    seats.value = []
    rank.value = []
  } finally {
    loading.value = false
  }
}

watch(() => props.scanId, reload, { immediate: true })
</script>

<style scoped>
.hm-bar {
  display: flex; justify-content: space-between; align-items: center;
  margin-bottom: 14px; font-size: 13px;
}
.hm-loading { padding: 40px 0; text-align: center; }

.hm-grid {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(178px, 1fr));
  gap: 10px; margin-bottom: 18px;
}
.hm-card {
  background: var(--panel-2); border: 1px solid var(--line); border-radius: 8px;
  padding: 11px 13px; cursor: pointer; transition: all .16s;
}
.hm-card:hover { border-color: #4a5578; transform: translateY(-1px); }
.hm-card.active { border-color: #6b7dff; box-shadow: 0 0 0 1px #6b7dff inset; }
.hm-card-head { display: flex; justify-content: space-between; align-items: baseline; }
.hm-name { font-weight: 600; font-size: 14px; }
.hm-cnt { font-size: 11px; color: var(--txt-dim); }
.hm-net { font-size: 20px; font-weight: 700; line-height: 1.5; margin: 2px 0 1px; }
.hm-unit { font-size: 11px; font-weight: 400; margin-left: 2px; }
.hm-sub { font-size: 11.5px; }
.hm-dept { font-size: 11px; margin-top: 3px; }

.hm-sec-title { font-size: 13px; margin-bottom: 9px; display: flex; align-items: baseline; }
.hm-depts {
  font-size: 11.5px; margin-left: 10px; max-width: 60%;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.hm-detail { margin-bottom: 20px; }
.hm-seats { margin-top: 4px; }

/* 股票席位净额排行 */
.hm-rank { margin: 4px 0 20px; }
.hm-rank-sub { font-weight: 400; font-size: 11.5px; margin-left: 10px; }
.hm-rank-list { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.hm-rank-row {
  padding: 9px 12px 8px; background: var(--panel-2);
  border-bottom: 1px solid var(--line);
}
.hm-rank-row:last-child { border-bottom: none; }
.hm-rank-row:hover { background: #222a3a; }
.hm-rank-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hm-rank-no {
  display: inline-block; width: 22px; text-align: center; font-size: 12px;
  color: var(--txt-dim); font-variant-numeric: tabular-nums;
}
.hm-rank-name { font-weight: 600; font-size: 14px; }
.hm-rank-code { font-size: 11px; }
.hm-rank-net { font-size: 16px; font-weight: 700; min-width: 96px; margin-left: 6px; }
.hm-rank-own { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.hm-kind {
  display: inline-block; font-size: 11px; padding: 1px 6px; border-radius: 4px;
  background: #1a2535; color: #8fb8e6; border: 1px solid #29405c;
}
.hm-nokind { font-size: 11px; }
.hm-cat {
  display: inline-block; font-size: 10.5px; padding: 0 5px; border-radius: 3px;
  line-height: 16px; border: 1px solid transparent;
}
.hm-cat-cb { background: #2c2413; color: #e0b25e; border-color: #4a3a1c; }
.hm-cat-bj { background: #241a33; color: #b18cf0; border-color: #3d2c57; }
.hm-rank-cnt { font-size: 11px; margin-left: auto; }
.hm-rank-seats {
  margin-top: 5px; padding-left: 30px; font-size: 11.5px;
  color: #96a0b5; line-height: 1.7;
}
.hm-seat-sep { color: var(--txt-dim); }
.hm-seat { white-space: nowrap; }
.hm-seat-net { margin-left: 2px; font-size: 11px; }
.hm-stock { color: #8f9dff; }
.hm-stock:hover { text-decoration: underline; }

.hm-tag {
  display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 4px;
  background: #3a2a10; color: var(--gold); border: 1px solid #5a4118;
}
</style>