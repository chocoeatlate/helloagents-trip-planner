<template>
  <a-card id="budget" title="全程费用明细" :bordered="false" class="trip-card">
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
    <table>
      <thead>
        <tr>
          <th>项目</th>
          <th>人均</th>
          <th>全团</th>
          <th>计算依据</th>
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
  <a-card title="跨城交通与住宿" :bordered="false" class="trip-card">
    <section v-for="(s, i) in services" :key="i">
      <strong>{{ i ? '返程' : '去程' }} · {{ s.mode }} {{ s.number }} · 直达</strong>
      <div class="route">
        {{ fmt(s.departure) }} {{ s.origin }} → {{ fmt(s.arrival) }} {{ s.destination }}
      </div>
      <div>
        {{ duration(s.minutes) }} · {{ s.seat || (s.distance ? '全车' : '席位或舱位待确认') }} ·
        {{ amount(s.fare) }}{{ s.distance ? '/车' : '/人' }}
        <template v-if="s.distance">
          · {{ (s.distance / 1000).toFixed(1) }} 公里 · 含休息 {{ s.rest }} 分钟</template
        >
      </div>
      <div v-if="s.from_point && s.to_point">
        <a :href="marker(s.from_point, s.mapped_from || s.origin)" target="_blank" rel="noopener"
          >查看出发点</a
        >
        ·
        <a :href="marker(s.to_point, s.mapped_to || s.destination)" target="_blank" rel="noopener"
          >查看到达点</a
        >
      </div>
      <small
        >{{ s.source }} {{ s.checked ? '· 查询于 ' + fmt(s.checked) : '· 以原票为准' }} ·
        {{ s.status }}</small
      >
    </section>
    <section v-if="plan.hotel_nights">
      <strong
        >{{ plan.days.find((d) => d.hotel)?.hotel?.name }} ·
        {{ input.stay ? '用户已订' : '高德候选，待预订' }}</strong
      >
      <div>
        {{ data.checkin_day }} 入住 → {{ data.checkout_day }} 退房 · {{ input.guests }} 人 ·
        {{ input.rooms }} 间 · {{ plan.hotel_nights }} 晚
      </div>
    </section>
    <p v-else>目的地一日游 · 无住宿</p>
    <div v-if="data.back" class="route">
      返程日 · 最晚于 {{ fmt(data.windows[data.windows.length - 1].本地截止) }} 完成本地活动及计划内市内路线
    </div>
    <div v-if="services.some((s) => !s.distance)">
      核对班次与出票信息请前往
      <a href="https://www.12306.cn/" target="_blank" rel="noopener">铁路 12306</a>
      或承运航空公司官网。系统不代订票。
    </div>
    <p v-for="note in data.notes" :key="note" class="warn">{{ note }}</p>
  </a-card>
  <a-card title="全程时间线" class="trip-card" :bordered="false">
    <small
      >北京时间 · 生成于 {{ fmt(data.generated) }} ·
      地点、路线及可用预报来自高德，预留时间请结合现场情况确认。</small
    >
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
            ¥{{ e.leg.cost }} {{ e.leg.mode === '自驾' ? '每车' : '每人' }}
            <div v-for="(r, k) in e.leg.rides" :key="k">
              {{ r.line }} {{ r.direction ? '（往' + r.direction + '）' : '' }} · {{ r.departure }}上车 →
              {{ r.arrival }}下车
            </div>
          </div>
          <small
            >{{ e.basis }}{{ e.leg ? ' · ' + e.leg.cost_basis : ''
            }}{{ e.leg?.queried_at ? ' · 查询于 ' + fmt(e.leg.queried_at) : '' }}</small
          >
        </div>
      </li>
    </ol>
  </a-card>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import type { TripPlan, Location } from '@/types'
const props = defineProps<{ plan: TripPlan }>()
const data = computed(() => props.plan.journey!)
const input = computed(() => props.plan.original_request!.journey!)
const services = computed(() => [
  data.value.out.service,
  ...(data.value.back ? [data.value.back.service] : []),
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
const duration = (n: number) => Math.floor(n / 60) + '小时' + (n % 60) + '分钟'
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
