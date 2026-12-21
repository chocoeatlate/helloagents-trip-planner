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
  ticket_price?: number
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
  cost: number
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

export interface TripFormData {
  journey?: JourneyInput | null
  city: string
  start_date: string
  end_date: string
  travel_days: number
  budget_limit?: number | null
  half_days: number[]
  travelers: string[]
  revisions?: string[]
  transportation: string
  accommodation: string
  preferences: string[]
  free_text_input: string
}

export interface TripPlanResponse {
  success: boolean
  message: string
  data?: TripPlan
}


export type Direction = 'out' | 'back'
export type Booking = {
  mode: string, origin: string, destination: string, number: string, seat: string,
  departure: string, arrival: string, fare?: number | null, booked: boolean, confirmed: boolean,
  advance?: number | null, claim?: number | null
}
export interface JourneyInput {
  origin: string
  address: string
  mode: string
  priority: string
  returning: boolean
  allow_drive: boolean
  no_stay: boolean
  parking: string
  people: number
  guests: number
  rooms: number
  extras: number
  leave: string | null
  latest: string | null
  back_after: string | null
  back_by: string | null
  from_station: string
  to_station: string
  from_code: string
  to_code: string
  out_id: string
  back_id: string
  outbound: Booking | null
  inbound: Booking | null
  stay: null | {
    name: string, start: string, end: string, nightly?: number | null, checkin: string | null, checkout: string | null,
    early_storage: boolean, late_storage: boolean, night_desk: boolean
  }
}
export interface Service {
  id: string, mode: string, number?: string, origin: string, destination: string, departure: string, arrival: string,
  fare: number | null, seat?: string, source: string, checked: string, status: string, minutes: number, distance?: number,
  fuel?: number, toll?: number | null, rest?: number, mapped_from?: string, mapped_to?: string,
  from_point?: Location, to_point?: Location
}
export type SearchResults = Partial<Record<Direction, {services: Service[], messages: string[], drive: boolean, checked: string}>>
export type Connection = {service: Service, start: string, end: string, point: {name: string, location: Location}}
export interface JourneyResult {
  out: Connection
  back: Connection | null
  notes: string[]
  windows: {本地开始:string,本地截止:string,允许景点:boolean}[]
  events: {start: string,end: string,title: string,basis: string,leg?: TravelLeg}[]
  generated: string
  checkin_day: string
  checkout_day: string
  costs: {
    subtotal: number, per_person: number, unknown: string[], status: string,
    lines: {label: string,group: number | null,each: number | null,basis: string}[]
  }
}
