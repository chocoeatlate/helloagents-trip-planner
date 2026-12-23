<template>
  <div class="result-container">
    <!-- 页面头部 -->
    <div class="page-header">
      <a-button class="back-button" size="large" @click="goBack">
        ← 返回首页
      </a-button>
      <a-space size="middle" wrap>
        <a-button v-if="tripPlan?.original_request && !editMode" type="primary" @click="openReplan">重新规划</a-button>
        <a-button v-if="previousPlan && !editMode" @click="restorePlan">恢复上一版</a-button>
        <a-button v-if="!editMode" @click="toggleEditMode" type="default">
          ✏️ 编辑行程
        </a-button>
        <a-button v-else @click="saveChanges" type="primary" :loading="checking" :disabled="!!reviewError || !!tripPlan?.review_issues?.length">
          💾 保存修改
        </a-button>
        <a-button v-if="editMode" @click="cancelEdit" type="default">
          ❌ 取消编辑
        </a-button>

        <!-- 导出按钮 -->
        <a-dropdown v-if="!editMode">
          <template #overlay>
            <a-menu>
              <a-menu-item key="image" @click="exportAsImage">
                📷 导出为图片
              </a-menu-item>
              <a-menu-item key="pdf" @click="exportAsPDF">
                📄 导出为PDF
              </a-menu-item>
            </a-menu>
          </template>
          <a-button type="default">
            📥 导出行程 <DownOutlined />
          </a-button>
        </a-dropdown>
      </a-space>
    </div>

    <a-modal v-model:open="replanning" :width="draftJourney ? 820 : 540" title="基于当前行程重新规划" ok-text="生成新版" cancel-text="取消"
      :confirm-loading="regenerating" :closable="!regenerating" :mask-closable="!regenerating" :keyboard="!regenerating"
      :cancel-button-props="{ disabled: regenerating }" :ok-button-props="{ disabled: !changes.trim() && !draftJourney }" @ok="submitReplan">
      <p>城市和日期保持不变，可恢复上一版。</p>
      <p v-if="legacyHotel">重新规划将替换旧行程中的酒店，改由系统推荐。</p>
      <a-radio-group v-model:value="draftPace" :disabled="regenerating" button-style="solid" aria-label="行程节奏">
        <a-radio-button v-for="p in ['轻松','适中','充实']" :key="p" :value="p">{{ p === '充实' ? '特种兵' : p }}</a-radio-button>
      </a-radio-group>
      <fieldset v-if="draftJourney && tripPlan?.original_request" :disabled="regenerating">
        <JourneyFields v-model="draftJourney" :form="tripPlan.original_request"
          :hub="replanHub"
          @resolved="replanError = ''" />
        <PreferenceFields v-model="draftJourney" :settings="draftPreferences" />
      </fieldset>
      <label for="changes">希望怎样调整</label>
      <a-textarea id="changes" v-model:value="changes" :disabled="regenerating" :maxlength="1500"
        placeholder="例如保留博物馆，去掉步行街，换成更适合孩子的室内活动" :rows="4" />
      <p style="margin: 16px 0 5px">目的地人均预算上限（元，可留空）</p>
      <a-input-number v-model:value="newBudget" :disabled="regenerating" :min="1" :max="10000000" :precision="0" />
      <div v-if="regenerating" role="status">
        <a-progress :percent="replanProgress" status="active" />
        {{ replanStatus }}
      </div>
      <p v-if="replanError" class="excess" role="alert">{{ replanError }}</p>
    </a-modal>
    <div v-if="tripPlan" class="content-wrapper">
      <!-- 侧边导航 -->
      <div class="side-nav">
        <a-affix :offset-top="80">
          <a-menu mode="inline" :selected-keys="[activeSection]" @click="scrollToSection">
            <a-menu-item key="overview">
              <span>📋 行程概览</span>
            </a-menu-item>
            <a-menu-item key="budget" v-if="tripPlan.budget">
              <span>💰 预算明细</span>
            </a-menu-item>
            <a-menu-item key="map">
              <span>📍 景点地图</span>
            </a-menu-item>
            <a-sub-menu key="days" title="📅 每日行程">
              <a-menu-item v-for="(day, index) in tripPlan.days" :key="`day-${index}`">
                第{{ day.day_index + 1 }}天
              </a-menu-item>
            </a-sub-menu>
            <a-menu-item key="weather">
              <span>🌤️ 天气信息</span>
            </a-menu-item>
          </a-menu>
        </a-affix>
      </div>

      <!-- 主内容区 -->
      <div class="main-content">
        <a-alert v-if="!tripPlan.journey && !tripPlan.hotel_nights" type="warning" show-icon
          message="这是旧版行程，未包含完整酒店往返和乘车明细。请返回首页重新规划以更新费用。" />
        <!-- 顶部信息区:左侧概览+预算,右侧地图 -->
        <div class="top-info-section">
          <!-- 左侧:行程概览和预算明细 -->
          <div class="left-info">
            <!-- 行程概览 -->
            <a-card id="overview" :title="`${tripPlan.city}旅行计划`" :bordered="false" class="overview-card">
              <div class="overview-content">
                <div v-if="tripPlan.journey" class="info-item">
                  <span class="info-label">目的地停留</span>
                  <span class="info-value">{{ tripPlan.journey.arrival.replace('T', ' ') }} 至 {{ tripPlan.journey.departure.replace('T', ' ') }}</span>
                  <span class="cost-note">可通过“重新规划”调整行程</span>
                </div>
                <div class="cost-note" v-if="tripPlan.original_request?.pace">行程节奏 · {{ tripPlan.original_request.pace === '充实' ? '特种兵' : tripPlan.original_request.pace }}</div>
                <div class="cost-note" v-if="companions">同行 · {{ companions }}</div>
                <div v-if="!tripPlan.journey" class="info-item">
                  <span class="info-label">📅 日期:</span>
                  <span class="info-value">{{ tripPlan.start_date }} 至 {{ tripPlan.end_date }}</span>
                </div>
                <div v-if="!tripPlan.journey && tripPlan.hotel_nights && tripPlan.days[0]?.hotel" class="info-item">
                  <span class="info-label">🏨 每日出发与返回</span>
                  <span class="info-value">{{ tripPlan.days[0].hotel.name }}</span>
                  <span class="cost-note">{{ tripPlan.days[0].hotel.address }}</span>
                  <span v-if="!checking && !reviewError" class="cost-note">{{ tripPlan.days[0].hotel.distance }}</span>
                </div>
                <div class="info-item">
                  <span class="info-label">💡 建议:</span>
                  <span class="info-value">{{ tripPlan.overall_suggestions }}</span>
                </div>
              </div>
            </a-card>

            <!-- 预算明细 -->
            <a-card id="budget" v-if="!tripPlan.journey && tripPlan.budget" title="💰 人均预算明细" :bordered="false" class="budget-card">
              <div v-if="checking || reviewError" class="review-state">{{ checking ? '正在更新费用…' : '费用暂未更新' }}</div>
              <template v-else>
                <div class="budget-grid">
                  <div class="budget-item">
                    <div class="budget-label">景点门票</div>
                    <div class="budget-value">{{ tripPlan.budget.total_attractions ? '¥' + tripPlan.budget.total_attractions : pendingTickets.length ? '待核价' : '¥0' }}</div>
                  </div>
                  <div class="budget-item">
                    <div class="budget-label">酒店住宿</div>
                    <div class="budget-value">{{ tripPlan.budget.total_hotels ? '¥' + tripPlan.budget.total_hotels : '未计住宿' }}</div>
                    <div class="cost-note" v-if="!tripPlan.journey && tripPlan.hotel_nights && tripPlan.days[0]?.hotel">
                      ¥{{ tripPlan.days[0].hotel.estimated_cost }} × {{ tripPlan.hotel_nights }} 晚
                    </div>
                  </div>
                  <div class="budget-item">
                    <div class="budget-label">餐费预留</div>
                    <div class="budget-value">¥{{ tripPlan.budget.total_meals }}</div>
                  </div>
                  <div class="budget-item">
                    <div class="budget-label">交通费用</div>
                    <div class="budget-value">¥{{ tripPlan.budget.total_transportation }}</div>
                  </div>
                </div>
                <div class="budget-total">
                  <span class="total-label">{{ pendingTickets.length ? '已知及预留小计' : '预估总费用' }}</span>
                  <span class="total-value">¥{{ tripPlan.budget.total }}</span>
                </div>
                <div v-if="tripPlan.budget_limit" class="limit-row" :class="{ excess: tripPlan.budget.total > tripPlan.budget_limit }">
                  <span>上限 ¥{{ tripPlan.budget_limit }}</span>
                  <strong v-if="pendingTickets.length && tripPlan.budget.total <= tripPlan.budget_limit">预算待确认</strong>
                  <strong v-else>{{ tripPlan.budget.total > tripPlan.budget_limit ? '超出' : '剩余' }} ¥{{ money(Math.abs(tripPlan.budget_limit - tripPlan.budget.total)) }}</strong>
                </div>
                <div v-if="pendingTickets.length" class="cost-note">实际票价待核实 · {{ pendingTickets.join("、") }}。小计仅含有依据的价格和正数预留。</div>
                <div class="cost-note">住宿按一人一间或一个床位计。交通含景点间和住宿接驳，不含往返目的地、停车费。价格均为预估。</div>
              </template>
            </a-card>
          </div>

          <!-- 右侧:地图 -->
          <div class="right-map">
            <a-card id="map" title="📍 景点地图 · 连线示意游览顺序" :bordered="false" class="map-card">
              <div id="amap-container" style="width: 100%; height: 100%"></div>
            </a-card>
          </div>
        </div>

        <div v-if="editMode && !checking && (reviewError || tripPlan.review_issues?.length)" class="excess" role="alert">
          <template v-if="reviewError">
            {{ reviewError }} <a-button size="small" @click="scheduleReview">重试</a-button>
          </template>
          <template v-else>请调整本次编辑后再保存，或取消编辑并重新规划。</template>
        </div>

        <JourneyResult v-if="tripPlan.journey && !checking && !reviewError" :plan="tripPlan" />
        <!-- 每日行程:可折叠 -->
        <a-card title="📅 每日行程" :bordered="false" class="days-card">
          <a-collapse v-model:activeKey="activeDays" accordion>
            <a-collapse-panel :force-render="true"
              v-for="(day, index) in tripPlan.days"
              :key="index"
              :id="`day-${index}`"
            >
              <template #header>
                <div class="day-header">
                  <span class="day-title">第{{ day.day_index + 1 }}天</span>
                  <span v-if="day.available_minutes && !checking && !reviewError" :class="{excess: day.used_minutes > day.available_minutes}">
                    <template v-if="tripPlan.journey">本地安排 {{ duration(day.used_minutes) }} / 可用 {{ duration(day.available_minutes) }}</template>
                    <template v-else-if="day.available_minutes === 300">半天 · 游览、交通及等候 {{ duration(day.used_minutes - (day.meal_minutes || 60)) }} / 4 小时 · 另含一餐</template>
                    <template v-else>全天 · {{ duration(day.used_minutes) }} / {{ day.available_minutes / 60 }} 小时</template>
                  </span>
                  <span class="day-date">{{ day.date }}</span>
                </div>
              </template>

              <!-- 行程基本信息 -->
              <div class="day-info">
                <div class="info-row">
                  <span class="label">📝 行程描述:</span>
                  <span class="value">{{ day.description }}</span>
                </div>
                <div class="info-row">
                  <span class="label">🚗 交通方式:</span>
                  <span class="value">{{ day.transportation }}</span>
                </div>
                <div v-if="day.used_minutes && !checking && !reviewError" class="info-row">
                  <span class="label">⏱️ 时间分配</span>
                  <span class="value"><template v-if="day.end_time">{{ day.start_time }}–{{ day.end_time }} · </template>{{ timeBreakdown(day) }}</span>
                </div>
                <div v-if="day.weather_note" class="info-row">
                  <span class="label">天气安排</span>
                  <span class="value">{{ day.weather_note }}</span>
                </div>
                <div class="info-row">
                  <span class="label">🏨 住宿:</span>
                  <span class="value">{{ day.accommodation }}</span>
                </div>
              </div>

              <template v-if="day.legs && (!tripPlan.journey || day.legs.length || day.attractions.length)">
                <a-divider orientation="left">🧭 路程与交通费</a-divider>
                <div v-if="checking || reviewError" class="review-state">{{ checking ? '正在更新各段路程…' : '路线暂未更新' }}</div>
                <div v-else class="leg-list">
                  <div v-for="(leg, i) in day.legs" :key="i" class="leg">
                    <div>
                      <strong>{{ leg.origin }} → {{ leg.destination }}</strong>
                      <div class="cost-note">
                        {{ leg.mode }} · {{ distance(leg.distance_m) }} · {{ duration(leg.minutes) }} · {{ leg.cost_basis }}
                        <span v-if="leg.reference_time"> · 按 {{ leg.reference_time }} 出发查询</span>
                      </div>
                      <div v-if="leg.rides?.length" class="directions">
                        <div v-for="(ride, r) in leg.rides" :key="r" class="ride">
                          <div v-if="ride.walk_before_m" class="walk">步行 {{ distance(ride.walk_before_m) }}</div>
                          <div>
                            <span v-if="r">换乘 </span><span class="line-name">{{ ride.line }}</span>
                            <span v-if="ride.direction"> 往{{ ride.direction }}方向</span>
                          </div>
                          <div class="stations">
                            {{ ride.departure }} 上车 → {{ ride.arrival }} 下车
                            <span v-if="ride.stops"> · {{ ride.stops }} 站</span>
                          </div>
                        </div>
                        <div class="walk" v-if="leg.walk_after_m">下车后步行 {{ distance(leg.walk_after_m) }} 到达</div>
                      </div>
                    </div>
                    <strong>{{ legPrice(leg) }}</strong>
                  </div>
                  <div v-if="!tripPlan.journey && !day.legs.length" class="cost-note">当天只有一站，无站间交通费。</div>
                  <div class="leg-totals">
                    <span v-if="day.legs.length">{{routeCost(day.legs,tripPlan.original_request?.journey?.people || 1)}}</span>
                    <span>景点门票 {{ ticketTotal(day) }}</span>
                  </div>
                </div>
              </template>

              <!-- 景点安排 -->
              <a-divider v-if="day.attractions.length" orientation="left">🎯 景点安排</a-divider>
              <a-list v-if="day.attractions.length"
                :data-source="day.attractions"
                :grid="{ gutter: 16, column: 2 }"
              >
                <template #renderItem="{ item, index }">
                  <a-list-item>
                    <a-card :title="item.name" size="small" class="attraction-card">
                      <!-- 编辑模式下的操作按钮 -->
                      <template #extra v-if="editMode">
                        <a-space>
                          <a-button
                            size="small"
                            @click="moveAttraction(day.day_index, index, 'up')"
                            :disabled="index === 0"
                          >
                            ↑
                          </a-button>
                          <a-button
                            size="small"
                            @click="moveAttraction(day.day_index, index, 'down')"
                            :disabled="index === day.attractions.length - 1"
                          >
                            ↓
                          </a-button>
                          <a-button
                            size="small"
                            danger
                            @click="deleteAttraction(day.day_index, index)"
                          >
                            🗑️
                          </a-button>
                        </a-space>
                      </template>

                      <!-- 景点图片 -->
                      <div class="attraction-image-wrapper">
                        <img
                          v-if="attractionPhotos.get(item.name)?.length"
                          :key="attractionPhotos.get(item.name)?.[0]"
                          :src="attractionPhotos.get(item.name)?.[0]"
                          :alt="item.name"
                          class="attraction-image"
                          referrerpolicy="no-referrer"
                          @error="handleImageError(item.name, $event)"
                        />
                        <div v-else class="attraction-placeholder">
                          <template v-if="attractionPhotos.has(item.name)">
                            暂无可辨认的景点照片
                            <a-button type="link" @click="reloadPhoto(item.name, '', true)">重新找图</a-button>
                          </template>
                          <template v-else>正在加载照片…</template>
                        </div>
                        <div class="attraction-badge">
                          <span class="badge-number">{{ index + 1 }}</span>
                        </div>
                        <div class="price-tag">
                          {{ item.ticket_source ? '参考票价 ¥' + item.ticket_price : item.ticket_price ? '门票预留 ¥' + item.ticket_price : item.category === '公共商圈' ? '公共区域' : '票价待核实' }}
                        </div>
                      </div>
                      <div v-if="attractionPhotos.get(item.name)?.length" class="photo-actions">
                        <a-button size="small" :loading="switchingPhotos.has(item.name)"
                          :aria-label="'更换' + item.name + '照片'" @click="swapPhoto(item)">
                          换一张
                        </a-button>
                        <p v-if="photoCredits.has(item.name)" class="photo-credit">
                          照片由
                          <a :href="photoCredits.get(item.name)?.profile_url" target="_blank" rel="noopener noreferrer">{{ photoCredits.get(item.name)?.photographer }}</a>
                          提供 · <a href="https://unsplash.com/?utm_source=helloagents_trip_planner&amp;utm_medium=referral" target="_blank" rel="noopener noreferrer">Unsplash</a>
                        </p>
                      </div>

                      <template v-if="!checking && !reviewError && item.visit_start">
                        <strong>{{ item.visit_period }} {{ item.visit_start }}–{{ item.visit_end }} · 计划游览</strong>
                        <div class="cost-note">{{ item.hours_note }}</div>
                        <details v-if="item.weekly_hours" class="cost-note">
                          <summary>{{ item.hours_source ? '公告开放时间' : '高德常规开放时间' }}</summary>
                          {{ item.weekly_hours }}
                          <a v-if="item.hours_source" :href="item.hours_source" target="_blank" rel="noopener noreferrer">查看公告 ↗</a>
                        </details>
                        <a v-if="item.poi_id" :href="'https://uri.amap.com/marker?position=' + item.location.longitude + ',' + item.location.latitude + '&name=' + encodeURIComponent(item.official_name || item.name)"
                           target="_blank" rel="noopener noreferrer">在高德查看{{ item.official_name || item.name }} ↗</a>
                      </template>
                      <p v-if="item.ticket_basis" class="cost-note">
                        {{ item.ticket_basis }}
                        <a v-if="item.ticket_source" :href="item.ticket_source" target="_blank" rel="noopener noreferrer">查看票价依据</a>
                      </p>
                      <!-- 编辑模式下可编辑的字段 -->
                      <div v-if="editMode">
                        <p><strong>地址:</strong></p>
                        <a-input v-model:value="item.address" @change="item.custom_address = true; scheduleReview()" size="small" style="margin-bottom: 8px" />

                        <p><strong>游览时长(分钟):</strong></p>
                        <a-input-number v-model:value="item.visit_duration" @change="scheduleReview" :precision="0" :min="10" :max="480" size="small" style="width: 100%; margin-bottom: 8px" />

                        <p><strong>描述:</strong></p>
                        <a-textarea v-model:value="item.description" :rows="2" size="small" style="margin-bottom: 8px" />
                      </div>

                      <!-- 查看模式 -->
                      <div v-else>
                        <p><strong>地址:</strong> {{ item.address }}</p>
                        <p><strong>预计游览 {{ item.visit_duration }} 分钟</strong></p>
                        <p v-if="item.duration_basis" class="cost-note">
                          <a v-if="item.duration_source" :href="item.duration_source" target="_blank" rel="noopener noreferrer">{{ item.duration_basis }} ↗</a>
                          <template v-else>{{ item.duration_basis }}</template>
                        </p>
                        <p><strong>描述:</strong> {{ item.description }}</p>
                        <p v-if="item.rating"><strong>评分:</strong> {{ item.rating }}⭐</p>
                      </div>
                    </a-card>
                  </a-list-item>
                </template>
              </a-list>

              <!-- 酒店推荐 -->
              <a-divider v-if="day.hotel" orientation="left">🏨 {{ tripPlan.journey ? '本次住宿' : '每日往返酒店' }}</a-divider>
              <a-card v-if="day.hotel" size="small" class="hotel-card">
                <template #title>
                  <span class="hotel-title">{{ day.hotel.name }}</span>
                </template>
                <a-descriptions :column="2" size="small">
                  <a-descriptions-item label="地址">{{ day.hotel.address }}</a-descriptions-item>
                  <a-descriptions-item label="推荐档次">{{ day.hotel.type }}</a-descriptions-item>
                  <a-descriptions-item v-if="day.hotel.poi_id && day.hotel.location" label="位置">
                    <a :href="'https://uri.amap.com/marker?position=' + day.hotel.location.longitude + ',' + day.hotel.location.latitude + '&name=' + encodeURIComponent(day.hotel.name)"
                        target="_blank" rel="noopener noreferrer">在高德查看 ↗</a>
                  </a-descriptions-item>
                  <a-descriptions-item :label="tripPlan.journey ? '每间每晚' : '人均每晚预估'">{{ day.hotel.estimated_cost == null ? '待核价' : '¥' + day.hotel.estimated_cost }}</a-descriptions-item>
                  <a-descriptions-item v-if="day.hotel.rating" label="评分">{{ day.hotel.rating }}⭐</a-descriptions-item>
                  <a-descriptions-item v-if="day.hotel.distance && !checking && !reviewError" label="选址参考" :span="2">{{ day.hotel.distance }}</a-descriptions-item>
                </a-descriptions>
              </a-card>

              <a-divider v-if="day.meals.length" orientation="left">🍽️ 用餐推荐</a-divider>
              <div v-if="day.meals.length && (checking || reviewError)" class="review-state">
                {{ checking ? '正在更新用餐推荐…' : '用餐推荐暂未更新' }}
              </div>
              <template v-else-if="day.meals.length">
                <section v-for="(meal, index) in day.meals" :key="index" class="meal-block">
                  <div class="meal-heading">
                    <strong>{{ mealLabels[meal.type] || meal.name }} · {{ meal.area && meal.area !== '自行安排' ? '推荐在' + meal.area + '附近用餐' : '就近自选' }}</strong>
                    <span v-if="meal.estimated_cost != null">人均预留 ¥{{ meal.estimated_cost }}</span>
                  </div>
                  <div v-if="meal.business_area" class="meal-area">推荐商圈 · {{ meal.business_area }}</div>
                  <div v-if="meal.restaurants?.length" class="restaurant-list">
                    <article v-for="shop in meal.restaurants.slice(0, 3)" :key="shop.poi_id" class="restaurant">
                      <div class="shop-price">
                        <strong>{{ shop.per_person == null ? '人均待核实' : '人均约 ¥' + shop.per_person }}</strong>
                        <span v-if="shop.rating">★ 高德 {{ shop.rating.toFixed(1) }} 分</span>
                      </div>
                      <a :href="'https://uri.amap.com/marker?position=' + shop.location.longitude + ',' + shop.location.latitude + '&name=' + encodeURIComponent(shop.name)"
                        target="_blank" rel="noopener noreferrer">{{ shop.name }} ↗</a>
                      <div class="cost-note">
                        {{ shop.cuisine }} · 距用餐区域参考点 {{ distance(shop.distance_m) }}（直线）
                      </div>
                      <div v-if="!shop.hours" class="cost-note">营业时间待确认</div>
                      <div v-if="shop.address" class="cost-note">{{ shop.address }}</div>
                    </article>
                  </div>
                  <div v-else-if="meal.area && meal.area !== '自行安排'" class="cost-note">附近暂无合适的门店，可自行选择。</div>
                </section>
                <p v-if="day.meals.some(meal => meal.restaurants?.length)" class="cost-note">
                  门店仅供参考，可自由选择。用餐时间已预留，到店绕行请自行安排。
                </p>
              </template>

            </a-collapse-panel>
          </a-collapse>
        </a-card>

        <a-card id="weather" title="🌤️ 天气信息" :bordered="false" class="weather-section">
          <p class="cost-note">高德天气预报</p>
          <a-list :data-source="weatherByDay" :grid="{ gutter: 16, xs: 1, sm: 2, lg: 3 }">
            <template #renderItem="{ item }">
              <a-list-item>
                <a-card size="small" class="weather-card">
                  <div class="weather-date">{{ item.date }}</div>
                  <template v-if="item.forecast">
                    <div class="weather-info-row">
                      <span class="weather-icon">☀️</span>
                      <div>
                        <div class="weather-label">白天</div>
                        <div class="weather-value">
                          {{ item.forecast.day_weather }}
                          {{ item.forecast.day_temp == null ? '' : item.forecast.day_temp + '°C' }}
                        </div>
                      </div>
                    </div>
                    <div class="weather-info-row">
                      <span class="weather-icon">🌙</span>
                      <div>
                        <div class="weather-label">夜间</div>
                        <div class="weather-value">
                          {{ item.forecast.night_weather }}
                          {{ item.forecast.night_temp == null ? '' : item.forecast.night_temp + '°C' }}
                        </div>
                      </div>
                    </div>
                    <div v-if="item.forecast.wind_direction || item.forecast.wind_power" class="weather-wind">
                      💨 {{ item.forecast.wind_direction }} {{ item.forecast.wind_power }}
                    </div>
                  </template>
                  <p v-else class="cost-note">暂无该日预报</p>
                </a-card>
              </a-list-item>
            </template>
          </a-list>
        </a-card>
      </div>
    </div>

    <a-empty v-else description="没有找到旅行计划数据">
      <template #image>
        <div style="font-size: 80px;">🗺️</div>
      </template>
      <template #description>
        <span style="color: #999;">暂无旅行计划数据,请先创建行程</span>
      </template>
      <a-button type="primary" @click="goBack">返回首页创建行程</a-button>
    </a-empty>

    <!-- 回到顶部按钮 -->
    <a-back-top :visibility-height="300">
      <div class="back-top-button">
        ↑
      </div>
    </a-back-top>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { DownOutlined } from '@ant-design/icons-vue'
