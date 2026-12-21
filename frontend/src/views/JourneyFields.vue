<template>
  <div class="journey-fields">
    <div class="grid">
      <label>出发城市<a-input v-model:value="j.origin" placeholder="例如 上海" /></label>
      <label>具体出发地点<a-input v-model:value="j.address" placeholder="高德完整地名，自驾必填" /></label>
      <label>跨城交通<a-select v-model:value="j.mode" :options="modes" /></label>
      <label>选择倾向<a-select v-model:value="j.priority" :options="priorities" /></label>
      <label>最早出发时间<input type="time" v-model="j.leave" /></label>
      <label>最晚抵达目的地<input type="datetime-local" v-model="j.latest" /></label>
    </div>
    <p class="hint">北京时间。未填具体地点时，从车站或机场开始。自驾默认 08:00 出发。</p>
    <div class="switches">
      <a-checkbox v-model:checked="j.returning">规划返程</a-checkbox>
      <a-checkbox v-if="j.mode === '智能推荐'" v-model:checked="j.allow_drive">可使用一辆车自驾</a-checkbox>
      <a-checkbox v-model:checked="j.no_stay">目的地一日游 · 无住宿</a-checkbox>
    </div>
    <div v-if="j.returning" class="grid">
      <label>结束日最早发车或起飞<input type="time" v-model="j.back_after" /></label>
      <label>最晚回到出发地<input type="datetime-local" v-model="j.back_by" /></label>
    </div>
    <p class="hint" v-if="j.returning">结束日为返程发车日，跨夜可次日抵达。自驾返程默认 16:00 出发。</p>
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
      <label v-else-if="canDrive"
        >目的地停车点<a-input v-model:value="j.parking" placeholder="高德完整名称"
      /></label>
      <label>其他全团费用（元）<a-input-number v-model:value="j.extras" :min="0" :precision="2" /></label>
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
    <section>
      <strong>直达班次与已有安排</strong>
      <p class="hint">
        可通过 <a href="https://www.12306.cn/" target="_blank" rel="noopener">铁路12306</a> 或对应航司官网（如
        <a href="https://www.csair.com/cn/online/flight_dynamic/" target="_blank" rel="noopener">南航</a
        >）核对后填写。手填信息会锁定，优先于交通偏好。
      </p>
      <div v-for="key in bookingKeys" :key="key" class="booking">
        <a-checkbox :checked="!!j[key]" @change="toggleBooking(key)"
          >{{ key === 'outbound' ? '去程' : '返程' }}已订票或已在官方渠道确认</a-checkbox
        >
        <template v-for="b in j[key] ? [j[key]!] : []" :key="key">
          <div class="grid">
            <label>方式<a-select v-model:value="b.mode" :options="modes.slice(1, 4)" /></label>
            <label>车次或航班号<a-input v-model:value="b.number" /></label>
            <label>出发站或机场<a-input v-model:value="b.origin" placeholder="完整站名或机场名" /></label>
            <label>到达站或机场<a-input v-model:value="b.destination" /></label>
            <label>出发<input type="datetime-local" v-model="b.departure" required /></label>
            <label>抵达<input type="datetime-local" v-model="b.arrival" required /></label>
            <label
              >单人票价（元）<a-input-number
                v-model:value="b.fare"
                :min="0"
                :precision="2"
                placeholder="未知留空"
            /></label>
            <label>席别或舱位<a-input v-model:value="b.seat" /></label>
            <label
              >提前进站或值机（分钟）<a-input-number
                v-model:value="b.advance"
                :min="10"
                :max="480"
                :precision="0"
                :placeholder="b.mode === '飞机' ? '默认 120' : '默认 45'"
            /></label>
            <label
              >出站取行李（分钟）<a-input-number
                v-model:value="b.claim"
                :min="0"
                :max="240"
                :precision="0"
                :placeholder="b.mode === '飞机' ? '默认 40' : '默认 20'"
            /></label>
          </div>
          <div class="switches">
            <a-checkbox v-model:checked="b.booked">已购票</a-checkbox>
            <a-checkbox v-model:checked="b.confirmed">我已核对日期、时刻和直达信息</a-checkbox>
          </div>
        </template>
      </div>
      <template v-if="j.mode !== '自驾' && (!j.outbound || (j.returning && !j.inbound))">
        <div class="grid">
          <template v-if="j.mode !== '飞机'">
            <label>铁路出发站<a-input v-model:value="j.from_station" placeholder="默认按出发城市" /></label>
            <label>铁路到达站<a-input v-model:value="j.to_station" placeholder="默认按目的地" /></label>
          </template>
          <template v-if="['飞机', '智能推荐'].includes(j.mode)">
            <label
              >出发地 IATA 码<a-input v-model:value="j.from_code" :maxlength="3" placeholder="查航班时填写"
            /></label>
            <label>目的地 IATA 码<a-input v-model:value="j.to_code" :maxlength="3" /></label>
          </template>
        </div>
        <a-button @click="search" :loading="busy">按日期查询直达班次</a-button>
        <p class="hint">查询需要后端授权。生成时复查，价格及余位以出票为准。自驾按实际酒店或停车点计算。</p>
        <div v-for="side in sides" :key="side">
          <template v-if="results[side] && !(side === 'out' ? j.outbound : j.inbound)">
            <p>{{ side === 'out' ? '去程' : '返程' }} · {{ results[side]?.checked.replace('T', ' ') }}</p>
            <p v-for="msg in results[side]?.messages" :key="msg" class="note">{{ msg }}</p>
            <a-radio-group
              v-if="results[side]?.services.length"
              v-model:value="j[side === 'out' ? 'out_id' : 'back_id']"
            >
              <a-radio value="">由系统综合比较</a-radio>
              <a-radio v-for="s in results[side]?.services" :key="s.id" :value="s.id" class="choice">
                {{ s.number }} · {{ s.origin }} {{ s.departure.replace('T', ' ') }} → {{ s.destination }}
                {{ s.arrival.replace('T', ' ') }} · {{ s.minutes }} 分钟 · 直达 · {{ s.seat }}
                {{ s.fare == null ? '票价待核实' : '¥' + s.fare }} · {{ s.source }} · {{ s.status }}
              </a-radio>
            </a-radio-group>
          </template>
        </div>
      </template>
      <p class="note" v-if="error">{{ error }}</p>
    </section>
  </div>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { JourneyInput, SearchResults, TripFormData, Direction, Booking } from '@/types'
