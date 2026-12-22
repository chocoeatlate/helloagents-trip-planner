<template>
  <a-card v-if="data.explanations?.length" title="安排说明" :bordered="false" class="trip-card">
    <p v-for="note in data.explanations" :key="note">{{ note }}</p>
  </a-card>
  <a-card id="budget" title="目的地费用明细" :bordered="false" class="trip-card">
    <div class="totals">
      <span
        >{{ data.costs.unknown.length ? '已知及预留小计' : '预估合计' }}
        <strong>¥{{ data.costs.subtotal }}</strong></span
      >
      <span
        >{{ input.people }} 人 · 人均约 <strong>¥{{ data.costs.per_person }}</strong></span
      >
      <span v-if="plan.budget_limit">人均上限 ¥{{ plan.budget_limit }}</span>
    </div>
    <p>含住宿、餐饮、门票和市内交通，不含往返目的地的费用。</p>
    <table>
      <thead>
        <tr>
          <th>项目</th>
          <th>人均</th>
          <th>全团</th>
          <th>说明</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in data.costs.lines" :key="item.label">
          <td>{{ item.label }}</td>
          <td>{{ amount(item.each) }}</td>
          <td>{{ amount(item.group) }}</td>
          <td>{{ item.basis }}</td>
        </tr>
      </tbody>
    </table>
    <p :class="{ warn: data.costs.unknown.length }">
      {{ data.costs.status }}
      <template v-if="data.costs.unknown.length"> · {{ data.costs.unknown.join('、') }}</template>
    </p>
  </a-card>
  <a-card title="抵离与住宿" :bordered="false" class="trip-card">
    <section v-for="line in endpoints" :key="line.title">
      <strong>{{ line.title }} · {{ fmt(line.time) }}</strong>
      <div v-if="line.place">
        <a :href="marker(line.place.location, line.place.name)" target="_blank" rel="noopener"
          >{{ line.place.name }} ↗</a
        >
      </div>
      <div v-else>{{ line.title === '抵达' ? '行程开始' : '行程截止' }} · 不安排接驳</div>
    </section>
    <section v-if="plan.hotel_nights">
      <strong>{{ hotel?.name }} · {{ legacyHotel ? '历史行程' : '推荐酒店，未预订' }}</strong>
      <div>
        <p>{{ hotel?.address || '地址待确认' }} · 高德地图</p>
        {{ data.checkin_day }} 入住 → {{ data.checkout_day }} 退房 · {{ input.guests }} 人 ·
        {{ input.rooms }} 间 · {{ plan.hotel_nights }} 晚
      </div>
      <p>
        每间每晚 {{ amount(hotel?.estimated_cost ?? null) }} ·
        {{ legacyHotel ? '历史记录，请自行核对' : '规划估算，余房待确认' }}
      </p>
      <template v-if="!legacyHotel">
        <p>
          最早入住 {{ policy?.checkin ? policy.checkin + '（已自行确认）' : '14:00（估算）' }} · 最晚退房
          {{ policy?.checkout ? policy.checkout + '（已自行确认）' : '12:00（估算）' }}
        </p>
        <p>
          入住前寄存{{ policy?.before_checkin ? '已自行确认' : '待确认' }} · 退房后{{
            policy?.after_checkout ? '寄存已自行确认' : '默认随身携带行李'
          }}。夜间接待请向酒店核实。
        </p>
        <p>核实后可在“重新规划”中更新入住、退房和寄存安排。</p>
      </template>
    </section>
    <p v-else>目的地一日游 · 无住宿</p>
    <p v-if="data.sightseeing_until && data.sightseeing_until > data.arrival">
      预计最晚 {{ fmt(data.sightseeing_until) }} 结束游览，留出离开前的时间。
    </p>
    <p v-if="data.departure_place && data.deadline !== data.departure">
      建议 {{ fmt(data.deadline) }} 前到达{{ data.departure_place.name }}。
    </p>
    <p v-for="note in data.notes" :key="note" class="warn">{{ note }}</p>
  </a-card>
  <a-card title="全程时间线" class="trip-card" :bordered="false">
    <small>北京时间 · 接驳与进出站时间为估算 · 高德地图 · {{ fmt(data.generated) }}</small>
    <p v-if="!data.events.length">停留时间较短，留作自由活动。</p>
    <ol>
      <li v-for="(e, i) in data.events" :key="i">
        <time
          >{{ fmt(e.start) }} –
          {{ e.end.slice(0, 10) === e.start.slice(0, 10) ? e.end.slice(11) : fmt(e.end) }}</time
        >
        <div>
          <strong>{{ e.title }}</strong>
          <div v-if="e.leg">
            {{ e.leg.mode }} · {{ (e.leg.distance_m / 1000).toFixed(2) }} 公里 · {{ e.leg.minutes }} 分钟 ·
            {{ legPrice(e.leg) }}
            <div v-for="(r, k) in e.leg.rides" :key="k">
              {{ r.line }} {{ r.direction ? '（往' + r.direction + '）' : '' }} · {{ r.departure }}上车 →
              {{ r.arrival }}下车
            </div>
          </div>
          <small v-if="e.leg"
            >{{ e.leg.cost_basis }}{{ e.leg.queried_at ? ' · ' + fmt(e.leg.queried_at) : '' }}</small
          >
          <small v-else-if="e.basis.includes('确认') || e.basis.includes('用户')">{{ e.basis }}</small>
        </div>
      </li>
    </ol>
  </a-card>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import { legPrice } from '@/journey'
