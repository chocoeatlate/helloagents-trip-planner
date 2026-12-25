"""数据模型定义"""

from typing import List, Optional
from pydantic import PrivateAttr, BaseModel, Field, field_validator, model_validator
from datetime import date
from typing import Literal, Annotated
from .journey import JourneyInput


# ============ 请求模型 ============

Traveler = Literal["独自出行", "朋友", "情侣", "家庭", "亲子", "有老人", "同事", "团队"]


def validate_travelers(travelers: list[Traveler], people: int):
    if "独自出行" in travelers and people != 1:
        raise ValueError("独自出行时人数应为 1 人")
    if people == 1 and set(travelers) - {"独自出行", "有老人"}:
        raise ValueError("结伴出行请填写至少 2 人")


Pace = Literal["轻松", "适中", "充实", "特种兵"]


Transport = Literal["公共交通", "自驾", "步行", "混合", "打车", "包车", "骑行", "其他"]
Note = Annotated[str, Field(max_length=160)]


class CustomPreferences(BaseModel):
    travelers: Note = ""
    transportation: Note = ""
    accommodation: Note = ""
    preferences: Note = ""
    charter_daily: float | None = Field(None, gt=0, le=10000000, allow_inf_nan=False, multiple_of=0.01,
                                         description="全团每日包车报价，元，未核价留空")

    @field_validator("travelers", "transportation", "accommodation", "preferences")
    @classmethod
    def clean(cls, value):
        return value.strip()


class PreferenceProfile(BaseModel):
    # 从自定义需求中提取的偏好，仅影响候选和排程，不能作为地点或服务的证明。
    sights: list[str] = Field(default_factory=list, max_length=4)
    hotels: list[str] = Field(default_factory=list, max_length=3)
    dining: list[str] = Field(default_factory=list, max_length=3)
    gentle: bool = False
    near_metro: bool = False
    transport: str = ""
    taxi_wait: int = Field(8,ge=1,le=120)


class TripRequest(BaseModel):
    """旅行规划请求"""
    _profile: PreferenceProfile = PrivateAttr(default_factory=PreferenceProfile)

    @property
    def local_mode(self):
        return self._profile.transport or self.transportation

    journey: JourneyInput | None = None
    pace: Pace = Field("适中", description="行程节奏")
    city: str = Field(..., description="目的地城市", example="北京")
    start_date: str = Field(..., description="抵达日期 YYYY-MM-DD", example="2025-06-01")
    end_date: str = Field(..., description="离开日期 YYYY-MM-DD", example="2025-06-03")
    travel_days: int = Field(..., description="旅行天数", ge=1, le=30, example=3)
    budget_limit: int | None = Field(None, gt=0, le=10000000, description="目的地人均预算上限（元）")
    travelers: list[Traveler] = Field(default_factory=list, description="同行类型")
    revisions: list[str] = Field(default_factory=list)
    custom: CustomPreferences = Field(default_factory=CustomPreferences)
    transportation: Transport = Field(..., description="市内交通方式", example="公共交通")
    accommodation: str = Field(..., description="住宿偏好", example="经济型酒店")
    preferences: List[str] = Field(default=[], description="旅行偏好标签", example=["历史文化", "美食"])
    free_text_input: Optional[str] = Field(default="", description="额外要求", example="希望多安排一些博物馆")

    @field_validator("pace")
    @classmethod
    def normalize_pace(cls, value):
        return "充实" if value == "特种兵" else value

    @model_validator(mode="before")
    @classmethod
    def same_day(cls,data):
        if isinstance(data,dict) and data.get('start_date') and data['start_date']==data.get('end_date'):
            journey=data.get('journey')
            if isinstance(journey,dict):
                return {**data,"journey":{**journey,"no_stay":True}}
        return data

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        city = value.strip()
        if not city:
            raise ValueError("请输入目的地城市")
        return city

    @model_validator(mode="after")
    def validate_dates(self):
        try:
            start = date.fromisoformat(self.start_date)
            end = date.fromisoformat(self.end_date)
        except ValueError:
            raise ValueError("日期格式应为 YYYY-MM-DD") from None
        if start.isoformat() != self.start_date or end.isoformat() != self.end_date:
            raise ValueError("日期格式应为 YYYY-MM-DD")
        if (end - start).days + 1 != self.travel_days:
            raise ValueError("旅行天数应与起止日期一致，且结束日期不得早于开始日期")
        if self.journey:
            if self.transportation == "其他" and not self.custom.transportation:
                raise ValueError("请填写其他市内交通方式")
            if self.accommodation == "其他" and not self.journey.no_stay and not self.custom.accommodation:
                raise ValueError("请填写其他住宿偏好")
            validate_travelers(self.travelers, self.journey.people)
            self.journey.bounds(self.start_date, self.end_date)
        return self

    class Config:
        json_schema_extra = {
            "example": {
                "city": "北京",
                "start_date": "2025-06-01",
                "end_date": "2025-06-03",
                "travel_days": 3,
                "journey": {"arrival_time": "10:00", "departure_time": "16:30"},
                "transportation": "公共交通",
                "accommodation": "经济型酒店",
                "preferences": ["历史文化", "美食"],
                "free_text_input": "希望多安排一些博物馆"
            }
        }