import { cleanJourney } from '@/journey'
import { transportOptions } from '@/services/api'
const props = defineProps<{ form: TripFormData }>()
const j = defineModel<JourneyInput>({ required: true })
const modes = ['智能推荐', '高铁/动车', '普通火车', '飞机', '自驾'].map((value) => ({ value, label: value }))
const priorities = ['综合推荐', '时间优先', '费用优先', '舒适度优先'].map((value) => ({
  value,
  label: value,
}))
const canDrive = computed(() => j.value.mode === '自驾' || j.value.allow_drive)
type Key = 'outbound' | 'inbound'
const bookingKeys = computed<Key[]>(() => (j.value.returning ? ['outbound', 'inbound'] : ['outbound']))
const sides = computed<Direction[]>(() => (j.value.returning ? ['out', 'back'] : ['out']))
const busy = ref(false)
const results = ref<SearchResults>({})
const error = ref('')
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
function toggleBooking(key: Key) {
  const mode = j.value.mode
  j.value[key] = j.value[key]
    ? null
    : {
        mode: (['智能推荐', '自驾'].includes(mode) ? '高铁/动车' : mode) as Booking['mode'],
        origin: '',
        destination: '',
        number: '',
        departure: '',
        arrival: '',
        seat: '',
        booked: true,
        confirmed: false,
      }
}
for (const key of ['outbound', 'inbound'] as const) {
  watch(
    () => {
      const b = j.value[key]
      return (
        b && [b.mode, b.number, b.origin, b.destination, b.departure, b.arrival, b.fare, b.seat].join('|')
      )
    },
    () => {
      if (j.value[key]) j.value[key]!.confirmed = false
    },
  )
}
let version = 0
watch(
  () => [
    props.form.city,
    props.form.start_date,
    props.form.end_date,
    j.value.origin,
    j.value.people,
    j.value.mode,
    j.value.leave,
    j.value.latest,
    j.value.back_after,
    j.value.back_by,
    j.value.returning,
    j.value.from_code,
    j.value.to_code,
    j.value.from_station,
    j.value.to_station,
    j.value.outbound,
    j.value.inbound,
  ],
  () => {
    version++
    results.value = {}
    error.value = ''
    j.value.out_id = j.value.back_id = ''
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
async function search() {
  const current = ++version
  error.value = ''
  if (!props.form.city || !props.form.start_date || !props.form.end_date || !j.value.origin) {
    error.value = '请先填写出发城市、目的地和日期。'
    return
  }
  busy.value = true
  try {
    const journey = { ...cleanJourney(j.value), out_id: '', back_id: '' }
    const data = await transportOptions({ ...props.form, journey })
    if (current === version) results.value = data
  } catch (e: any) {
    if (current === version) error.value = e.message
  } finally {
    busy.value = false
  }
}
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
.grid input[type='date'],
.grid input[type='datetime-local'] {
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
.hint,
.note {
  font-size: 13px;
  line-height: 1.7;
  color: #586c82;
  margin: 8px 0 14px;
}
.note {
  color: #9a4b0b;
}
section {
  border-top: 1px solid #dbe6f0;
  margin-top: 18px;
  padding-top: 16px;
}
.booking {
  margin: 10px 0;
}
.choice {
  display: flex;
  margin-top: 10px;
}
</style>