import AMapLoader from '@amap/amap-jsapi-loader'
import html2canvas from 'html2canvas'
import jsPDF from 'jspdf'
import { getAlternativePhoto, getAttractionPhotos, reviewTrip, replanTrip } from '@/services/api'
import JourneyFields from './JourneyFields.vue'
import PreferenceFields from './PreferenceFields.vue'
import JourneyResult from './JourneyResult.vue'
import { cleanJourney, validateStay, preferences, preparePreferences, checkPreferences, legPrice, routeCost, hasCurrentPhoto } from '@/journey'
import { currentTrip, saveTrip, openTrip } from '@/history'
import type { Attraction, Pace, DayPlan, HubPrompt, JourneyInput, PhotoCredit, TripPlan } from '@/types'

const router = useRouter()
const tripPlan = ref<TripPlan | null>(null)
const weatherByDay = computed(() => {
  const forecasts = new Map(tripPlan.value?.weather_info?.map(item => [item.date, item]))
  return (tripPlan.value?.days ?? []).map(({ date }) => ({ date, forecast: forecasts.get(date) }))
})
const editMode = ref(false)
const previousPlan = ref<TripPlan | null>(null)
const changes = ref('')
const newBudget = ref<number | null>(null)
const replanning = ref(false)
const regenerating = ref(false)
const replanError = ref('')
const replanHub = ref<HubPrompt>()
const replanStatus = ref('')
const replanProgress = ref(0)
let activeReplan: AbortController | undefined

