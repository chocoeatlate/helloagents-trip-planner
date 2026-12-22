<template>
  <div class="journey-fields">
    <div class="grid">
      <label>抵达时间（必填）<input type="time" v-model="j.arrival_time" required /></label>
      <label
        >抵达枢纽（选填）<a-input v-model:value="j.arrival_place" placeholder="如上海虹桥站" allow-clear
      /></label>
      <label>离开时间（必填）<input type="time" v-model="j.departure_time" required /></label>
      <label
        >离开枢纽（选填）<a-input
          v-model:value="j.departure_place"
          placeholder="如上海浦东国际机场 T2"
          allow-clear
      /></label>
    </div>
    <p class="hint">
      按北京时间填写。抵达指到站或落地，离开指发车或起飞。填写车站、机场或客运码头后安排接驳，并估算进出站、安检或值机时间，具体以运营方要求为准。未填的一端只限定行程时间，不安排接驳。
    </p>
    <p class="hint" v-if="j.no_stay">同日游，不安排住宿。</p>
    <p class="hint" v-else>过夜行程会根据景点分布和预算推荐酒店。</p>
  </div>
</template>
<script setup lang="ts">
import { watch } from 'vue'
import type { JourneyInput, TripFormData } from '@/types'
const props = defineProps<{ form: TripFormData }>()
const j = defineModel<JourneyInput>({ required: true })
watch(
  () => [props.form.start_date, props.form.end_date],
  ([start, end]) => {
    j.value.no_stay = !!start && start === end
  },
  { immediate: true },
)
watch(
  () => j.value.no_stay,
  (on) => {
    if (!on) {
      j.value.guests = j.value.people
      j.value.rooms = Math.ceil(j.value.people / 2)
    }
  },
)
</script>
<style scoped>
.journey-fields {
  margin-top: 16px;
  color: #213c59;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
  gap: 14px 18px;
  margin: 16px 0;
}
.grid label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-weight: 500;
}
.grid :deep(.ant-input-number),
.grid :deep(.ant-select) {
  width: 100%;
}
.grid input[type='time'] {
  border: 1px solid #d9d9d9;
  background: white;
  border-radius: 6px;
  min-height: 32px;
  padding: 3px 8px;
  font: inherit;
  color: inherit;
  min-width: 0;
}
.hint {
  font-size: 13px;
  line-height: 1.7;
  color: #586c82;
  margin: 8px 0 14px;
}
</style>
