import type { Location, TripPlan } from '@/types'
import { exportAsset } from '@/services/api'

export const routeColors = ['#1677ff', '#7a45be', '#00866a', '#d46417']

export function dailyPaths(plan: TripPlan) {
  const { journey, days } = plan
  const hubs = [journey?.arrival_place, journey?.departure_place]
  const hotels = days.map(d => d.hotel)
  return days.map((day, i) => {
    const origin = plan.hotel_nights ? day.hotel : days[i - 1]?.hotel
    const points = [...hubs, day.hotel, ...day.attractions, ...hotels]
    const legs = journey
      ? journey.events.flatMap(e => e.start.startsWith(day.date) && e.leg ? [e.leg] : [])
      : day.legs
    const stops = journey
      ? [...legs.map(leg => leg.origin), legs[legs.length - 1]?.destination].map(name => points.find(p => p?.name === name))
      : [origin, ...day.attractions, day.hotel]
    return stops.flatMap(stop => stop?.location ? [stop.location] : [])
  })
}

type Point = { x: number; y: number }
type Pin = { location: Location; label: string; color: string }
type Projection = (location: Location) => Point

function mapPins(plan: TripPlan) {
  const pins: Pin[] = []
  const hotels = new Set<string>()
  plan.days.forEach((day, index) => {
    day.attractions.forEach((place, i) => {
      if (place.location) pins.push({
        location: place.location,
        label: (index + 1) + '日·' + (i + 1),
        color: routeColors[index % routeColors.length],
      })
    })
    const hotel = day.hotel
    if (hotel?.location && !hotels.has(hotel.name)) {
      hotels.add(hotel.name)
      pins.push({ location: hotel.location, label: '酒店', color: '#16544a' })
    }
  })
  const entry = plan.journey?.arrival_place
  const exit = plan.journey?.departure_place
  const shared = entry && exit && entry.poi_id === exit.poi_id
  if (entry) pins.push({ location: entry.location, label: shared ? '抵离' : '抵达', color: '#8b4932' })
  if (exit && !shared) pins.push({ location: exit.location, label: '离开', color: '#8b4932' })
  return pins
}

// WebGL 空画布也可以成功编码，先检查底图是否确实绘制完成。
function hasMapPixels(ctx: CanvasRenderingContext2D) {
  const { width, height } = ctx.canvas
  const sample = document.createElement('canvas').getContext('2d')!
  sample.drawImage(ctx.canvas, 0, 0, width, height, 0, 0, 40, 30)
  const pixels = sample.getImageData(0, 0, 40, 30).data
  const colors = new Set<number>()
  let opaque = 0
  for (let i = 0; i < pixels.length; i += 4) {
    if (pixels[i + 3] < 240) continue
    opaque++
    colors.add(pixels[i] * 65536 + pixels[i + 1] * 256 + pixels[i + 2])
  }
  return opaque > 900 && colors.size > 8
}

function liveBase(ctx: CanvasRenderingContext2D, map: any, pins: Pin[]): Projection | undefined {
  const container = document.getElementById('amap-container')
  if (!map || !container) return
  const bounds = container.getBoundingClientRect()
  if (!bounds.width || !bounds.height) return
  const scale = Math.min(2, 1600 / bounds.width)
  ctx.canvas.width = Math.round(bounds.width * scale)
  ctx.canvas.height = Math.round(bounds.height * scale)
  const project = (location: Location) => {
    const point = map.lngLatToContainer([location.longitude, location.latitude])
    return { x: point.x * scale, y: point.y * scale }
  }
  for (const pin of pins) {
    const { x, y } = project(pin.location)
    if (!Number.isFinite(x + y) || x < 0 || x > ctx.canvas.width || y < 0 || y > ctx.canvas.height) return
  }
  for (const layer of container.querySelectorAll('canvas')) {
    const rect = layer.getBoundingClientRect()
    if (!rect.width || !rect.height || getComputedStyle(layer).visibility === 'hidden') continue
    ctx.drawImage(layer, (rect.left - bounds.left) * scale, (rect.top - bounds.top) * scale,
      rect.width * scale, rect.height * scale)
  }
  if (hasMapPixels(ctx)) return project
}