const legacyHotel = computed(() => !!tripPlan.value?.days.some(d=>['用户已订','用户指定'].includes(d.hotel?.type || '')))
const companions = computed(() => {
 const req=tripPlan.value?.original_request
 return [...(req?.travelers || []),req?.custom?.travelers].filter(Boolean).join('、')
})
const draftPace = ref<Pace>('适中')
const draftPreferences = ref(preferences())
const draftJourney = ref<JourneyInput>()
const openReplan = () => {
  draftPace.value = tripPlan.value?.original_request?.pace ?? '适中'
  const j = tripPlan.value?.original_request?.journey
  draftPreferences.value = preferences(tripPlan.value?.original_request)
  draftJourney.value = j ? cleanJourney(j) : undefined
  changes.value = ''
  newBudget.value = tripPlan.value?.budget_limit ?? null
  replanHub.value = undefined
  replanError.value = ''
  replanning.value = true
}

function persist(plan: TripPlan) {
  if (!saveTrip(plan)) message.warning('已更新行程，但暂时无法保存到当前标签页的历史。')
}
const replacePlan = async (updated: TripPlan, restore = false) => {
  if (restore) openTrip(updated)
  else persist(updated)
  resetReview()
  map?.destroy()
  map = null
  tripPlan.value = updated
  activeDays.value = [0]
  usedPhotos.clear()
  photoReloads.clear()
  switchingPhotos.value.clear()
  photoHistory.clear()
  attractionPhotos.value.clear()
  photoCredits.value.clear()
  void loadAttractionPhotos()
  await nextTick()
  initMap()
}

