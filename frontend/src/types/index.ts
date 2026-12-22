// 类型定义

export interface Location {
  longitude: number
  latitude: number
}

export interface PhotoCredit {
  photographer: string
  profile_url: string
}

export interface Attraction {
  name: string
  address: string
  location: Location
  visit_duration: number
  official_name?: string
  visit_period?: string
  visit_start?: string
  visit_end?: string
  weekly_hours?: string
  hours_source?: string
  hours_note?: string
  description: string
  category?: string
  rating?: number
  photos?: string[]
  photo_source?: string
  photo_verified?: boolean
  photo_credit?: PhotoCredit | null
  poi_id?: string
  custom_address?: boolean
  image_url?: string
  ticket_price?: number | null
  ticket_basis?: string
  ticket_source?: string | null
}

export interface Restaurant {
  poi_id: string
  name: string
  address: string
  location: Location
  distance_m: number
  cuisine: string
  rating?: number | null
  walk_round_trip_minutes?: number | null
  per_person?: number | null
  hours: string
}

export interface Meal {
  minutes?: number
  start_time?: string
  type: 'breakfast' | 'lunch' | 'dinner' | 'snack'
  area?: string
  allowance?: number
  business_area?: string
  restaurants?: Restaurant[]
  name: string
  address?: string
  location?: Location
  description?: string
  estimated_cost?: number | null
}

export interface Hotel {
  poi_id?: string
  poi_type?: string
  name: string
  address: string
  location?: Location
  price_range: string
  rating: string
  distance: string
  type: string
  estimated_cost?: number | null
}

export interface Budget {
  total_attractions: number
  total_hotels: number
  total_meals: number
  total_transportation: number
  total: number
}

export interface TransitRide {
  line: string
  departure: string
  arrival: string
  direction: string
  stops: number | null
  walk_before_m: number
}

export interface TravelLeg {
  queried_at?: string
  rides: TransitRide[]
  walk_after_m: number
  reference_time: string
  origin: string
  destination: string
  mode: string
  distance_m: number
  minutes: number
  cost: number | null
  vehicles?: number
  cost_basis: string
}

export interface DayPlan {
  date: string
  day_index: number
  description: string
  transportation: string
  accommodation: string
  hotel?: Hotel
  attractions: Attraction[]
  meals: Meal[]
  legs: TravelLeg[]
  available_minutes: number
  used_minutes: number
  wait_minutes: number
  meal_minutes: number
  start_time: string
  end_time: string
  weather_note: string
}

export interface WeatherInfo {
  date: string
  day_weather: string
  night_weather: string
  day_temp: number | null
  night_temp: number | null
  wind_direction: string
  wind_power: string
}

export interface TripPlan {
  journey?: JourneyResult | null
  original_request?: TripFormData
  city: string
  start_date: string
  end_date: string
  days: DayPlan[]
  weather_info: WeatherInfo[]
  overall_suggestions: string
  budget?: Budget
  budget_limit?: number | null
  hotel_nights: number
  adjustments: string[]
  review_issues: string[]
}

export type Pace = '轻松' | '适中' | '充实'

export interface CustomPreferences {
  travelers: string
  transportation: string
  accommodation: string
  preferences: string
  charter_daily: number | null
}
export interface Preferences {
  travelers: string[]
  transportation: string
  accommodation: string
  preferences: string[]
  custom: CustomPreferences
}

export interface TripFormData extends Preferences {
  pace?: Pace
  journey?: JourneyInput | null
  city: string
  start_date: string
  end_date: string
  travel_days: number
  budget_limit?: number | null
  revisions?: string[]
  free_text_input: string
}

export interface TripPlanResponse {
  success: boolean
  message: string
  data?: TripPlan
}


export interface HubPrompt {
  field: 'arrival' | 'departure'
  query: string
  options: { id: string; name: string; category: string; address: string }[]
}

export interface HotelPolicy {
  hotel_id: string
  before_checkin: boolean
  after_checkout: boolean
  checkin?: string | null
  checkout?: string | null
}

export interface JourneyInput {
  arrival_id?: string
  departure_id?: string
  policy?: HotelPolicy | null
  arrival_time: string
  departure_time: string
  arrival_place: string
  departure_place: string
  no_stay: boolean
  people: number
  guests: number
  rooms: number
}
export interface LocalPoint {
  name: string
  location: Location
  poi_id: string
  category: string
}
export interface JourneyResult {
  arrival: string
  departure: string
  arrival_place: LocalPoint | null
  departure_place: LocalPoint | null
  deadline: string
  sightseeing_until: string
  notes: string[]
  explanations?: string[]
  windows: {本地开始:string,本地截止:string,允许景点:boolean}[]
  events: {start: string,end: string,title: string,basis: string,leg?: TravelLeg}[]
  generated: string
  checkin_day: string | null
  checkout_day: string | null
  costs: {
    subtotal: number, per_person: number, unknown: string[], status: string,
    lines: {label: string,group: number | null,each: number | null,basis: string}[]
  }
}
