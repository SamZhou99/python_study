<template>
  <div class="panel" style="margin-top:16px">
    <div class="metrics">
      <div class="metric">
        <div class="k">入选标的</div>
        <div class="v">{{ stats.count }}</div>
      </div>
      <div class="metric">
        <div class="k">最高分</div>
        <div class="v" style="color:#f0a020">{{ stats.max_score }}</div>
      </div>
      <div class="metric">
        <div class="k">平均分</div>
        <div class="v">{{ stats.avg_score }}</div>
      </div>
      <div class="metric">
        <div class="k">连板股（≥2板）</div>
        <div class="v">{{ stats.lianban_count }}</div>
      </div>
      <div class="metric">
        <div class="k">主力净流入</div>
        <div class="v">{{ stats.inflow_count }}</div>
      </div>
    </div>

    <div style="display:flex;gap:10px;margin-top:16px;flex-wrap:wrap;align-items:center">
      <span class="dim" style="font-size:12px">妖股分档</span>
      <span v-for="t in stats.tiers" :key="t.tier"
            class="chip"
            :style="{ color: tierColor[t.tier], borderColor: tierColor[t.tier] + '55', background: tierColor[t.tier] + '1a' }">
        {{ t.tier }} <b>{{ t.n }}</b>
      </span>
    </div>

    <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;align-items:center">
      <span class="dim" style="font-size:12px">题材热度</span>
      <span v-for="i in stats.industries" :key="i.industry" class="chip">
        {{ i.industry }} <b>{{ i.n }}</b>
      </span>
    </div>
  </div>
</template>

<script setup>
import { tierColor } from '../api'
defineProps({ stats: Object })
</script>