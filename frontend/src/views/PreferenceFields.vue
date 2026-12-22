<template>
  <PartyFields
    v-model="journey"
    v-model:travelers="settings.travelers"
    v-model:other="settings.custom.travelers"
  />
  <div class="preferences">
    <div class="field">
      <label>市内交通方式</label>
      <a-select
        v-model:value="settings.transportation"
        :options="modes"
        aria-label="市内交通方式"
        size="large"
      />
      <a-input
        v-if="settings.transportation === '其他'"
        v-model:value="settings.custom.transportation"
        aria-label="其他市内交通方式"
        placeholder="例如网约车、自带自行车"
        :maxlength="160"
        allow-clear
      />
      <template v-if="charter(settings)">
        <a-input-number
          v-model:value="settings.custom.charter_daily"
          aria-label="包车全团日价"
          :min="0.01"
          :max="10000000"
          :precision="2"
          placeholder="全团日价（元，选填）"
        />
        <small>按实际用车日计算，未知请留空。</small>
      </template>
      <small v-else-if="settings.transportation === '打车'">按每车最多 4 人预估，每段留 8 分钟等车。</small>
      <small v-else-if="settings.transportation === '骑行'">按共享单车预留租金，每段留 5 分钟取停车。</small>
    </div>
    <div class="field" v-if="!journey.no_stay">
      <label>住宿偏好</label>
      <a-select v-model:value="settings.accommodation" :options="hotels" aria-label="住宿偏好" size="large" />
      <a-input
        v-if="settings.accommodation === '其他'"
        v-model:value="settings.custom.accommodation"
        aria-label="其他住宿偏好"
        placeholder="例如靠近地铁的公寓"
        :maxlength="160"
        allow-clear
      />
    </div>
    <div class="field">
      <label>旅行偏好（可多选）</label>
      <a-checkbox-group v-model:value="settings.preferences" :options="themes" />
      <a-input
        v-model:value="settings.custom.preferences"
        aria-label="其他旅行偏好"
        placeholder="其他偏好（选填），如园林、非遗"
        :maxlength="160"
        allow-clear
      />
    </div>
  </div>
</template>
<script setup lang="ts">
import PartyFields from './PartyFields.vue'
import type { JourneyInput, Preferences } from '@/types'
import { charter } from '@/journey'
const journey = defineModel<JourneyInput>({ required: true })
defineProps<{ settings: Preferences }>()
const options = (items: string[]) => items.map((item) => ({ label: item, value: item }))
const modes = options(['公共交通', '打车', '包车', '骑行', '自驾', '步行', '混合', '其他'])
const hotels = options(['经济型酒店', '舒适型酒店', '豪华酒店', '民宿', '其他'])
const themes = ['历史文化', '自然风光', '美食', '购物', '艺术', '休闲']
</script>
<style scoped>
.preferences {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 205px), 1fr));
  gap: 18px 24px;
  margin-bottom: 20px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.field :deep(.ant-checkbox-group) {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.field :deep(.ant-input-number) {
  width: 100%;
}
label {
  font-weight: 500;
  color: #213c59;
}
small {
  color: #586c82;
  line-height: 1.55;
}
</style>
