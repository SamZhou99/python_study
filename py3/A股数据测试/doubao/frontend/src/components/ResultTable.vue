<template>
  <a-table
    :columns="columns"
    :data-source="rows"
    :pagination="{ pageSize: 20, showSizeChanger: true, pageSizeOptions: ['20','50','100'], showTotal: t => `共 ${t} 只` }"
    row-key="code"
    size="middle"
    :scroll="{ x: 1026 }"
  >
    <template #bodyCell="{ column, record }">
      <template v-if="column.key === 'name'">
        <div class="stock-link" title="点击看日线蜡烛图" @click="emit('kline', record)">
          <div style="font-weight:600">{{ record.name }}</div>
          <div class="dim" style="font-size:11px">{{ record.code }}</div>
        </div>
      </template>

      <template v-else-if="column.key === 'chg'">
        <span class="up num">{{ record.chg?.toFixed(2) }}%</span>
      </template>

      <template v-else-if="column.key === 'lbc'">
        <span class="lb" :class="'lb' + Math.min(record.lbc || 1, 5)">{{ record.lbc }}板</span>
      </template>

      <template v-else-if="column.key === 'auc'">
        <span v-if="record.auction_turnover === null || record.auction_turnover === undefined" class="dim">-</span>
        <template v-else>
          <span class="num">{{ record.auction_turnover.toFixed(3) }}%</span>
          <div v-if="record.auction_src === 'sina_5m'" class="dim" style="font-size:10px">近似</div>
        </template>
      </template>

      <template v-else-if="column.key === 'seal'">
        <div class="num">{{ money(record.seal_amt) }}</div>
        <div class="dim" style="font-size:11px">占流通 {{ record.seal_ratio?.toFixed(2) }}%</div>
      </template>

      <template v-else-if="column.key === 'main'">
        <span class="num" :class="record.main_net > 0 ? 'up' : record.main_net < 0 ? 'down' : 'dim'">
          {{ money(record.main_net) }}
        </span>
        <div class="dim" style="font-size:11px" v-if="record.main_pct !== null && record.main_pct !== undefined">
          {{ record.main_pct }}%
        </div>
      </template>

      <template v-else-if="column.key === 'bb'">
        <span v-if="record.bb_net === null || record.bb_net === undefined" class="dim">-</span>
        <span v-else class="num" :class="record.bb_net > 0 ? 'up' : 'down'">
          {{ money(record.bb_net) }}
        </span>
      </template>

      <template v-else-if="column.key === 'cap'">
        <span class="num">{{ cap(record.float_cap) }}亿</span>
      </template>

      <template v-else-if="column.key === 'score'">
        <div class="num" style="font-size:17px;font-weight:700;line-height:1.15"
             :style="{ color: tierColor[record.tier] }">{{ record.score }}</div>
        <div style="font-size:11px" :style="{ color: tierColor[record.tier] }">{{ record.tier }}</div>
      </template>
    </template>

    <template #expandedRowRender="{ record }">
      <div style="display:grid;grid-template-columns:300px 1fr;gap:26px;padding:6px 0 10px 12px">
        <div>
          <div class="dim" style="font-size:12px;margin-bottom:10px">
            评分明细 · 合计 <b style="color:#f0a020">{{ record.score }}</b>
          </div>
          <div class="bars">
            <div class="bar-row" v-for="d in dims" :key="d.name">
              <span class="dim">{{ d.name }}</span>
              <div class="bar-track">
                <div class="bar-fill" :style="{ width: ((record.detail?.[d.name] || 0) / d.max * 100) + '%' }"></div>
              </div>
              <span class="num">{{ record.detail?.[d.name] || 0 }}/{{ d.max }}</span>
            </div>
          </div>
        </div>
        <div style="font-size:12.5px;line-height:2.1">
          <div><span class="dim">首封时间　</span>{{ record.first_seal }}　
               <span class="dim">炸板</span> {{ record.broken_times }} 次　
               <span class="dim">量比</span> {{ record.vol_ratio }}</div>
          <div><span class="dim">竞价涨幅　</span>
               <span v-if="record.open_gain === null || record.open_gain === undefined" class="dim">-</span>
               <span v-else :class="record.open_gain > 0 ? 'up' : 'down'">{{ record.open_gain.toFixed(2) }}%</span>　
               <span class="dim">竞价额占比</span>
               <template v-if="record.auction_share === null || record.auction_share === undefined">-</template>
               <template v-else>{{ record.auction_share.toFixed(2) }}%</template>　
               <span class="dim">委差</span> {{ record.bid_ask_diff }}</div>
          <div v-if="record.auction_src"><span class="dim">竞价数据源　</span>
               {{ record.auction_src === 'em_hist' ? '东财分时回溯（精确）'
                  : record.auction_src === 'sina_5m' ? '新浪 5 分钟 K 线（近似，含开盘前 5 分钟）'
                  : '实时分时' }}</div>
          <div><span class="dim">当日换手　</span>{{ record.turnover?.toFixed(2) }}%　
               <span class="dim">总市值</span> {{ cap(record.total_cap) }}亿　
               <span class="dim">三日涨停</span> {{ record.zt_count }} 次</div>
          <div><span class="dim">所属行业　</span>{{ record.industry || '-' }}</div>
          <div v-if="record.bb_reason"><span class="dim">上榜原因　</span>{{ record.bb_reason }}</div>
        </div>
      </div>
    </template>
  </a-table>
</template>

<script setup>
import { money, cap, tierColor } from '../api'

defineProps({ rows: { type: Array, default: () => [] } })
const emit = defineEmits(['kline'])

const dims = [
  { name: '连板', max: 22 },
  { name: '封单', max: 20 },
  { name: '首封', max: 10 },
  { name: '封板质量', max: 8 },
  { name: '换手', max: 8 },
  { name: '市值', max: 10 },
  { name: '龙虎榜', max: 6 },
  { name: '主力', max: 10 },
  { name: '题材', max: 10 },
]

const columns = [
  { title: '股票', key: 'name', width: 112, fixed: 'left' },
  { title: '涨幅', key: 'chg', width: 78, sorter: (a, b) => a.chg - b.chg },
  { title: '连板', key: 'lbc', width: 72, sorter: (a, b) => a.lbc - b.lbc },
  { title: '竞价换手', key: 'auc', width: 96, sorter: (a, b) => a.auction_turnover - b.auction_turnover },
  { title: '封单', key: 'seal', width: 112, sorter: (a, b) => a.seal_amt - b.seal_amt },
  { title: '主力净额', key: 'main', width: 104, sorter: (a, b) => (a.main_net || 0) - (b.main_net || 0) },
  { title: '龙虎榜', key: 'bb', width: 92, sorter: (a, b) => (a.bb_net || 0) - (b.bb_net || 0) },
  { title: '流通市值', key: 'cap', width: 96, sorter: (a, b) => a.float_cap - b.float_cap },
  { title: '首封', dataIndex: 'first_seal', width: 86, sorter: (a, b) => String(a.first_seal).localeCompare(String(b.first_seal)) },
  { title: '行业', dataIndex: 'industry', width: 100, ellipsis: true },
  { title: '妖股分', key: 'score', width: 78, sorter: (a, b) => a.score - b.score,
    defaultSortOrder: 'descend' },
]
</script>