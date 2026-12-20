<template>
  <div>
    <div class="dim" style="font-size:12px;margin-bottom:12px">
      当日龙虎榜全量 {{ rows.length }} 只，其中 <span style="color:#f0a020">{{ inResult }}</span> 只同时进入选股结果。
    </div>
    <a-table
      :columns="columns"
      :data-source="rows"
      :pagination="{ pageSize: 15, showTotal: t => `共 ${t} 只` }"
      row-key="code"
      size="small"
      :scroll="{ x: 900 }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'name'">
          <span class="stock-link" title="点击看日线蜡烛图" @click="emit('kline', record)">
            <span style="font-weight:600">{{ record.name }}</span>
            <span class="dim" style="font-size:11px;margin-left:6px">{{ record.code }}</span>
          </span>
          <a-tag v-if="record.in_result" color="orange" style="margin-left:6px;font-size:10px">入选</a-tag>
        </template>
        <template v-else-if="column.key === 'net'">
          <span class="num" :class="record.net > 0 ? 'up' : 'down'" style="font-weight:600">
            {{ money(record.net) }}
          </span>
        </template>
        <template v-else-if="column.key === 'buy'">
          <span class="num">{{ money(record.buy) }}</span>
        </template>
        <template v-else-if="column.key === 'sell'">
          <span class="num">{{ money(record.sell) }}</span>
        </template>
        <template v-else-if="column.key === 'reason'">
          <span class="dim" style="font-size:11.5px">{{ record.reasons || '-' }}</span>
        </template>
      </template>
    </a-table>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { money } from '../api'

const props = defineProps({ rows: { type: Array, default: () => [] } })
const emit = defineEmits(['kline'])

const inResult = computed(() => props.rows.filter(r => r.in_result).length)

const columns = [
  { title: '股票', key: 'name', width: 190 },
  { title: '净额', key: 'net', width: 110, sorter: (a, b) => a.net - b.net, defaultSortOrder: 'descend' },
  { title: '买入额', key: 'buy', width: 110, sorter: (a, b) => a.buy - b.buy },
  { title: '卖出额', key: 'sell', width: 110, sorter: (a, b) => a.sell - b.sell },
  { title: '成交额', dataIndex: 'deal', width: 110,
    customRender: ({ text }) => money(text) },
  { title: '上榜原因', key: 'reason' },
]
</script>