class DestinationRequest(TripRequest):
    """新规划必须填写抵离时刻。旧行程反序列化仍使用 TripRequest。"""
    journey: JourneyInput


class POISearchRequest(BaseModel):
    """POI搜索请求"""
    keywords: str = Field(..., description="搜索关键词", example="故宫")
    city: str = Field(..., description="城市", example="北京")
    citylimit: bool = Field(default=True, description="是否限制在城市范围内")


class RouteRequest(BaseModel):
    """路线规划请求"""
    origin_address: str = Field(..., description="起点地址", example="北京市朝阳区阜通东大街6号")
    destination_address: str = Field(..., description="终点地址", example="北京市海淀区上地十街10号")
    origin_city: Optional[str] = Field(default=None, description="起点城市")
    destination_city: Optional[str] = Field(default=None, description="终点城市")
    route_type: str = Field(default="walking", description="路线类型: walking/driving/transit/bicycling/taxi")


# ============ 响应模型 ============

class Location(BaseModel):
    """地理位置"""
    longitude: float = Field(..., description="经度")
    latitude: float = Field(..., description="纬度")


class PhotoCredit(BaseModel):
    photographer: str
    profile_url: str


class Attraction(BaseModel):
    """景点信息"""
    name: str = Field(..., description="景点名称")
    address: str = Field(default="", description="高德地址")
    location: Location | None = Field(None, description="检查员用高德记录补全坐标")
    visit_duration: int = Field(..., description="建议游览时间(分钟)")
    duration_basis: str = ""
    duration_source: str | None = None
    description: str = Field(..., description="景点描述")
    category: Optional[str] = Field(default="景点", description="景点类别")
    rating: Optional[float] = Field(default=None, description="评分")
    photos: Optional[List[str]] = Field(default_factory=list, description="景点图片URL列表")
    poi_id: Optional[str] = Field(default="", description="POI ID")
    custom_address: bool = False
    image_url: Optional[str] = Field(default=None, description="图片URL")
    photo_source: Optional[str] = None
    photo_verified: bool = False
    photo_revision: int = 0
    photo_credit: Optional[PhotoCredit] = None
    ticket_price: int | None = Field(None, ge=0, description="人均门票参考价，未核价为 null")
    ticket_basis: str = ""
    ticket_source: str | None = None
    official_name: str = ""
    poi_type: str = ""
    weekly_hours: str = ""
    daily_hours: dict[str, str] = Field(default_factory=dict, exclude=True)
    hours_source: str = ""
    hours_note: str = ""
    visit_period: str = ""
    visit_start: str = ""
    visit_end: str = ""
    exposure: str = "未知"