const submitReplan = async () => {
  const current = tripPlan.value
  if (!current || regenerating.value || (!changes.value.trim() && !draftJourney.value)) return
  if (draftJourney.value) {
    replanError.value = validateStay(draftJourney.value, current.start_date, current.end_date) || checkPreferences(draftPreferences.value,draftJourney.value.no_stay)
    if (replanError.value) return
  }
  const controller = new AbortController()
  activeReplan = controller
  replanProgress.value = 0
  replanStatus.value = '正在准备行程'
  regenerating.value = true
  replanHub.value = undefined
  replanError.value = ''
  try {
    const updated = await replanTrip(current, changes.value.trim() || '按最新抵离时间、同行、交通、住宿和旅行偏好重新规划', newBudget.value, (percent, text) => {
      replanProgress.value = percent
      replanStatus.value = text
    }, controller.signal, draftJourney.value ? cleanJourney(draftJourney.value) : undefined, preparePreferences(draftPreferences.value, !!draftJourney.value?.no_stay), draftPace.value)
    if (controller.signal.aborted || tripPlan.value !== current) return
    previousPlan.value = current
    await replacePlan(updated)
    replanning.value = false
    message.success('行程已更新')
  } catch (error: any) {
    if (!controller.signal.aborted) {
      replanHub.value = error.hub
      replanError.value = (error.message || '规划暂时不可用，请重试。') + ' 原行程已保留。'
    }
  } finally {
    activeReplan = undefined
    regenerating.value = false
  }
}

const restorePlan = async () => {
  if (previousPlan.value) await replacePlan(previousPlan.value, true)
  previousPlan.value = null
}
const originalPlan = ref<TripPlan | null>(null)
const attractionPhotos = ref(new Map<string, string[]>())
const photoCredits = ref(new Map<string, PhotoCredit>())
const activeSection = ref('overview')
const activeDays = ref<number[]>([0]) // 默认展开第一天
let map: any = null

onMounted(async () => {
  const saved = currentTrip()
  if (saved) {
    if (saved.original_request?.journey) {
      saved.original_request.journey = cleanJourney(saved.original_request.journey)
    }
    tripPlan.value = saved
    // 加载景点图片
    void loadAttractionPhotos()
    // 等待DOM渲染完成后初始化地图
    await nextTick()
    initMap()
  }
})

const goBack = () => {
  router.push('/')
}

