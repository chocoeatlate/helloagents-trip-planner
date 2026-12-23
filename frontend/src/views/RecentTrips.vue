<template>
  <details class="recent">
    <summary>最近行程 · {{ trips.length }}</summary>
    <p>当前标签页最多保存 8 份行程，刷新后仍可查看，关闭标签页后清空。</p>
    <div v-for="row in trips" :key="row.id" class="saved">
      <div>
        <strong>{{ row.plan.city }}</strong>　{{ row.plan.start_date }} 至 {{ row.plan.end_date }}
        <small>保存于 {{ new Date(row.savedAt).toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' }) }}</small>
      </div>
      <a-space>
        <a-button :disabled="disabled" @click="show(row)">打开</a-button>
        <a-popconfirm title="从历史记录删除这份行程？" ok-text="删除" cancel-text="取消" @confirm="remove(row.id)">
          <a-button danger type="text">删除</a-button>
        </a-popconfirm>
      </a-space>
    </div>
    <p v-if="!trips.length">暂无保存的行程。</p>
  </details>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import { deleteTrip, openTrip, readHistory, type SavedTrip } from '@/history'
defineProps<{ disabled: boolean }>()
const trips = ref(readHistory())
const router = useRouter()
function show(row: SavedTrip) {
  openTrip(row.plan)
  router.push('/result')
}
function remove(id: string) {
  if (!deleteTrip(id)) message.warning('无法删除，请检查浏览器存储设置。')
  trips.value = readHistory()
}
</script>

<style scoped>
.recent {
  border-bottom: 1px solid #dce3f5;
  margin-bottom: 24px;
  padding: 6px 0 16px;
}
summary {
  cursor: pointer;
  color: #4057a7;
  font-size: 16px;
  font-weight: 600;
}
p,
small {
  display: block;
  color: #596981;
  margin: 8px 0 0;
}
.saved {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 14px 0;
}
.saved + .saved {
  border-top: 1px solid #edf0f6;
}
</style>
