<template>
  <div class="journey-fields">
    <div class="grid">
      <label>抵达时间（必填）<input type="time" v-model="j.arrival_time" required /></label>
      <label
        >抵达地点（选填）<a-input
          v-model:value="j.arrival_place"
          placeholder="车站、机场或其他高德地点"
          allow-clear
      /></label>
      <label>离开时间（必填）<input type="time" v-model="j.departure_time" required /></label>
      <label
        >离开地点（选填）<a-input
          v-model:value="j.departure_place"
          placeholder="车站、机场或其他高德地点"
          allow-clear
      /></label>
    </div>
    <p class="hint">
      北京时间。未填地点时，相应时刻视为行程开始或截止，不计算该端接驳。填写火车站或机场时，请使用实际抵达和发车或起飞时间，系统会预留进出站或值机时间。
    </p>
    <div class="switches" v-if="form.start_date && form.start_date === form.end_date">
      <a-checkbox v-model:checked="j.no_stay">同日游，无需住宿</a-checkbox>
    </div>
    <div class="grid">
      <label>同行人数<a-input-number v-model:value="j.people" :min="1" :max="50" :precision="0" /></label>
      <template v-if="!j.no_stay">
        <label
          >住宿人数<a-input-number v-model:value="j.guests" :min="1" :max="j.people" :precision="0"
        /></label>
        <label
          >房间数<a-input-number v-model:value="j.rooms" :min="1" :max="j.guests" :precision="0"
        /></label>
      </template>
      <label
        >其他目的地费用 · 全团（元）<a-input-number v-model:value="j.extras" :min="0" :precision="2"
      /></label>
    </div>
    <section v-if="!j.no_stay">
      <a-checkbox :checked="!!j.stay" @change="toggleStay">已预订酒店</a-checkbox>
      <template v-if="j.stay">
        <div class="grid">
          <label>酒店全名<a-input v-model:value="j.stay.name" placeholder="请包含分店名" /></label>
          <label
            >每间每晚（元）<a-input-number
              v-model:value="j.stay.nightly"
              :min="0"
              :precision="2"
              placeholder="未知留空"
          /></label>
          <label>入住日期<input v-model="j.stay.start" type="date" required /></label>
          <label>退房日期<input v-model="j.stay.end" type="date" required /></label>
          <label>可入住时刻<input v-model="j.stay.checkin" type="time" /></label>
          <label>退房截止时刻<input v-model="j.stay.checkout" type="time" /></label>
        </div>
        <p class="hint">请仅勾选酒店已确认的服务。凌晨到店需预订前一晚。</p>
        <div class="switches">
          <a-checkbox v-model:checked="j.stay.early_storage">入住前寄存</a-checkbox>
          <a-checkbox v-model:checked="j.stay.late_storage">退房后寄存</a-checkbox>
          <a-checkbox v-model:checked="j.stay.night_desk">确认夜间接待</a-checkbox>
        </div>
      </template>
    </section>
  </div>
</template>
<script setup lang="ts">
import { watch } from 'vue'
import type { JourneyInput, TripFormData } from '@/types'
const props = defineProps<{ form: TripFormData }>()
const j = defineModel<JourneyInput>({ required: true })
function toggleStay() {
  j.value.stay = j.value.stay
    ? null
    : {
        name: '',
        start: props.form.start_date,
        end: props.form.end_date,
        checkin: null,
        checkout: null,
        early_storage: false,
        late_storage: false,
        night_desk: false,
      }
}
watch(
  () => [props.form.start_date, props.form.end_date],
  ([start, end]) => {
    if (start && end && start !== end) j.value.no_stay = false
    if (j.value.stay) {
      j.value.stay.start ||= start
      j.value.stay.end ||= end
    }
  },
)
watch(
  () => j.value.people,
  (n, old) => {
    if (j.value.guests === old) j.value.guests = n
  },
)
watch(
  () => j.value.no_stay,
  (on) => {
    if (!on) {
      j.value.rooms ||= 1
      j.value.guests ||= j.value.people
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
.grid input[type='time'],
.grid input[type='date'] {
  border: 1px solid #d9d9d9;
  background: white;
  border-radius: 6px;
  min-height: 32px;
  padding: 3px 8px;
  font: inherit;
  color: inherit;
  min-width: 0;
}
.switches {
  display: flex;
  gap: 10px 18px;
  flex-wrap: wrap;
  margin: 12px 0;
}
.hint {
  font-size: 13px;
  line-height: 1.7;
  color: #586c82;
  margin: 8px 0 14px;
}
section {
  border-top: 1px solid #dbe6f0;
  margin-top: 18px;
  padding-top: 16px;
}
</style>
