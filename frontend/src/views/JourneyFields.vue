<template>
  <div class="journey-fields">
    <div class="grid">
      <label>抵达时间（必填）<input type="time" v-model="j.arrival_time" required /></label>
      <label
        >抵达枢纽（选填）<a-input
          v-model:value="j.arrival_place"
          @update:value="j.arrival_id = ''"
          placeholder="如上海虹桥站"
          allow-clear
      /></label>
      <label>离开时间（必填）<input type="time" v-model="j.departure_time" required /></label>
      <label
        >离开枢纽（选填）<a-input
          v-model:value="j.departure_place"
          @update:value="j.departure_id = ''"
          placeholder="如上海浦东国际机场 T2"
          allow-clear
      /></label>
    </div>
    <div v-if="pending" ref="choices" class="choices" role="group" aria-label="确认枢纽">
      <strong>请选择{{ pending.field === 'arrival' ? '抵达' : '离开' }}枢纽，或补充地点后重新规划</strong>
      <button v-for="item in pending.options" :key="item.id" type="button" @click="selectHub(item)">
        {{ item.name }} · {{ item.category }}<small v-if="item.address">{{ item.address }}</small>
      </button>
    </div>
    <p class="hint">
      按北京时间填写。抵达指到站或落地，离开指发车或起飞。填写车站、机场或客运码头后安排接驳，并估算进出站、安检或值机时间，具体以运营方要求为准。未填的一端只限定行程时间，不安排接驳。
    </p>
    <p class="hint" v-if="j.no_stay">同日游不安排住宿，出站后直接衔接游览或用餐。</p>
    <p class="hint" v-else>过夜行程按景点分布、接驳和预算推荐酒店，抵达后先到酒店。</p>
    <template v-if="hotel?.poi_id && !j.no_stay">
      <a-checkbox :checked="!!j.policy" @change="togglePolicy($event.target.checked)">
        已向「{{ hotel.name }}」确认以下信息，重排时沿用这家酒店
      </a-checkbox>
      <div v-if="j.policy" class="policy">
        <div class="grid">
          <label>确认的最早入住时间（选填）<input type="time" v-model="j.policy.checkin" /></label>
          <label>确认的最晚退房时间（选填）<input type="time" v-model="j.policy.checkout" /></label>
        </div>
        <a-checkbox v-model:checked="j.policy.before_checkin">入住前可寄存行李</a-checkbox>
        <a-checkbox v-model:checked="j.policy.after_checkout">退房后可寄存，离开前回酒店取件</a-checkbox>
        <p class="hint">仅填写已确认的信息。留空按预计时间安排，未勾选寄存时退房后随身携带行李。</p>
      </div>
    </template>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import type { Hotel, HubPrompt, JourneyInput, TripFormData } from '@/types'
const props = defineProps<{ form: TripFormData; hub?: HubPrompt; hotel?: Hotel }>()
const emit = defineEmits<{ resolved: [] }>()
const j = defineModel<JourneyInput>({ required: true })
const choices = ref<HTMLElement>()
const pending = computed(() => {
  const h = props.hub
  if (!h || (h.field === 'arrival' ? j.value.arrival_id : j.value.departure_id)) return
  const name = h.field === 'arrival' ? j.value.arrival_place : j.value.departure_place
  return name.trim() === h.query ? h : undefined
})
watch(pending, async (h) => {
  if (h) {
    await nextTick()
    choices.value?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }
})
function selectHub(item: HubPrompt['options'][number]) {
  if (pending.value?.field === 'arrival') {
    j.value.arrival_place = item.name
    j.value.arrival_id = item.id
  } else {
    j.value.departure_place = item.name
    j.value.departure_id = item.id
  }
  emit('resolved')
}
function togglePolicy(enabled: boolean) {
  const hotel_id = props.hotel?.poi_id
  j.value.policy = enabled && hotel_id ? { hotel_id, before_checkin: false, after_checkout: false } : null
}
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
    if (on) j.value.policy = null
    if (!on) {
      j.value.guests = j.value.people
      j.value.rooms = Math.ceil(j.value.people / 2)
    }
  },
)
</script>
<style scoped>
.choices,
.policy {
  margin: 12px 0;
  padding: 14px;
  background: #f2f7fc;
  border-radius: 10px;
}
.choices button {
  display: block;
  margin-top: 8px;
  cursor: pointer;
  width: 100%;
  text-align: left;
  border-radius: 6px;
  border: 1px solid #bcd2e7;
  padding: 8px 12px;
  color: #164779;
  background: white;
}
.choices button:hover {
  border-color: #1677ff;
}
.choices small {
  display: block;
  color: #526580;
}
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
