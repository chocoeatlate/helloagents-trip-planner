<template>
  <div class="party">
    <div class="party-title">同行类型（可多选）</div>
    <a-checkbox-group :value="travelers" :options="types" @change="choose" />
    <a-input
      class="other"
      v-model:value="other"
      aria-label="其他同行类型"
      :maxlength="160"
      allow-clear
      placeholder="其他同行类型（选填），例如摄影团、行动不便的长辈"
    />
    <div class="counts">
      <label
        >同行人数（含自己）<a-input-number
          :value="j.people"
          :min="1"
          :max="50"
          :precision="0"
          @change="changePeople"
      /></label>
      <template v-if="!j.no_stay">
        <label
          >住宿人数<a-input-number v-model:value="j.guests" :min="1" :max="j.people" :precision="0"
        /></label>
        <label
          >房间数<a-input-number v-model:value="j.rooms" :min="1" :max="j.guests" :precision="0"
        /></label>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { watch } from 'vue'
import type { JourneyInput } from '@/types'

const j = defineModel<JourneyInput>({ required: true })
const travelers = defineModel<string[]>('travelers', { required: true })
const other = defineModel<string>('other', { required: true })
const solo = '独自出行'
const types = [solo, '朋友', '情侣', '家庭', '亲子', '有老人', '同事', '团队']
const needsGroup = (t: string) => t !== solo && t !== '有老人'

function updateCount(n: number) {
  const old = j.value.people
  j.value.people = n
  if (j.value.no_stay) return
  if (j.value.guests === old || !j.value.guests || j.value.guests > n) j.value.guests = n
}

function choose(values: unknown[]) {
  let selected = values.map(String)
  if (selected.includes(solo) && !travelers.value.includes(solo)) {
    selected = selected.filter((t) => !needsGroup(t))
    updateCount(1)
  } else if (selected.some(needsGroup)) {
    selected = selected.filter((t) => t !== solo)
    if (j.value.people < 2) updateCount(2)
  }
  travelers.value = selected
}

function changePeople(value: unknown) {
  const count = Number(value)
  if (!Number.isInteger(count) || count < 1 || count > 50) return
  updateCount(count)
  travelers.value = travelers.value.filter((t) => (count === 1 ? !needsGroup(t) : t !== solo))
}

watch(
  () => j.value.guests,
  (guests, old) => {
    if (j.value.no_stay || !guests) return
    if (j.value.rooms === Math.ceil(old / 2)) {
      j.value.rooms = Math.ceil(guests / 2)
    } else if (j.value.rooms > guests) {
      j.value.rooms = guests
    }
  },
)
</script>

<style scoped>
.other {
  margin-top: 12px;
}
.party {
  margin-bottom: 22px;
}
.party-title {
  margin-bottom: 10px;
}
.party :deep(.ant-checkbox-group) {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 20px;
}
.counts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px 24px;
  margin-top: 16px;
}
.counts label {
  display: grid;
  gap: 7px;
}
.counts :deep(.ant-input-number) {
  width: 100%;
}
</style>
