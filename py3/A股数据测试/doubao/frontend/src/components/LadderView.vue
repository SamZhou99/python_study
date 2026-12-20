<template>
  <div>
    <div class="dim" style="font-size:12px;margin-bottom:14px">
      按连板高度分组。同一高度的票按妖股分排序，分数越高越接近接力核心。
    </div>
    <div v-for="g in groups" :key="g.lbc" style="margin-bottom:18px">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
        <span class="lb" :class="'lb' + Math.min(g.lbc, 5)" style="font-size:13px;padding:2px 10px">
          {{ g.lbc }} 板
        </span>
        <span class="dim" style="font-size:12px">{{ g.stocks.length }} 只</span>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px">
        <div
          v-for="s in g.stocks"
          :key="s.code"
          class="ladder-card"
          title="点击看日线蜡烛图"
          @click="emit('kline', s)"
        >
          <div class="lk-name">{{ s.name }}</div>
          <div class="dim" style="font-size:11px;margin-top:2px">
            {{ s.code }} · {{ s.industry || '—' }}
          </div>
          <div style="display:flex;justify-content:space-between;margin-top:5px;font-size:11.5px">
            <span class="up num">{{ s.chg?.toFixed(1) }}%</span>
            <span class="num" :style="{ color: tierColor[s.tier] }">{{ s.score }}分</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { tierColor } from '../api'
defineProps({ groups: { type: Array, default: () => [] } })
const emit = defineEmits(['kline'])
</script>

<style scoped>
.ladder-card {
  background: #1d2432; border: 1px solid #262d3d; border-radius: 7px;
  padding: 7px 11px; min-width: 132px; cursor: pointer;
  transition: border-color .15s, transform .15s;
}
.ladder-card:hover {
  border-color: #4a5578; transform: translateY(-1px);
}
.ladder-card:hover .lk-name { color: #8f9dff; text-decoration: underline; }
.lk-name { font-weight: 600; font-size: 13px; transition: color .15s; }
</style>