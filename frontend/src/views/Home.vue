<template>
  <div class="home-container">
    <!-- 背景装饰 -->
    <div class="bg-decoration">
      <div class="circle circle-1"></div>
      <div class="circle circle-2"></div>
      <div class="circle circle-3"></div>
    </div>

    <!-- 页面标题 -->
    <div class="page-header">
      <div class="icon-wrapper">
        <span class="icon">✈️</span>
      </div>
      <h1 class="page-title">智能旅行助手</h1>
      <p class="page-subtitle">按你的时间和偏好安排行程</p>
    </div>

    <a-card class="form-card" :bordered="false">
      <RecentTrips :disabled="loading" />
      <a-form
        :model="formData"
        layout="vertical"
        @finish="handleSubmit"
      >
        <!-- 第一步:目的地和日期 -->
        <div class="form-section">
          <div class="section-header">
            <span class="section-icon">📍</span>
            <span class="section-title">目的地与抵离日期</span>
          </div>

          <a-row :gutter="24">
            <a-col :xs="24" :sm="8">
              <a-form-item name="city" :rules="[{ required: true, message: '请输入目的地城市' }]">
                <template #label>
                  <span class="form-label">目的地城市</span>
                </template>
                <a-input
                  v-model:value="formData.city"
                  placeholder="例如: 北京"
                  size="large"
                  class="custom-input"
                >
                  <template #prefix>
                    <span style="color: #1890ff;">🏙️</span>
                  </template>
                </a-input>
              </a-form-item>
            </a-col>
            <a-col :xs="12" :sm="6">
              <a-form-item name="start_date" :rules="[{ required: true, message: '请选择抵达日期' }]">
                <template #label>
                  <span class="form-label">抵达日期</span>
                </template>
                <a-date-picker
                  v-model:value="formData.start_date"
                  style="width: 100%"
                  size="large"
                  class="custom-input"
                  placeholder="选择日期"
                />
              </a-form-item>
            </a-col>
            <a-col :xs="12" :sm="6">
              <a-form-item name="end_date" :rules="[{ required: true, message: '请选择离开日期' }]">
                <template #label>
                  <span class="form-label">离开日期</span>
                </template>
                <a-date-picker
                  v-model:value="formData.end_date"
                  style="width: 100%"
                  size="large"
                  class="custom-input"
                  placeholder="选择日期"
                />
              </a-form-item>
            </a-col>
            <a-col :xs="24" :sm="4">
              <a-form-item>
                <template #label>
                  <span class="form-label">旅行天数</span>
                </template>
                <div class="days-display-compact">
                  <span class="days-value">{{ formData.travel_days }}</span>
                  <span class="days-unit">天</span>
                </div>
              </a-form-item>
            </a-col>
          </a-row>
        </div>

        <div class="form-section">
          <div class="section-header">
            <span class="section-icon">🕒</span>
            <span class="section-title">抵离时间与住宿</span>
          </div>
          <JourneyFields v-model="journey" :form="asForm" :hub="hub" @resolved="planError = ''" />
        </div>

        <div class="form-section">
          <div class="section-header">
            <span class="section-icon">💰</span>
            <span class="section-title">旅行预算</span>
          </div>
          <a-form-item name="budget_limit" label="人均预算上限（元）">
            <a-input-number
              v-model:value="formData.budget_limit"
              :min="1" :max="10000000" :precision="0"
              size="large" style="width: 100%" prefix="¥"
              placeholder="例如 2000，留空不限"
            />
            <div class="form-hint">
              <template v-if="formData.budget_limit">日均约 ¥{{ Math.floor(formData.budget_limit / formData.travel_days) }} · </template>
              含住宿、餐饮、门票和市内交通，不含往返目的地的费用。
            </div>
          </a-form-item>
        </div>

        <!-- 第二步:偏好设置 -->
        <div class="form-section">
          <div class="section-header">
            <span class="section-icon">⚙️</span>
            <span class="section-title">偏好设置</span>
          </div>

          <a-form-item label="行程节奏" name="pace">
            <a-radio-group v-model:value="formData.pace" button-style="solid">
              <a-radio-button v-for="p in ['轻松', '适中', '充实']" :key="p" :value="p">{{ p === '充实' ? '特种兵' : p }}</a-radio-button>
            </a-radio-group>
            <div class="form-hint">{{ formData.pace === '轻松' ? '景点安排较少，留出回酒店休息或自由活动的时间。' : formData.pace === '充实' ? '景点尽量连续安排，预留用餐和交通时间。' : '兼顾游览、用餐与休息。' }}</div>
          </a-form-item>
          <PreferenceFields v-model="journey" :settings="formData" />
        </div>

        <!-- 第三步:额外要求 -->
        <div class="form-section">
          <div class="section-header">
            <span class="section-icon">💬</span>
            <span class="section-title">额外要求</span>
          </div>

          <a-form-item name="free_text_input">
            <a-textarea
              v-model:value="formData.free_text_input"
              placeholder="例如，想看升旗、需要无障碍设施、对海鲜过敏"
              :rows="3"
              size="large"
              class="custom-textarea"
            />
          </a-form-item>
        </div>

        <!-- 提交按钮 -->
        <a-form-item>
          <a-button
            type="primary"
            html-type="submit"
            :loading="loading"
            size="large"
            block
            class="submit-button"
          >
            <template v-if="!loading">
              <span class="button-icon">🚀</span>
              <span>{{ failed ? (revised ? '确认修改并重新规划' : '按原条件重试') : '开始规划我的旅行' }}</span>
            </template>
            <template v-else>
              <span>正在生成中...</span>
            </template>
          </a-button>
        </a-form-item>

        <a-alert v-if="planError" type="error" show-icon :message="planError">
          <template v-if="failed" #description>
            原条件已保留。需要调整时，请修改上方条件后重新提交。
            <a-button type="link" @click="editConditions">修改条件</a-button>
          </template>
        </a-alert>
        <!-- 加载进度条 -->
        <a-form-item v-if="loading">
          <div class="loading-container">
            <a-progress
              :percent="loadingProgress"
              status="active"
              :stroke-color="{
                '0%': '#667eea',
                '100%': '#764ba2',
              }"
              :stroke-width="10"
            />
            <p class="loading-status" role="status">
              {{ loadingStatus }}
            </p>
          </div>
        </a-form-item>
      </a-form>
    </a-card>
  </div>
