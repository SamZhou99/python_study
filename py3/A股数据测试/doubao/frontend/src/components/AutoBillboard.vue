<template>
  <div class="auto-wrap">
    <div class="auto-bar">
      <span class="ab-dot" :class="dotClass"></span>
      <span class="ab-name">龙虎榜自动抓取</span>
      <span v-if="st.enabled" class="ab-time">每天 {{ st.run_time }}</span>
      <span v-else class="dim" style="font-size:12px">已关闭</span>
      <span class="ab-status">{{ statusText }}</span>
      <span style="flex:1"></span>
      <a-button size="small" :loading="running" :disabled="!scanDate" @click="run">
        立即抓取
      </a-button>
      <a-button size="small" type="text" @click="cfgOpen = !cfgOpen">设置</a-button>
    </div>

    <div class="ab-tip" v-if="tip">{{ tip }}</div>

    <div class="ab-cfg" v-if="cfgOpen">
      <a-switch v-model:checked="form.enabled" size="small" />
      <span class="dim">每天</span>
      <a-input v-model:value="form.run_time" size="small" style="width:66px" placeholder="18:30" />
      <span class="dim">起抓，拿不到就每</span>
      <a-input v-model:value="form.retry_min" size="small" style="width:52px" placeholder="20" />
      <span class="dim">分钟重试，到</span>
      <a-input v-model:value="form.deadline" size="small" style="width:66px" placeholder="23:30" />
      <span class="dim">放弃</span>
      <a-button size="small" type="primary" :loading="saving" @click="save">保存</a-button>
      <span class="dim" style="font-size:11.5px">
        只在工作日生效。抓取结果会并入当天已有的选股批次，刷新页面即可看到。
      </span>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { message } from 'ant-design-vue'
import { api, boardTip } from '../api'

const props = defineProps({
  scanDate: { type: String, default: '' },
  bbCount: { type: Number, default: 0 },
})
const emit = defineEmits(['refresh'])

const st = ref({ enabled: true, run_time: '18:30', retry_min: 20, deadline: '23:30', next_run: '' })
const running = ref(false)
const saving = ref(false)
const cfgOpen = ref(false)
const form = ref({ enabled: true, run_time: '18:30', retry_min: '20', deadline: '23:30' })
const tick = ref(0)

let clock = null

async function load() {
  try {
    st.value = await api.scheduler()
    form.value = {
      enabled: st.value.enabled,
      run_time: st.value.run_time,
      retry_min: String(st.value.retry_min),
      deadline: st.value.deadline,
    }
  } catch (e) { /* 后端没起来就别吵 */ }
}

const dotClass = computed(() => {
  if (running.value) return 'busy'
  if (st.value.last_status === 'ok') return 'ok'
  if (st.value.last_status === 'error') return 'err'
  return 'idle'
})

const statusText = computed(() => {
  void tick.value
  const s = st.value
  if (running.value) return '· 正在抓取…'
  if (s.last_status === 'ok') return `· 上次 ${shortTime(s.last_run)} 成功：${s.last_msg}`
  if (s.last_status === 'empty') return `· 上次 ${shortTime(s.last_run)} 未取到：${s.last_msg}`
  if (s.last_status === 'error') return `· 上次 ${shortTime(s.last_run)} 出错：${s.last_msg}`
  if (!s.enabled) return ''
  return s.next_run ? `· 下次 ${s.next_run}` : ''
})

const tip = computed(() => {
  void tick.value
  return boardTip(st.value, props.scanDate, props.bbCount)
})

function shortTime(v) {
  if (!v) return ''
  return v.slice(5, 16)
}

async function run() {
  running.value = true
  try {
    const r = await api.runScheduler(props.scanDate, false)
    if (r.ok) {
      message.success(r.msg || '已抓取')
      emit('refresh')
    } else {
      message.warning(r.msg || '没拿到数据')
    }
    await load()
  } catch (e) {
    message.error(e?.response?.data?.detail || e.message || '抓取失败')
  } finally {
    running.value = false
  }
}

async function save() {
  saving.value = true
  try {
    st.value = await api.saveScheduler({
      enabled: form.value.enabled,
      run_time: form.value.run_time,
      retry_min: Number(form.value.retry_min) || 20,
      deadline: form.value.deadline,
    })
    message.success('已保存，立即生效')
    cfgOpen.value = false
  } catch (e) {
    message.error('保存失败：' + (e?.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

watch(() => props.scanDate, () => { load() })

onMounted(() => {
  load()
  clock = setInterval(async () => {
    tick.value++
    if (tick.value % 12 === 0) await load()   // 每分钟对一次服务端状态
  }, 5000)
})
onUnmounted(() => clearInterval(clock))

defineExpose({ reload: load })
</script>

<style scoped>
.auto-wrap { margin-bottom: 14px; }
.auto-bar {
  display: flex; align-items: center; gap: 9px;
  background: #161b26; border: 1px solid #262d3d; border-radius: 8px;
  padding: 7px 12px;
}
.ab-dot { width: 7px; height: 7px; border-radius: 50%; background: #6b7688; flex: none; }
.ab-dot.ok { background: #16c784; }
.ab-dot.busy { background: #d4a017; box-shadow: 0 0 0 3px rgba(212, 160, 23, .18); }
.ab-dot.err { background: #f5425d; }
.ab-name { font-size: 13px; font-weight: 600; }
.ab-time {
  font-size: 12px; color: #8f9dff; background: rgba(107, 125, 255, .12);
  border: 1px solid rgba(107, 125, 255, .3); border-radius: 4px; padding: 1px 7px;
}
.ab-status { font-size: 12px; color: #7d8798; }

.ab-tip {
  margin-top: 8px; font-size: 12.5px; line-height: 1.7; color: #d4a017;
  background: rgba(212, 160, 23, .08); border: 1px solid rgba(212, 160, 23, .25);
  border-radius: 7px; padding: 8px 12px;
}

.ab-cfg {
  margin-top: 8px; display: flex; align-items: center; gap: 7px; flex-wrap: wrap;
  background: #141924; border: 1px solid #262d3d; border-radius: 7px; padding: 9px 12px;
  font-size: 12.5px;
}
</style>