import type { TripPlan, Location } from '@/types'
const props = defineProps<{ plan: TripPlan }>()
const data = computed(() => props.plan.journey!)
const input = computed(() => props.plan.original_request!.journey!)
const hotel = computed(() => props.plan.days.find((d) => d.hotel)?.hotel)
const policy = computed(() =>
  input.value?.policy?.hotel_id === hotel.value?.poi_id ? input.value?.policy : null,
)
const legacyHotel = computed(() => ['用户已订', '用户指定'].includes(hotel.value?.type || ''))
const endpoints = computed(() => [
  { title: '抵达', time: data.value.arrival, place: data.value.arrival_place },
  { title: '离开', time: data.value.departure, place: data.value.departure_place },
])
const marker = (p: Location, name: string) =>
  'https://uri.amap.com/marker?position=' +
  p.longitude +
  ',' +
  p.latitude +
  '&name=' +
  encodeURIComponent(name)
const fmt = (s: string) => s.replace('T', ' ')
const amount = (n: number | null) => (n == null ? '待核价' : '¥' + n)
</script>
<style scoped>
.trip-card {
  margin: 18px 0;
  color: #253b52;
}
.totals {
  display: flex;
  gap: 12px 30px;
  align-items: baseline;
  flex-wrap: wrap;
}
.totals strong {
  font-size: 22px;
  color: #135eb7;
}
table {
  width: 100%;
  margin: 14px 0;
  border-collapse: collapse;
}
td,
th {
  text-align: left;
  padding: 9px 6px;
  border-bottom: 1px solid #e8eef4;
}
th {
  background: #f0f6ff;
}
.warn {
  color: #92510a;
  margin: 8px 0;
}
section {
  border-left: 3px solid #3881d5;
  padding: 4px 0 4px 14px;
  margin: 0 0 16px;
  line-height: 1.9;
}
.route {
  font-size: 16px;
}
small {
  font-size: 13px;
  color: #54677e;
}
ol {
  padding: 0;
  margin: 18px 0 0;
  list-style: none;
}
li {
  display: grid;
  grid-template-columns: minmax(190px, 28%) 1fr;
  position: relative;
  border-left: 2px solid #c8daf0;
  padding: 0 0 16px 18px;
  margin-left: 6px;
  break-inside: avoid;
}
li::before {
  content: '';
  position: absolute;
  left: -6px;
  top: 5px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #2175c5;
}
time {
  color: #225d9e;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 680px) {
  li {
    display: block;
  }
  table {
    font-size: 12px;
  }
  td {
    overflow-wrap: anywhere;
  }
}
</style>