</template>

<script setup lang="ts">
import RecentTrips from './RecentTrips.vue'
import { saveTrip } from '@/history'
import JourneyFields from './JourneyFields.vue'
import PreferenceFields from './PreferenceFields.vue'
import { newJourney, cleanJourney, validateStay, preferences, preparePreferences, checkPreferences } from '@/journey'
import { ref, reactive, computed, watch, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { generateTripPlan } from '@/services/api'
import type { HubPrompt, TripFormData } from '@/types'
import type { Dayjs } from 'dayjs'

const router = useRouter()
const loading = ref(false)
const loadingProgress = ref(0)
const loadingStatus = ref('')

type TripFormState = Omit<TripFormData, 'start_date' | 'end_date'> & {
  start_date: Dayjs | null
  end_date: Dayjs | null
}

const formData = reactive<TripFormState>({
  city: '',
  start_date: null,
  end_date: null,
  travel_days: 1,
  budget_limit: null,
  pace: '适中',
  ...preferences(),
  free_text_input: ''
})

const journey = ref(newJourney())
const planError = ref('')
const hub = ref<HubPrompt>()
watch(() => formData.city, () => {
  journey.value.arrival_id = journey.value.departure_id = ''
  hub.value = undefined
})
const failed = ref('')
const snapshot = () => JSON.stringify([formData,journey.value])
const revised = computed(() => failed.value !== snapshot())
const editConditions = () => document.querySelector('.form-card')?.scrollIntoView({behavior:'smooth'})
const asForm = computed<TripFormData>(() => ({
  ...formData,
  start_date: formData.start_date?.format('YYYY-MM-DD') || '',
  end_date: formData.end_date?.format('YYYY-MM-DD') || ''
}))

// 监听日期变化,自动计算旅行天数
watch([() => formData.start_date, () => formData.end_date], ([start, end]) => {
  if (start && end) {
    const days = end.diff(start, 'day') + 1
    if (days > 0 && days <= 30) {
      formData.travel_days = days
    } else if (days > 30) {
      message.warning('旅行天数不能超过30天')
      formData.end_date = null
    } else {
      message.warning('离开日期不能早于抵达日期')
      formData.end_date = null
    }
  }
})

let active: AbortController | undefined
onUnmounted(() => active?.abort())

const handleSubmit = async () => {
  if (loading.value) return
  if (!formData.start_date || !formData.end_date) {
    message.error('请选择日期')
    return
  }

  planError.value = validateStay(journey.value, asForm.value.start_date, asForm.value.end_date) || checkPreferences(formData,journey.value.no_stay)
  if (planError.value) return
  const controller = new AbortController()
  const submitted = snapshot()
  active = controller
  loading.value = true
  loadingProgress.value = 0
  loadingStatus.value = '正在准备行程'

  try {
    hub.value = undefined
    planError.value = ''
    const requestData: TripFormData = {
      journey: cleanJourney(journey.value),
      city: formData.city,
      pace: formData.pace,
      start_date: formData.start_date.format('YYYY-MM-DD'),
      end_date: formData.end_date.format('YYYY-MM-DD'),
      travel_days: formData.travel_days,
      budget_limit: formData.budget_limit,
      ...preparePreferences(formData,journey.value.no_stay),
      free_text_input: formData.free_text_input
    }

    const plan = await generateTripPlan(requestData, (percent, text) => {
      loadingProgress.value = percent
      loadingStatus.value = text
    }, controller.signal)
    if (controller.signal.aborted) return
    if (!saveTrip(plan)) message.warning('已生成行程。本机存储不可用或空间不足，未保存到历史。')
    await router.push('/result')
  } catch (error: any) {
    if (!controller.signal.aborted) {
      hub.value = error.hub
      failed.value = submitted
      planError.value = error.message || '规划服务暂时不可用，请稍后重试。'
    }
  } finally {
    active = undefined
    loading.value = false
  }
}
</script>

<style scoped>
.form-hint {
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.6;
  color: #526379;
}
.home-container {
  min-height: 100vh;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  padding: 60px 20px;
  position: relative;
  overflow: hidden;
}

/* 背景装饰 */
.bg-decoration {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  overflow: hidden;
}

.circle {
  position: absolute;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.1);
  animation: float 20s infinite ease-in-out;
}