// 滚动到指定区域
const scrollToSection = ({ key }: { key: string }) => {
  activeSection.value = key
  const element = document.getElementById(key)
  if (element) {
    element.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

// 切换编辑模式
const toggleEditMode = () => {
  if(legacyHotel.value) {
    message.warning('旧行程包含自选酒店，请先重新规划以获取推荐酒店。')
    return
  }
  editMode.value = true
  // 保存原始数据用于取消编辑
  originalPlan.value = JSON.parse(JSON.stringify(tripPlan.value))
  scheduleReview()
  message.info('进入编辑模式')
}

const checking = ref(false)
const reviewError = ref('')
const money = (amount: number) => Number(amount.toFixed(2))
const pendingTickets = computed(() => tripPlan.value?.days.flatMap(d => d.attractions)
  .filter(a => !a.ticket_source && a.category !== '公共商圈').map(a => a.name) || [])
const ticketTotal = (day: DayPlan) => {
  const total = day.attractions.reduce((sum, a) => sum + (a.ticket_price ?? 0), 0)
  return total ? '¥' + total : day.attractions.every(a => a.ticket_source || a.category === '公共商圈') ? '¥0' : '票价待核实'
}
let revision = 0
let timer: ReturnType<typeof setTimeout>

const duration = (minutes: number) => {
  const h = Math.floor(minutes / 60)
  return [h && h + ' 小时', minutes % 60 && (minutes % 60) + ' 分钟'].filter(Boolean).join(' ') || '0 分钟'
}
const timeBreakdown = (day: DayPlan) => {
  const visits = day.attractions.reduce((total, stop) => total + stop.visit_duration, 0)
  const travel = day.legs.reduce((total, leg) => total + leg.minutes, 0)
  const waiting = day.wait_minutes || 0
  return '游览 ' + duration(visits) + ' · 交通 ' + duration(travel)
    + (waiting ? ' · 等候及自由时间 ' + duration(waiting) : '')
}
const mealLabels = { breakfast: '早餐', lunch: '午餐', dinner: '晚餐', snack: '小吃' }
const distance = (meters: number) => meters < 1000 ? meters + ' 米' : (meters / 1000).toFixed(1) + ' 公里'

const resetReview = () => {
  revision++
  clearTimeout(timer)
  checking.value = false
  reviewError.value = ''
}

onUnmounted(() => {
  activeReplan?.abort()
  resetReview()
  map?.destroy()
})

// 连续调整时只接收最后一次核算结果。保存前不覆盖已存好的行程。
const scheduleReview = () => {
  resetReview()
  const version = revision
  checking.value = true
  timer = setTimeout(async () => {
    const plan = tripPlan.value
    if (!plan) return
    try {
      const updated = await reviewTrip(plan)
      if (version !== revision) return
      plan.adjustments = updated.adjustments
      plan.overall_suggestions = updated.overall_suggestions
      plan.journey = updated.journey
      plan.weather_info = updated.weather_info
      plan.budget = updated.budget
      plan.hotel_nights = updated.hotel_nights
      plan.review_issues = updated.review_issues
      updated.days.forEach((day, i) => {
        const draft = plan.days[i]
        draft.legs = day.legs
        draft.meals = day.meals
        draft.used_minutes = day.used_minutes
        draft.meal_minutes = day.meal_minutes
        draft.wait_minutes = day.wait_minutes
        draft.start_time = day.start_time
        draft.end_time = day.end_time
        draft.weather_note = day.weather_note
        draft.available_minutes = day.available_minutes
        draft.description = day.description
        draft.hotel = day.hotel
        draft.accommodation = day.accommodation
        day.attractions.forEach((item, j) => {
          draft.attractions[j].visit_period = item.visit_period
          draft.attractions[j].visit_start = item.visit_start
          draft.attractions[j].visit_end = item.visit_end
          draft.attractions[j].visit_duration = item.visit_duration
          draft.attractions[j].duration_basis = item.duration_basis
          draft.attractions[j].duration_source = item.duration_source
          draft.attractions[j].hours_note = item.hours_note
          draft.attractions[j].weekly_hours = item.weekly_hours
          draft.attractions[j].hours_source = item.hours_source
          draft.attractions[j].location = item.location
          draft.attractions[j].ticket_price = item.ticket_price
          draft.attractions[j].ticket_basis = item.ticket_basis
          draft.attractions[j].ticket_source = item.ticket_source
        })
      })
    } catch (error: any) {
      if (version === revision) reviewError.value = error.message
    } finally {
      if (version === revision) checking.value = false
    }
  }, 350)
}

const saveChanges = () => {
  const plan = tripPlan.value
  if (!plan || checking.value || reviewError.value || plan.review_issues?.length) return
  persist(plan)
  editMode.value = false
  originalPlan.value = null
  message.success('修改已保存')
  map?.destroy()
  nextTick(initMap)
}

// 取消编辑
const cancelEdit = () => {
  resetReview()
  if (originalPlan.value) {
    tripPlan.value = JSON.parse(JSON.stringify(originalPlan.value))
  }
  editMode.value = false
  message.info('已取消编辑')
}

// 删除景点
const deleteAttraction = (dayIndex: number, attrIndex: number) => {
  if (!tripPlan.value) return

  const day = tripPlan.value.days[dayIndex]
  if (day.attractions.length <= 1 && !tripPlan.value.journey) {
    message.warning('每天至少需要保留一个景点')
    return
  }

  day.attractions.splice(attrIndex, 1)
  scheduleReview()
  message.success('景点已删除')
}

// 移动景点顺序
const moveAttraction = (dayIndex: number, attrIndex: number, direction: 'up' | 'down') => {
  if (!tripPlan.value) return

  const day = tripPlan.value.days[dayIndex]
  const attractions = day.attractions

  if (direction === 'up' && attrIndex > 0) {
    [attractions[attrIndex], attractions[attrIndex - 1]] = [attractions[attrIndex - 1], attractions[attrIndex]]
  } else if (direction === 'down' && attrIndex < attractions.length - 1) {
    [attractions[attrIndex], attractions[attrIndex + 1]] = [attractions[attrIndex + 1], attractions[attrIndex]]
  }
  scheduleReview()
}

// 按景点去重，避免不同景点共用一张照片。
const usedPhotos = new Map<string, string>()
const photoReloads = new Set<string>()
const switchingPhotos = ref(new Map<string, symbol>())
const photoHistory = new Map<string, string[]>()
const photoKey = (url: string) => url.split('?')[0]

function setPhotos(name: string, photos: string[], credit?: PhotoCredit | null) {
  const available = photos.filter(url => !usedPhotos.has(photoKey(url)) || usedPhotos.get(photoKey(url)) === name)
  if (available.length) {
    const current = photoKey(available[0])
    usedPhotos.set(current, name)
    photoHistory.set(name, [...(photoHistory.get(name) ?? []).filter(url => url !== current), current].slice(-16))
    if (credit) photoCredits.value.set(name, credit)
    else photoCredits.value.delete(name)
  }
  attractionPhotos.value.set(name, available)
}

async function swapPhoto(item: Attraction) {
  const plan = tripPlan.value
  const name = item.name
  if (!plan || switchingPhotos.value.has(name)) return
  const task = Symbol()
  switchingPhotos.value.set(name, task)
  const active = () => tripPlan.value === plan && switchingPhotos.value.get(name) === task
  try {
    const seen = photoHistory.get(name) ?? []
    const occupied = [...usedPhotos].filter(([, owner]) => owner !== name).map(([url]) => url)
    const exclude = [...seen.slice().reverse(), ...occupied].slice(0, 24)
    const { photos, credit } = await getAlternativePhoto(plan.city, item.official_name || name, exclude)
    if (!active()) return
    const next = photos.find(url => !seen.includes(photoKey(url)) && !usedPhotos.has(photoKey(url)))
    if (!next || !credit) {
      message.info('暂未找到这个景点的其他照片。')
      return
    }
    const preview = new Image()
    preview.referrerPolicy = 'no-referrer'
    preview.src = next
    await preview.decode()
    if (active() && !usedPhotos.has(photoKey(next))) setPhotos(name, [next], credit)
  } catch {
    if (active()) message.info('这次未能换图，请稍后再试。')
  } finally {
    if (switchingPhotos.value.get(name) === task) switchingPhotos.value.delete(name)
  }
}

async function reloadPhoto(name: string, exclude = '', retry = false, official = name) {
  const plan = tripPlan.value
  if (!plan) return
  attractionPhotos.value.delete(name)
  const { photos, credit } = await getAttractionPhotos(plan.city, official, exclude, retry)
    .catch(() => ({ photos: [], credit: undefined }))
  if (tripPlan.value === plan) setPhotos(name, photos, credit)
}

async function loadAttractionPhotos() {
  const plan = tripPlan.value
  if (!plan) return
  const unique = new Map(plan.days.flatMap(day => day.attractions.map(item => [item.name, item] as const)))
  const missing: {name: string; official: string; exclude: string}[] = []
  for (const item of unique.values()) {
    const verified = hasCurrentPhoto(plan.city, item)
    if (verified && item.photos?.length) {
      setPhotos(item.name, item.photos, item.photo_credit)
      if (attractionPhotos.value.get(item.name)?.length) continue
    }
    attractionPhotos.value.delete(item.name)
    missing.push({ name: item.name, official: item.official_name || item.name, exclude: verified ? item.photos?.[0] ?? '' : '' })
  }
  // 已有照片直接显示。缺图景点分批补查，避免集中请求外部服务。
  for (let i = 0; i < missing.length && tripPlan.value === plan; i += 2) {
    await Promise.all(missing.slice(i, i + 2).map(({ name, official, exclude }) => reloadPhoto(name, exclude, false, official)))
  }
}

function handleImageError(name: string, event: Event) {
  const photos = attractionPhotos.value.get(name)
  if (!photos?.length || photos[0] !== (event.target as HTMLImageElement).getAttribute('src')) return
  setPhotos(name, photos.slice(1), photoCredits.value.get(name))
  if (!attractionPhotos.value.get(name)?.length && !photoReloads.has(name)) {
    photoReloads.add(name)
    void reloadPhoto(name, photos[0])
  }
}

const mapImage = (canvas: HTMLCanvasElement) => {
  try {
    return canvas.toDataURL('image/png')
  } catch {
    message.warning('浏览器限制地图截图，将导出其余内容。')
    return ''
  }
}

// 导出为图片
const exportAsImage = async () => {
  try {
    message.loading({ content: '正在生成图片...', key: 'export', duration: 0 })

    const element = document.querySelector('.main-content') as HTMLElement
    if (!element) {
      throw new Error('未找到内容元素')
    }

    // 创建一个独立的容器
    const exportContainer = document.createElement('div')
    exportContainer.style.width = element.offsetWidth + 'px'
    exportContainer.style.backgroundColor = '#f5f7fa'
    exportContainer.style.padding = '20px'

    // 复制所有内容
    exportContainer.innerHTML = element.innerHTML
    exportContainer.querySelectorAll<HTMLElement>('.ant-collapse-content').forEach(panel => {
      panel.classList.remove('ant-collapse-content-hidden')
      panel.style.display = 'block'
    })

    // 处理地图截图
    const mapContainer = document.getElementById('amap-container')
    if (mapContainer && map) {
      const mapCanvas = mapContainer.querySelector('canvas')
      if (mapCanvas) {
        const mapSnapshot = mapImage(mapCanvas)
        const exportMapContainer = exportContainer.querySelector('#amap-container')
        if (exportMapContainer && mapSnapshot) {
          exportMapContainer.innerHTML = `<img src="${mapSnapshot}" style="width:100%;height:100%;object-fit:cover;" />`
        }
      }
    }

    // 移除所有ant-card类,替换为纯div
    const cards = exportContainer.querySelectorAll('.ant-card')
    cards.forEach((card) => {
      const cardEl = card as HTMLElement
      try {
        cardEl.className = '' // 移除所有类
        cardEl.style.setProperty('background-color', '#ffffff')
        cardEl.style.setProperty('border-radius', '12px')
        cardEl.style.setProperty('box-shadow', '0 4px 12px rgba(0, 0, 0, 0.1)')
        cardEl.style.setProperty('margin-bottom', '20px')
        cardEl.style.setProperty('overflow', 'hidden')
      } catch (err) {
        console.error('设置卡片样式失败:', err)
      }
    })

    // 处理卡片头部
    const cardHeads = exportContainer.querySelectorAll('.ant-card-head')
    cardHeads.forEach((head) => {
      const headEl = head as HTMLElement
      try {
        headEl.style.setProperty('background-color', '#667eea')
        headEl.style.setProperty('color', '#ffffff')
        headEl.style.setProperty('padding', '16px 24px')
        headEl.style.setProperty('font-size', '18px')
        headEl.style.setProperty('font-weight', '600')
      } catch (err) {
        console.error('设置卡片头部样式失败:', err)
      }
    })

    // 处理卡片内容
    const cardBodies = exportContainer.querySelectorAll('.ant-card-body')
    cardBodies.forEach((body) => {
      const bodyEl = body as HTMLElement
      bodyEl.style.setProperty('background-color', '#ffffff')
      bodyEl.style.setProperty('padding', '24px')
    })

    // 处理酒店卡片头部
    const hotelCards = exportContainer.querySelectorAll('.hotel-card')
    hotelCards.forEach((card) => {
      const head = card.querySelector('.ant-card-head') as HTMLElement
      if (head) {
        head.style.setProperty('background-color', '#1976d2')
      }
      (card as HTMLElement).style.setProperty('background-color', '#e3f2fd')
    })

    // 处理天气卡片
    const weatherCards = exportContainer.querySelectorAll('.weather-card')
    weatherCards.forEach((card) => {
      (card as HTMLElement).style.setProperty('background-color', '#e0f7fa')
    })

    // 处理预算总计
    const budgetTotal = exportContainer.querySelector('.budget-total')
    if (budgetTotal) {
      const el = budgetTotal as HTMLElement
      el.style.setProperty('background-color', '#667eea')
      el.style.setProperty('color', '#ffffff')
      el.style.setProperty('padding', '20px')
      el.style.setProperty('border-radius', '12px')
      el.style.setProperty('margin-bottom', '20px')
    }

    // 处理预算项
    const budgetItems = exportContainer.querySelectorAll('.budget-item')
    budgetItems.forEach((item) => {
      const el = item as HTMLElement
      el.style.setProperty('background-color', '#f5f7fa')
      el.style.setProperty('padding', '16px')
      el.style.setProperty('border-radius', '8px')
      el.style.setProperty('margin-bottom', '12px')
    })

    // 添加到body(隐藏)
    exportContainer.style.position = 'absolute'
    exportContainer.style.left = '-9999px'
    document.body.appendChild(exportContainer)

    const canvas = await html2canvas(exportContainer, {
      backgroundColor: '#f5f7fa',
      scale: Math.min(2, 30000 / Math.max(1, exportContainer.scrollHeight)),
      logging: false,
      useCORS: true,
      allowTaint: false,
      imageTimeout: 8000
    }).finally(() => exportContainer.remove())

    // 转换为图片并下载
    const link = document.createElement('a')
    link.download = `旅行计划_${tripPlan.value?.city}_${new Date().getTime()}.png`
    link.href = canvas.toDataURL('image/png')
    link.click()

    message.success({ content: '图片导出成功!', key: 'export' })
  } catch (error: any) {
    console.error('导出图片失败:', error)
    message.error({ content: `导出图片失败: ${error.message}`, key: 'export' })
  }
}

// 导出为PDF
const exportAsPDF = async () => {
  try {
    message.loading({ content: '正在生成PDF...', key: 'export', duration: 0 })

    const element = document.querySelector('.main-content') as HTMLElement
    if (!element) {
      throw new Error('未找到内容元素')
    }

    // 创建一个独立的容器
    const exportContainer = document.createElement('div')
    exportContainer.style.width = element.offsetWidth + 'px'
    exportContainer.style.backgroundColor = '#f5f7fa'
    exportContainer.style.padding = '20px'

    // 复制所有内容
    exportContainer.innerHTML = element.innerHTML
    exportContainer.querySelectorAll<HTMLElement>('.ant-collapse-content').forEach(panel => {
      panel.classList.remove('ant-collapse-content-hidden')
      panel.style.display = 'block'
    })

    // 处理地图截图
    const mapContainer = document.getElementById('amap-container')
    if (mapContainer && map) {
      const mapCanvas = mapContainer.querySelector('canvas')
      if (mapCanvas) {
        const mapSnapshot = mapImage(mapCanvas)
        const exportMapContainer = exportContainer.querySelector('#amap-container')
        if (exportMapContainer && mapSnapshot) {
          exportMapContainer.innerHTML = `<img src="${mapSnapshot}" style="width:100%;height:100%;object-fit:cover;" />`
        }
      }
    }

    // 移除所有ant-card类,替换为纯div
    const cards = exportContainer.querySelectorAll('.ant-card')
    cards.forEach((card) => {
      const cardEl = card as HTMLElement
      try {
        cardEl.className = ''
        cardEl.style.setProperty('background-color', '#ffffff')
        cardEl.style.setProperty('border-radius', '12px')
        cardEl.style.setProperty('box-shadow', '0 4px 12px rgba(0, 0, 0, 0.1)')
        cardEl.style.setProperty('margin-bottom', '20px')
        cardEl.style.setProperty('overflow', 'hidden')
      } catch (err) {
        console.error('设置卡片样式失败:', err)
      }
    })

    // 处理卡片头部
    const cardHeads = exportContainer.querySelectorAll('.ant-card-head')
    cardHeads.forEach((head) => {
      const headEl = head as HTMLElement
      try {
        headEl.style.setProperty('background-color', '#667eea')
        headEl.style.setProperty('color', '#ffffff')
        headEl.style.setProperty('padding', '16px 24px')
        headEl.style.setProperty('font-size', '18px')
        headEl.style.setProperty('font-weight', '600')
      } catch (err) {
        console.error('设置卡片头部样式失败:', err)
      }
    })

    // 处理卡片内容
    const cardBodies = exportContainer.querySelectorAll('.ant-card-body')
    cardBodies.forEach((body) => {
      const bodyEl = body as HTMLElement
      bodyEl.style.setProperty('background-color', '#ffffff')
      bodyEl.style.setProperty('padding', '24px')
    })

    // 处理酒店卡片头部
    const hotelCards = exportContainer.querySelectorAll('.hotel-card')
    hotelCards.forEach((card) => {
      const head = card.querySelector('.ant-card-head') as HTMLElement
      if (head) {
        head.style.setProperty('background-color', '#1976d2')
      }
      (card as HTMLElement).style.setProperty('background-color', '#e3f2fd')
    })

    // 处理天气卡片
    const weatherCards = exportContainer.querySelectorAll('.weather-card')
    weatherCards.forEach((card) => {
      (card as HTMLElement).style.setProperty('background-color', '#e0f7fa')
    })

    // 处理预算总计
    const budgetTotal = exportContainer.querySelector('.budget-total')
    if (budgetTotal) {
      const el = budgetTotal as HTMLElement
      el.style.setProperty('background-color', '#667eea')
      el.style.setProperty('color', '#ffffff')
      el.style.setProperty('padding', '20px')
      el.style.setProperty('border-radius', '12px')
      el.style.setProperty('margin-bottom', '20px')
    }

    // 处理预算项
    const budgetItems = exportContainer.querySelectorAll('.budget-item')
    budgetItems.forEach((item) => {
      const el = item as HTMLElement
      el.style.setProperty('background-color', '#f5f7fa')
      el.style.setProperty('padding', '16px')
      el.style.setProperty('border-radius', '8px')
      el.style.setProperty('margin-bottom', '12px')
    })

    // 添加到body(隐藏)
    exportContainer.style.position = 'absolute'
    exportContainer.style.left = '-9999px'
    document.body.appendChild(exportContainer)

    const canvas = await html2canvas(exportContainer, {
      backgroundColor: '#f5f7fa',
      scale: Math.min(2, 30000 / Math.max(1, exportContainer.scrollHeight)),
      logging: false,
      useCORS: true,
      allowTaint: false,
      imageTimeout: 8000
    }).finally(() => exportContainer.remove())

    // 逐页编码，避免每一页重复嵌入整幅长图。
    const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4', compress: true })
    const page = document.createElement('canvas')
    page.width = canvas.width
    const height = Math.floor(canvas.width * 281 / 194)
    for (let top = 0; top < canvas.height; top += height) {
      if (top) pdf.addPage()
      page.height = Math.min(height, canvas.height - top)
      const ctx = page.getContext('2d')
      if (!ctx) throw new Error('无法生成导出页面')
      ctx.drawImage(canvas, 0, top, canvas.width, page.height, 0, 0, page.width, page.height)
      pdf.addImage(page.toDataURL('image/jpeg', 0.9), 'JPEG', 8, 8, 194, page.height * 194 / page.width)
    }

    pdf.save(`旅行计划_${tripPlan.value?.city}_${new Date().getTime()}.pdf`)

    message.success({ content: 'PDF导出成功!', key: 'export' })
  } catch (error: any) {
    console.error('导出PDF失败:', error)
    message.error({ content: `导出PDF失败: ${error.message}`, key: 'export' })
  }
}

const escapeMapText = (value: string) => {
  const node = document.createElement('span')
  node.textContent = value
  return node.innerHTML
}

// 初始化地图
const initMap = async () => {
  try {
    const securityJsCode = import.meta.env.VITE_AMAP_SECURITY_JS_CODE?.trim()
    if (securityJsCode) {
      window._AMapSecurityConfig = { securityJsCode }
    }
    const AMap = await AMapLoader.load({
      key: import.meta.env.VITE_AMAP_WEB_JS_KEY,  // 高德地图Web端(JS API) Key
      version: '2.0',
      plugins: ['AMap.Marker', 'AMap.Polyline', 'AMap.InfoWindow']
    })

    // 创建地图实例
    map = new AMap.Map('amap-container', {
      zoom: 12,
      center: [116.397128, 39.916527], // 默认中心点(北京)
      viewMode: '3D'
    })

    // 添加景点标记
    addAttractionMarkers(AMap)

  } catch (error) {
    console.error('地图加载失败:', error)
    message.error('地图加载失败')
  }
}

// 添加景点标记
const addAttractionMarkers = (AMap: any) => {
  if (!tripPlan.value) return

  const markers: any[] = []
  const allAttractions: any[] = []

  // 收集所有景点
  tripPlan.value.days.forEach((day, dayIndex) => {
    day.attractions.forEach((attraction, attrIndex) => {
      if (attraction.location && attraction.location.longitude && attraction.location.latitude) {
        allAttractions.push({
          ...attraction,
          dayIndex,
          attrIndex
        })
      }
    })
  })

  // 创建标记
  allAttractions.forEach((attraction) => {
    const marker = new AMap.Marker({
      position: [attraction.location.longitude, attraction.location.latitude],
      title: attraction.name,
      label: {
        content: `<div style="background: #4CAF50; color: white; padding: 4px 8px; border-radius: 4px; font-size: 12px;">${attraction.dayIndex + 1}日 · ${attraction.attrIndex + 1}</div>`,
        offset: new AMap.Pixel(0, -30)
      }
    })

    // 创建信息窗口
    const infoWindow = new AMap.InfoWindow({
      content: `
        <div style="padding: 10px;">
          <h4 style="margin: 0 0 8px 0;">${escapeMapText(attraction.name)}</h4>
          <p style="margin: 4px 0;"><strong>地址:</strong> ${escapeMapText(attraction.address)}</p>
          <p style="margin: 4px 0;"><strong>游览时长:</strong> ${attraction.visit_duration}分钟</p>
          <p style="margin: 4px 0;"><strong>描述:</strong> ${escapeMapText(attraction.description)}</p>
          <p style="margin: 4px 0; color: #1890ff;"><strong>第${attraction.dayIndex + 1}天 景点${attraction.attrIndex + 1}</strong></p>
        </div>
      `,
      offset: new AMap.Pixel(0, -30)
    })

    // 点击标记显示信息窗口
    marker.on('click', () => {
      infoWindow.open(map, marker.getPosition())
    })

    markers.push(marker)
  })

  // 添加标记到地图
  const stay = tripPlan.value.journey
  const hubs = [stay?.arrival_place, stay?.departure_place].flatMap(point => point ? [point] : [])
  for (const {name,location,poi_id} of new Map(hubs.map(h => [h.poi_id,h])).values()) {
    const label = [stay?.arrival_place?.poi_id === poi_id ? '抵达' : '', stay?.departure_place?.poi_id === poi_id ? '离开' : ''].filter(Boolean).join(' / ')
    markers.push(new AMap.Marker({position: [location.longitude, location.latitude], title: name,
      label: {content: label, offset: new AMap.Pixel(0, -30)}}))
  }
  if (markers.length) map.add(markers)

  const hotels = new Set<string>()
  for (const { hotel } of tripPlan.value.days) {
    if (!hotel?.location || hotels.has(hotel.name)) continue
    hotels.add(hotel.name)
    const marker = new AMap.Marker({
      position: [hotel.location.longitude, hotel.location.latitude],
      title: hotel.name,
      label: { content: stay ? '酒店' : '酒店 · 起终点', offset: new AMap.Pixel(0, -30) }
    })
    markers.push(marker)
    map.add(marker)
  }

  // 自动调整视野以包含所有标记
  if (markers.length > 0) {
    map.setFitView(markers)
  }

  // 绘制路线
  // 用与路段相同的端点按日画顺序示意线，里程由后端高德路线返回。
  const days = tripPlan.value.days
  days.forEach((day, i) => {
    const origin = tripPlan.value?.hotel_nights ? day.hotel : days[i - 1]?.hotel
    const points = [...hubs, day.hotel, ...day.attractions, ...days.map(d => d.hotel)]
    const legs = stay
      ? stay.events.flatMap(e => e.start.startsWith(day.date) && e.leg ? [e.leg] : [])
      : day.legs
    const stops = stay
      ? [...legs.map(leg => leg.origin), legs[legs.length - 1]?.destination].map(name => points.find(p => p?.name === name))
      : [origin, ...day.attractions, day.hotel]
    const path = stops.flatMap(stop => stop?.location
      ? [[stop.location.longitude, stop.location.latitude]] : [])
    if (path.length < 2) return
    const polyline = new AMap.Polyline({
      path: path,
      strokeColor: ['#1677ff', '#7a45be', '#00866a', '#d46417'][i % 4],
      strokeWeight: 4,
      strokeOpacity: 0.8,
      strokeStyle: 'solid',
      showDir: true // 显示方向箭头
    })

    map.add(polyline)
  })
}
</script>

<style scoped>
.review-state, .leg-list {
  padding: 14px 18px;
  margin: 12px 0;
  border-radius: 10px;
  background: #eef6ff;
  color: #24496d;
}
.leg, .leg-totals, .limit-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
}
.leg { border-bottom: 1px solid #d6e4f5; }
.directions { margin: 10px 0 2px 5px; padding-left: 14px; border-left: 2px solid #aac7e8; }
.ride { margin: 6px 0; }
.line-name { display: inline-block; padding: 1px 8px; border-radius: 5px; color: white; background: #225b9d; font-weight: 600; }
.stations { margin-top: 5px; font-weight: 500; }
.walk { font-size: 13px; color: #526379; margin: 5px 0; }
.leg > strong { white-space: nowrap; }
.leg-totals, .limit-row { font-weight: 600; flex-wrap: wrap; color: #2459a6; }
.meal-block { margin: 16px 0; break-inside: avoid; }
.meal-heading, .shop-price {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-bottom: 8px;
}
.meal-heading { color: #24496d; font-size: 15px; }
.meal-area { margin-bottom: 10px; color: #526379; font-size: 14px; }
.restaurant-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr)); gap: 10px; }
.restaurant { padding: 12px; border: 1px solid #dce4ed; border-radius: 10px; background: white; overflow-wrap: anywhere; }
.restaurant a { font-weight: 600; color: #215594; }
.shop-price span { font-size: 13px; color: #8a5200; font-weight: 600; }
.weather-section { margin-top: 20px; }
.cost-note { font-size: 13px; color: #526379; margin-top: 5px; }
.excess { color: #b42318; }

.result-container {
  min-height: 100vh;
  background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
  padding: 40px 20px;
}

.page-header {
  max-width: 1200px;
  margin: 0 auto 30px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  animation: fadeInDown 0.6s ease-out;
}

.back-button {
  border-radius: 8px;
  font-weight: 500;
}

/* 内容布局 */
.content-wrapper {
  max-width: 1400px;
  margin: 0 auto;
  display: flex;
  gap: 24px;
}

.side-nav {
  width: 240px;
  flex-shrink: 0;
}

.side-nav :deep(.ant-menu) {
  border-radius: 12px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
  background: white;
}

.side-nav :deep(.ant-menu-item) {
  margin: 4px 8px;
  border-radius: 8px;
  transition: all 0.3s ease;
}

.side-nav :deep(.ant-menu-item-selected) {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
}

.side-nav :deep(.ant-menu-item:hover) {
  background: rgba(102, 126, 234, 0.1);
}

.main-content {
  flex: 1;
  min-width: 0;
}

/* 景点图片样式 */
.photo-actions { display: flex; align-items: center; gap: 8px 12px; flex-wrap: wrap; margin: 8px 0; }
.photo-actions .photo-credit { margin: 0; }

.attraction-image-wrapper {
  position: relative;
  margin-bottom: 12px;
  border-radius: 8px;
  overflow: hidden;
}

.attraction-image {
  width: 100%;
  display: block;
  height: auto;
  max-height: 390px;
  object-fit: contain;
  background: #f1f4f8;
}

.attraction-placeholder {
  height: 200px;
  display: grid;
  place-items: center;
  background: #f1f4f8;
  color: #526379;
}

.photo-credit {
  font-size: 12px;
  color: #526379;
  margin: 4px 0 8px;
}

.attraction-badge {
  position: absolute;
  top: 12px;
  left: 12px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: bold;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.2);
}

.badge-number {
  font-size: 18px;
}

.price-tag {
  position: absolute;
  top: 12px;
  right: 12px;
  background: rgba(255, 77, 79, 0.9);
  color: white;
  padding: 4px 12px;
  border-radius: 12px;
  font-weight: bold;
  font-size: 14px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.2);
}

/* 天气卡片样式 */
.weather-card {
  background: linear-gradient(135deg, #e0f7fa 0%, #b2ebf2 100%);
  border: none !important;
  transition: all 0.3s ease;
}

.weather-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 8px 16px rgba(0, 0, 0, 0.15);
}

.weather-date {
  font-size: 16px;
  font-weight: bold;
  color: #00796b;
  margin-bottom: 12px;
  text-align: center;
}

.weather-info-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}

.weather-icon {
  font-size: 24px;
}

.weather-label {
  font-size: 12px;
  color: #666;
}

.weather-value {
  font-size: 16px;
  font-weight: 600;
  color: #00796b;
}

.weather-wind {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid rgba(0, 121, 107, 0.2);
  text-align: center;
  color: #00796b;
  font-size: 14px;
}

/* 回到顶部按钮 */
.back-top-button {
  width: 50px;
  height: 50px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
  font-weight: bold;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
  cursor: pointer;
  transition: all 0.3s ease;
}

.back-top-button:hover {
  transform: scale(1.1);
  box-shadow: 0 6px 16px rgba(0, 0, 0, 0.4);
}

/* 酒店卡片样式 */
.hotel-card {
  background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
  border: none !important;
}

.hotel-card :deep(.ant-card-head) {
  background: linear-gradient(135deg, #1976d2 0%, #1565c0 100%);
}

.hotel-title {
  color: white !important;
  font-weight: 600;
}

/* 顶部信息区布局 */
.top-info-section {
  display: flex;
  gap: 20px;
  margin-bottom: 20px;
}

.left-info {
  flex: 0 0 400px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.right-map {
  flex: 1;
}

/* 行程概览卡片 */
.overview-card {
  height: fit-content;
}

.overview-content {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.info-label {
  font-size: 14px;
  font-weight: 600;
  color: #666;
}

.info-value {
  font-size: 15px;
  color: #333;
  line-height: 1.6;
}

/* 预算卡片 */
.budget-card {
  height: fit-content;
}

.budget-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}

.budget-item {
  text-align: center;
  padding: 12px;
  background: linear-gradient(135deg, #f5f7fa 0%, #ffffff 100%);
  border-radius: 8px;
  border: 1px solid #e8e8e8;
}

.budget-label {
  font-size: 13px;
  color: #666;
  margin-bottom: 8px;
}

.budget-value {
  font-size: 20px;
  font-weight: 700;
  color: #1890ff;
}

.budget-total {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border-radius: 8px;
  color: white;
}

.total-label {
  font-size: 16px;
  font-weight: 600;
}

.total-value {
  font-size: 28px;
  font-weight: 700;
}

/* 地图卡片 */
.map-card {
  height: 100%;
  min-height: 500px;
}

.map-card :deep(.ant-card-body) {
  height: calc(100% - 57px);
  padding: 0;
}

/* 每日行程卡片 */
.days-card {
  margin-top: 20px;
}

.day-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
}

.day-title {
  font-size: 18px;
  font-weight: 600;
  color: #333;
}

.day-date {
  font-size: 14px;
  color: #999;
}

.day-info {
  margin-bottom: 20px;
  padding: 16px;
  background: linear-gradient(135deg, #f5f7fa 0%, #ffffff 100%);
  border-radius: 8px;
  border: 1px solid #e8e8e8;
}

.info-row {
  display: flex;
  gap: 12px;
  margin-bottom: 8px;
}

.info-row:last-child {
  margin-bottom: 0;
}

.info-row .label {
  font-weight: 600;
  color: #666;
  min-width: 100px;
}

.info-row .value {
  color: #333;
  flex: 1;
}

/* 卡片样式优化 */
:deep(.ant-card) {
  border-radius: 12px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.08);
  margin-bottom: 20px;
  transition: all 0.3s ease;
  animation: fadeInUp 0.6s ease-out;
}

:deep(.ant-card:hover) {
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
}

:deep(.ant-card-head) {
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  color: white !important;
  border-radius: 12px 12px 0 0;
  font-weight: 600;
}

:deep(.ant-card-head-title) {
  color: white !important;
  font-size: 18px;
}

:deep(.ant-card-head-title span) {
  color: white !important;
}

/* Collapse样式 */
:deep(.ant-collapse) {
  border: none;
  background: transparent;
}

:deep(.ant-collapse-item) {
  margin-bottom: 16px;
  border: 1px solid #e8e8e8;
  border-radius: 12px;
  overflow: hidden;
}

:deep(.ant-collapse-header) {
  background: linear-gradient(135deg, #f5f7fa 0%, #ffffff 100%);
  padding: 16px 20px !important;
  font-weight: 600;
}

:deep(.ant-collapse-content) {
  border-top: 1px solid #e8e8e8;
}

:deep(.ant-collapse-content-box) {
  padding: 20px;
}

/* 统计卡片样式 */
:deep(.ant-statistic-title) {
  font-size: 14px;
  color: #666;
  margin-bottom: 8px;
}

:deep(.ant-statistic-content) {
  font-size: 24px;
  font-weight: 600;
  color: #1890ff;
}

/* 景点卡片样式 */
:deep(.ant-list-item) {
  transition: all 0.3s ease;
}

:deep(.ant-list-item:hover) {
  transform: scale(1.02);
}

/* 动画 */
@keyframes fadeInDown {
  from {
    opacity: 0;
    transform: translateY(-20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes fadeInUp {
  from {
    opacity: 0;
    transform: translateY(20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

/* 响应式设计 */
@media (max-width: 768px) {
  .side-nav { display: none; }
  .top-info-section { flex-direction: column; }
  .left-info { flex: 1; }
  .right-map { height: 380px; flex: none; }
  .map-card { min-height: 0; }
  .day-header { flex-wrap: wrap; gap: 6px; }
  .leg { align-items: flex-start; }
  .result-container {
    padding: 20px 10px;
  }

  .page-header {
    flex-direction: column;
    gap: 16px;
  }
}
</style>