class Restaurant(BaseModel):
    poi_id: str
    name: str
    address: str
    location: Location
    distance_m: int
    cuisine: str
    rating: float | None = None
    per_person: int | None = None
    hours: str = ""
    business_area: str = ""


class Meal(BaseModel):
    """餐饮信息"""
    minutes: int = 0
    start_time: str = ""
    stop_index: int = 0
    type: str = Field(..., description="餐饮类型: breakfast/lunch/dinner/snack")
    name: str = Field(..., description="餐饮名称")
    address: Optional[str] = Field(default=None, description="地址")
    location: Optional[Location] = Field(default=None, description="经纬度坐标")
    description: Optional[str] = Field(default=None, description="描述")
    estimated_cost: int = Field(gt=0, description="预估费用(元)")
    allowance: int | None = Field(None, gt=0, description="规划时的单餐预留金额")
    area: str = ""
    restaurants: list[Restaurant] = Field(default_factory=list)
    business_area: str = ""


class Hotel(BaseModel):
    """酒店信息"""
    poi_id: str = ""
    poi_type: str = ""
    name: str = Field(..., description="酒店名称")
    address: str = Field(default="", description="酒店地址")
    location: Optional[Location] = Field(default=None, description="酒店位置")
    price_range: str = Field(default="", description="价格范围")
    rating: str = Field(default="", description="评分")
    distance: str = Field(default="", description="距离景点距离")
    center: Location | None = None
    type: str = Field(default="", description="酒店类型")
    estimated_cost: float | None = Field(ge=0, allow_inf_nan=False, description="推荐酒店每间每晚预估价格")


class TransitRide(BaseModel):
    line: str
    departure: str
    arrival: str
    direction: str = ""
    stops: int | None = None
    walk_before_m: int = 0


class TravelLeg(BaseModel):
    queried_at: str = ""
    origin: str
    destination: str
    mode: str
    distance_m: int
    minutes: int
    cost: float | None = Field(ge=0, allow_inf_nan=False)
    vehicles: int = Field(1, ge=1, le=50)
    cost_basis: str
    reference_time: str = ""
    rides: list[TransitRide] = Field(default_factory=list)
    walk_after_m: int = 0


class DayPlan(BaseModel):
    """单日行程"""
    date: str = Field(..., description="日期 YYYY-MM-DD")
    day_index: int = Field(..., description="第几天(从0开始)")
    description: str = Field(..., description="当日行程描述")
    transportation: str = Field(..., description="交通方式")
    accommodation: str | None = Field(None, description="每日出发和返回的酒店")
    hotel: Optional[Hotel] = Field(default=None, description="推荐酒店")
    economy_hotel: Optional[Hotel] = Field(default=None, exclude=True, description="初稿的低价备选")
    attractions: List[Attraction] = Field(default=[], description="景点列表")
    meals: List[Meal] = Field(default=[], description="餐饮列表")
    legs: list[TravelLeg] = Field(default_factory=list)
    available_minutes: int = 720
    require_periods: bool = Field(False, exclude=True)
    night_indoor: bool = Field(False, exclude=True)
    used_minutes: int = 0
    wait_minutes: int = 0
    meal_minutes: int = 0
    start_time: str = "09:00"
    end_time: str = ""
    weather_note: str = ""
    timing_issues: list[str] = Field(default_factory=list, exclude=True)


class WeatherInfo(BaseModel):
    """天气信息"""
    date: str = Field(..., description="日期 YYYY-MM-DD")
    source: str = "高德"
    day_weather: str = Field(default="", description="白天天气")
    night_weather: str = Field(default="", description="夜间天气")
    day_temp: Optional[int] = Field(default=None, description="白天温度")
    night_temp: Optional[int] = Field(default=None, description="夜间温度")
    wind_direction: str = Field(default="", description="风向")
    wind_power: str = Field(default="", description="风力")

    @field_validator('day_temp', 'night_temp', mode='before')
    @classmethod
    def parse_temperature(cls, v):
        """解析温度,移除°C等单位"""
        if isinstance(v, str):
            # 移除°C, ℃等单位符号
            v = v.replace('°C', '').replace('℃', '').replace('°', '').strip()
            try:
                return int(v)
            except ValueError:
                return None
        return v