.circle-1 {
  width: 300px;
  height: 300px;
  top: -100px;
  left: -100px;
  animation-delay: 0s;
}

.circle-2 {
  width: 200px;
  height: 200px;
  top: 50%;
  right: -50px;
  animation-delay: 5s;
}

.circle-3 {
  width: 150px;
  height: 150px;
  bottom: -50px;
  left: 30%;
  animation-delay: 10s;
}

@keyframes float {
  0%, 100% {
    transform: translateY(0) rotate(0deg);
  }
  50% {
    transform: translateY(-30px) rotate(180deg);
  }
}

/* 页面标题 */
.page-header {
  text-align: center;
  margin-bottom: 50px;
  animation: fadeInDown 0.8s ease-out;
  position: relative;
  z-index: 1;
}

.icon-wrapper {
  margin-bottom: 20px;
}

.icon {
  font-size: 80px;
  display: inline-block;
  animation: bounce 2s infinite;
}

@keyframes bounce {
  0%, 100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-20px);
  }
}

.page-title {
  font-size: 56px;
  font-weight: 800;
  color: #ffffff;
  margin-bottom: 16px;
  text-shadow: 3px 3px 6px rgba(0, 0, 0, 0.3);
  letter-spacing: 2px;
}

.page-subtitle {
  font-size: 20px;
  color: rgba(255, 255, 255, 0.95);
  margin: 0;
  font-weight: 300;
}