// 高德静态图以中心点和缩放等级定位，按 Web Mercator 投影叠加同一批地点和示意线。
async function staticBase(ctx: CanvasRenderingContext2D, pins: Pin[]) {
  const project = (p: Location) => ({
    x: p.longitude / 360,
    y: -Math.asinh(Math.tan(p.latitude * Math.PI / 180)) / (2 * Math.PI),
  })
  const points = pins.map(p => project(p.location))
  const xs = points.map(p => p.x), ys = points.map(p => p.y)
  const left = Math.min(...xs), right = Math.max(...xs), top = Math.min(...ys), bottom = Math.max(...ys)
  const x = (left + right) / 2, y = (top + bottom) / 2
  const zoom = Math.max(1, Math.min(16, Math.floor(Math.log2(Math.min(770 / (right - left), 470 / (bottom - top)) / 256))))
  const pixels = 256 * 2 ** zoom
  ctx.canvas.width = 900
  ctx.canvas.height = 600
  let schematic = false
  try {
    const blob = await exportAsset('/api/map/export', {
      longitude: x * 360, latitude: Math.atan(Math.sinh(-2 * Math.PI * y)) * 180 / Math.PI, zoom,
    })
    const bitmap = await createImageBitmap(blob)
    ctx.drawImage(bitmap, 0, 0, 900, 600)
    bitmap.close()
  } catch {
    schematic = true
    ctx.fillStyle = '#edf4fb'
    ctx.fillRect(0, 0, 900, 600)
  }
  const position = (p: Location) => {
    const point = project(p)
    return { x: 450 + (point.x - x) * pixels, y: 300 + (point.y - y) * pixels }
  }
  return { position, schematic }
}

export async function exportMap(plan: TripPlan, map: any) {
  const pins = mapPins(plan)
  if (!pins.length) return null
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d')!
  let position: Projection | undefined
  let schematic = false
  try {
    position = liveBase(ctx, map, pins)
  } catch {
    // 画布受跨域限制或地图已销毁时，重设画布并改用静态底图。
  }
  if (!position) {
    const base = await staticBase(ctx, pins)
    position = base.position
    schematic = base.schematic
  }
  const project = position
  const size = Math.max(14, Math.round(canvas.width / 48))
  ctx.lineJoin = 'round'
  dailyPaths(plan).forEach((locations, i) => {
    ctx.beginPath()
    for (const location of locations) {
      const point = project(location)
      ctx.lineTo(point.x, point.y)
    }
    ctx.strokeStyle = routeColors[i % routeColors.length]
    ctx.lineWidth = Math.max(3, size / 5)
    ctx.stroke()
  })
  ctx.font = 'bold ' + size + 'px sans-serif'
  ctx.textBaseline = 'middle'
  ctx.textAlign = 'center'
  for (const pin of pins) {
    const { x, y } = project(pin.location)
    const width = ctx.measureText(pin.label).width + size
    const center = Math.max(width / 2, Math.min(canvas.width - width / 2, x))
    const top = y >= size * 2 ? y - size * 2 : y + size * 0.5
    ctx.fillStyle = pin.color
    ctx.beginPath()
    ctx.arc(x, y, size / 3, 0, Math.PI * 2)
    ctx.fill()
    ctx.fillRect(center - width / 2, top, width, size * 1.5)
    ctx.fillStyle = '#fff'
    ctx.fillText(pin.label, center, top + size * 0.75)
  }
  ctx.textAlign = 'left'
  ctx.fillStyle = 'rgba(255,255,255,.94)'
  const legend = schematic ? '地点分布示意 · 高德底图暂不可用' : '© 高德地图 · 连线表示游览顺序'
  ctx.fillRect(0, canvas.height - 2 * size, ctx.measureText(legend).width + size, 2 * size)
  ctx.fillStyle = '#233d59'
  ctx.fillText(legend, size / 2, canvas.height - size)
  return { url: canvas.toDataURL('image/png'), schematic }
}
