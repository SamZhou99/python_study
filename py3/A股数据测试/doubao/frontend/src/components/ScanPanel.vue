<template>
  <div class="panel">
    <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end">
      <div>
        <div class="dim" style="font-size:12px;margin-bottom:6px">选股日（留空=实时）</div>
        <a-input
          v-model:value="form.date"
          placeholder="留空=实时"
          style="width:140px"
          :maxlength="8"
          allow-clear
        />
      </div>
      <div>
        <div class="dim" style="font-size:12px;margin-bottom:6px">涨幅 &gt;</div>
        <a-input-number v-model:value="form.min_chg" :min="0" :max="30" :step="0.5" style="width:92px" addon-after="%" />
      </div>
      <div>
        <div class="dim" style="font-size:12px;margin-bottom:6px">流通市值 &lt;</div>
        <a-input-number v-model:value="form.max_cap" :min="10" :max="5000" :step="50" style="width:104px" addon-after="亿" />
      </div>
      <div>
        <div class="dim" style="font-size:12px;margin-bottom:6px">竞价换手分位</div>
        <a-input-number v-model:value="form.bid_pct" :min="1" :max="99" :step="5" style="width:96px" addon-after="%" />
      </div>
      <div>
        <div class="dim" style="font-size:12px;margin-bottom:6px">或绝对阈值</div>
        <a-input-number v-model:value="form.bid_abs" :min="0" :max="50" :step="0.1" style="width:96px" addon-after="%" />
      </div>
      <div style="padding-bottom:6px">
        <a-checkbox v-model:checked="form.bid_pressure">竞价委卖&gt;委买</a-checkbox>
      </div>
      <div style="margin-left:auto">
        <a-button type="primary" size="large" :loading="scanning" @click="submit">
          {{ scanning ? '选股中…' : '开始选股' }}
        </a-button>
      </div>
    </div>

    <!-- 进度 -->
    <div v-if="scanning && scan" style="margin-top:18px">
      <a-progress
        :percent="scan.progress || 0"
        :status="scan.status === 'failed' ? 'exception' : 'active'"
        :stroke-color="{ '0%': '#6b7dff', '100%': '#8f6bff' }"
      />
      <div class="dim" style="font-size:12px;margin-top:2px">{{ scan.stage }}</div>
    </div>

    <!-- 完成信息 -->
    <div v-else-if="scan && scan.status === 'done'" style="margin-top:14px;font-size:12px" class="dim">
      窗口 {{ scan.window_days }} ｜ 涨停并集 {{ scan.pool_count }} 只 ｜
      条件过滤后 {{ scan.cand_count }} 只 ｜ 最终入选
      <span style="color:#f0a020;font-weight:600">{{ scan.final_count }}</span> 只 ｜
      龙虎榜 {{ scan.bb_count }} 只
    </div>
    <div v-else-if="scan && scan.status === 'failed'" style="margin-top:14px;color:#f5425d;font-size:12px">
      {{ scan.message }}
    </div>

    <div v-if="form.date && form.date.length === 8" style="margin-top:10px;font-size:11px;color:#e8a33d">
      历史回看模式 {{ form.date }}：行情用当日日线回补，竞价回溯分时（超 5 个交易日只能用 5 分钟 K 线近似），资金流接口只有当日数据、该维度按中性计分。
    </div>

    <div v-if="form.bid_pct <= 35 && !form.bid_abs" style="margin-top:10px;font-size:11px;color:#8b93a7">
      提示：29.25% 分位意味着只剔除最差的三成候选，实战筛选力偏弱。想要更严格的池子，把分位调到 70 以上，或直接填绝对阈值。
    </div>
  </div>
</template>

<script setup>
import { reactive, watch, ref } from 'vue'

const props = defineProps({
  scanning: Boolean,
  scan: Object,
  defaults: Object,
})
const emit = defineEmits(['start'])

const form = reactive({
  date: '',
  min_chg: 5,
  max_cap: 300,
  bid_pct: 29.25,
  bid_abs: 0,
  bid_pressure: true,
})

const inited = ref(false)
watch(() => props.defaults, (d) => {
  if (d && !inited.value) {
    Object.assign(form, {
      date: d.date || '',
      min_chg: d.min_chg ?? 5,
      max_cap: d.max_cap ?? 300,
      bid_pct: d.bid_pct ?? 29.25,
      bid_abs: d.bid_abs ?? 0,
      bid_pressure: d.bid_pressure ?? true,
    })
    inited.value = true
  }
}, { immediate: true, deep: true })

function submit() {
  emit('start', { ...form })
}
</script>