/* 表单卡片 */
.form-card {
  max-width: 1400px;
  margin: 0 auto;
  border-radius: 24px;
  box-shadow: 0 30px 80px rgba(0, 0, 0, 0.4);
  animation: fadeInUp 0.8s ease-out;
  position: relative;
  z-index: 1;
  backdrop-filter: blur(10px);
  background: rgba(255, 255, 255, 0.98) !important;
}

/* 表单分区 */
.form-section {
  margin-bottom: 32px;
  padding: 24px;
  background: linear-gradient(135deg, #f5f7fa 0%, #ffffff 100%);
  border-radius: 16px;
  border: 1px solid #e8e8e8;
  transition: all 0.3s ease;
}

.form-section:hover {
  box-shadow: 0 8px 24px rgba(102, 126, 234, 0.15);
  transform: translateY(-2px);
}

.section-header {
  display: flex;
  align-items: center;
  margin-bottom: 20px;
  padding-bottom: 12px;
  border-bottom: 2px solid #667eea;
}

.section-icon {
  font-size: 24px;
  margin-right: 12px;
}

.section-title {
  font-size: 18px;
  font-weight: 600;
  color: #333;
}

/* 表单标签 */
.form-label {
  font-size: 15px;
  font-weight: 500;
  color: #555;
}

/* 自定义输入框 */
.custom-input :deep(.ant-input),
.custom-input :deep(.ant-picker) {
  border-radius: 12px;
  border: 2px solid #e8e8e8;
  transition: all 0.3s ease;
}

.custom-input :deep(.ant-input:hover),
.custom-input :deep(.ant-picker:hover) {
  border-color: #667eea;
}

.custom-input :deep(.ant-input:focus),
.custom-input :deep(.ant-picker-focused) {
  border-color: #667eea;
  box-shadow: 0 0 0 3px rgba(102, 126, 234, 0.1);
}

/* 天数显示 - 紧凑版 */
.days-display-compact {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 40px;
  padding: 8px 16px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border-radius: 12px;
  color: white;
}

.days-display-compact .days-value {
  font-size: 24px;
  font-weight: 700;
  margin-right: 4px;
}

.days-display-compact .days-unit {
  font-size: 14px;
}

/* 补充要求 */
.custom-textarea :deep(.ant-input) {
  border-radius: 12px;
  border: 2px solid #e8e8e8;
  transition: all 0.3s ease;
}

.custom-textarea :deep(.ant-input:hover) {
  border-color: #667eea;
}

.custom-textarea :deep(.ant-input:focus) {
  border-color: #667eea;
  box-shadow: 0 0 0 3px rgba(102, 126, 234, 0.1);
}

/* 提交按钮 */
.submit-button {
  height: 56px;
  border-radius: 28px;
  font-size: 18px;
  font-weight: 600;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border: none;
  box-shadow: 0 8px 24px rgba(102, 126, 234, 0.4);
  transition: all 0.3s ease;
}

.submit-button:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 32px rgba(102, 126, 234, 0.5);
}

.submit-button:active {
  transform: translateY(0);
}

.button-icon {
  margin-right: 8px;
  font-size: 20px;
}

/* 加载容器 */
.loading-container {
  text-align: center;
  padding: 24px;
  background: linear-gradient(135deg, #f5f7fa 0%, #ffffff 100%);
  border-radius: 16px;
  border: 2px dashed #667eea;
}

.loading-status {
  margin-top: 16px;
  color: #667eea;
  font-size: 18px;
  font-weight: 500;
}

/* 动画 */
@keyframes fadeInDown {
  from {
    opacity: 0;
    transform: translateY(-30px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes fadeInUp {
  from {
    opacity: 0;
    transform: translateY(30px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>