class Budget(BaseModel):
    """预算信息"""
    total_attractions: int = Field(default=0, description="景点门票总费用")
    total_hotels: float = Field(default=0, description="酒店总费用")
    total_meals: int = Field(default=0, description="餐饮总费用")
    total_transportation: float = Field(default=0, description="交通总费用")
    total: float = Field(default=0, description="总费用")


class Constraints(BaseModel):
    profile: PreferenceProfile = Field(default_factory=PreferenceProfile)
    only_required: bool = False
    required: list[str] = Field(default_factory=list)
    excluded: list[str] = Field(default_factory=list)
    avoid_food: list[str] = Field(default_factory=list)
    min_places: int | None = Field(None, ge=1)
    max_places: int | None = Field(None, ge=1)


class TripPlan(BaseModel):
    """旅行计划"""
    city: str = Field(..., description="目的地城市")
    start_date: str = Field(..., description="开始日期")
    end_date: str = Field(..., description="结束日期")
    days: List[DayPlan] = Field(..., min_length=1, max_length=30, description="每日行程")
    budget_limit: int | None = Field(None, gt=0, le=10000000)
    journey: dict | None = None
    hotel_nights: int = Field(default=0, description="实际计费晚数")
    original_request: TripRequest | None = None
    constraints: Constraints = Field(default_factory=Constraints)
    adjustments: list[str] = Field(default_factory=list)
    review_issues: list[str] = Field(default_factory=list)
    weather_info: List[WeatherInfo] = Field(default=[], description="天气信息")
    overall_suggestions: str = Field(..., description="总体建议")
    budget: Optional[Budget] = Field(default=None, description="预算信息")


class ReplanRequest(BaseModel):
    custom: CustomPreferences | None = None
    transportation: Transport | None = None
    accommodation: str | None = None
    preferences: list[str] | None = None
    pace: Pace | None = None
    travelers: list[Traveler] | None = None
    plan: TripPlan
    journey: JourneyInput | None = None
    changes: str = Field(min_length=1, max_length=1500)
    budget_limit: int | None = Field(None, gt=0, le=10000000)

    @field_validator("pace")
    @classmethod
    def normalize_pace(cls, value):
        return TripRequest.normalize_pace(value)


class TripPlanResponse(BaseModel):
    """旅行计划响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: Optional[TripPlan] = Field(default=None, description="旅行计划数据")


class POIInfo(BaseModel):
    """POI信息"""
    id: str = Field(..., description="POI ID")
    name: str = Field(..., description="名称")
    type: str = Field(..., description="类型")
    address: str = Field(..., description="地址")
    location: Location = Field(..., description="经纬度坐标")
    tel: Optional[str] = Field(default=None, description="电话")


class POISearchResponse(BaseModel):
    """POI搜索响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: List[POIInfo] = Field(default=[], description="POI列表")


class RouteInfo(BaseModel):
    """路线信息"""
    queried_at: str = ""
    rides: list[TransitRide] = Field(default_factory=list)
    walk_after_m: int = 0
    fare: float | None = None
    tolls: float = 0
    distance: float = Field(..., description="距离(米)")
    duration: int = Field(..., description="时间(秒)")
    route_type: str = Field(..., description="路线类型")
    description: str = Field(..., description="路线描述")


class RouteResponse(BaseModel):
    """路线规划响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: Optional[RouteInfo] = Field(default=None, description="路线信息")


class WeatherResponse(BaseModel):
    """天气查询响应"""
    success: bool = Field(..., description="是否成功")
    message: str = Field(default="", description="消息")
    data: List[WeatherInfo] = Field(default=[], description="天气信息")


# ============ 错误响应 ============

class ErrorResponse(BaseModel):
    """错误响应"""
    success: bool = Field(default=False, description="是否成功")
    message: str = Field(..., description="错误消息")
    error_code: Optional[str] = Field(default=None, description="错误代码")
