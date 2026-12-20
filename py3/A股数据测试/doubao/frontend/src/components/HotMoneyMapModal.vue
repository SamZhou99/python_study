<template>
  <a-modal
    :open="open"
    title="游资席位映射"
    :footer="null"
    :width="820"
    wrap-class-name="hmmap-wrap"
    @cancel="close"
    @after-open-change="onOpenChange"
  >
    <div class="hmmap-tip">
      一行 = 一个「游资 → 营业部」规则。匹配方式：营业部全称里<b>同时</b>包含券商关键词和营业部关键词。
      券商可写多个用逗号分隔（如「国泰海通,国泰君安」，两家合并后旧名仍在部分数据里出现）。
    </div>

    <div class="hmmap-add">
      <a-input v-model:value="form.name" placeholder="游资名，如 章盟主" style="width:150px" size="small" />
      <a-input v-model:value="form.brokers" placeholder="券商关键词 国泰海通,国泰君安" style="width:230px" size="small" />
      <a-input v-model:value="form.depts" placeholder="营业部关键词 长宁区江苏路" style="width:230px" size="small" />
      <a-button type="primary" size="small" :loading="saving" @click="add">添加</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-table
        :columns="cols"
        :data-source="rows"
        row-key="id"
        size="small"
        :pagination="false"
        :scroll="{ y: 420 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'name'">
            <span style="font-weight:600">{{ record.name }}</span>
          </template>
          <template v-else-if="column.key === 'brokers'">
            <span class="dim">{{ record.brokers }}</span>
          </template>
          <template v-else-if="column.key === 'depts'">
            <span class="dim">{{ record.depts }}</span>
          </template>
          <template v-else-if="column.key === 'op'">
            <a-popconfirm title="删除这条映射？" ok-text="删除" cancel-text="取消" @confirm="del(record)">
              <a class="down" style="font-size:12px">删除</a>
            </a-popconfirm>
          </template>
        </template>
      </a-table>
    </a-spin>

    <div class="hmmap-foot dim">
      <span>
        共 {{ rows.length }} 条规则。改完立即影响下一次抓取；想让已入库的批次也按新规则算，点右边重算（不用重跑选股）。
      </span>
      <a-button size="small" :loading="recalcing" @click="recalc">重算已入库批次</a-button>
    </div>
  </a-modal>
</template>

<script setup>
import { ref, reactive, watch } from 'vue'
import { message } from 'ant-design-vue'
import { api } from '../api'

const props = defineProps({ open: { type: Boolean, default: false } })
const emit = defineEmits(['update:open', 'saved'])

const rows = ref([])
const loading = ref(false)
const saving = ref(false)
const recalcing = ref(false)
const form = reactive({ name: '', brokers: '', depts: '' })

const cols = [
  { title: '游资', key: 'name', width: 120 },
  { title: '券商关键词', key: 'brokers', width: 230 },
  { title: '营业部关键词', key: 'depts', width: 280 },
  { title: '操作', key: 'op', width: 70 },
]

function close() {
  emit('update:open', false)
}

async function load() {
  loading.value = true
  try {
    rows.value = await api.hotMoneyMap()
  } catch (e) {
    message.error('读取映射失败')
  } finally {
    loading.value = false
  }
}

async function add() {
  if (!form.name.trim() || !form.brokers.trim() || !form.depts.trim()) {
    message.warning('游资名、券商关键词、营业部关键词都要填')
    return
  }
  saving.value = true
  try {
    await api.addHotMoney({ ...form })
    form.name = ''
    form.brokers = ''
    form.depts = ''
    await load()
    emit('saved')
    message.success('已添加')
  } catch (e) {
    message.error('添加失败')
  } finally {
    saving.value = false
  }
}

async function del(record) {
  try {
    await api.delHotMoney(record.id)
    await load()
    emit('saved')
    message.success('已删除')
  } catch (e) {
    message.error('删除失败')
  }
}

async function recalc() {
  recalcing.value = true
  try {
    const r = await api.recalcHotMoney()
    emit('saved')
    message.success(`已重算 ${r.count} 个批次`)
  } catch (e) {
    message.error(e?.response?.data?.detail || '重算失败')
  } finally {
    recalcing.value = false
  }
}

function onOpenChange(v) {
  if (v) load()
}

watch(() => props.open, (v) => { if (v) load() })
</script>

<style scoped>
.hmmap-tip {
  font-size: 12px; color: var(--txt-dim); line-height: 1.8;
  background: #1a2130; border-left: 2px solid #6b7dff;
  padding: 9px 12px; border-radius: 4px; margin-bottom: 14px;
}
.hmmap-add {
  display: flex; gap: 8px; align-items: center; margin-bottom: 12px;
}
.hmmap-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 16px;
  font-size: 12px; margin-top: 10px;
}
</style>