import html2canvas from 'html2canvas'
import jsPDF from 'jspdf'
import type { TripPlan } from '@/types'
import { exportAsset } from '@/services/api'
import { exportMap } from '@/exportMap'

function encodePhoto(source: HTMLImageElement | ImageBitmap, width: number, height: number) {
  const image = document.createElement('canvas')
  const scale = Math.min(1, 1400 / width, 1100 / height)
  image.width = Math.max(1, Math.round(width * scale))
  image.height = Math.max(1, Math.round(height * scale))
  const ctx = image.getContext('2d')!
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, image.width, image.height)
  ctx.drawImage(source, 0, 0, image.width, image.height)
  return image.toDataURL('image/jpeg', 0.92)
}

async function photoData(image: HTMLImageElement) {
  try {
    await image.decode()
    return encodePhoto(image, image.naturalWidth, image.naturalHeight)
  } catch {
    // 跨域图片可以正常展示，却无法直接从页面画布读出像素。
    const blob = await exportAsset('/api/poi/photo/export', { url: image.src })
    const bitmap = await createImageBitmap(blob)
    try {
      return encodePhoto(bitmap, bitmap.width, bitmap.height)
    } finally {
      bitmap.close()
    }
  }
}

async function embedPhotos(source: HTMLElement, copy: HTMLElement) {
  const originals = source.querySelectorAll<HTMLImageElement>('img.attraction-image')
  const images = copy.querySelectorAll<HTMLImageElement>('img.attraction-image')
  let missing = copy.querySelectorAll('.attraction-placeholder').length
  let index = 0
  async function worker() {
    while (index < images.length) {
      const i = index++
      const image = images[i]
      try {
        image.src = await photoData(originals[i])
        await image.decode()
        // html2canvas 不支持 object-fit，直接用等比例尺寸。
        image.style.width = 'auto'
        image.style.maxWidth = '100%'
        image.style.margin = 'auto'
      } catch {
        const label = document.createElement('p')
        label.textContent = image.alt + ' · 暂无可导出的照片'
        image.replaceWith(label)
        missing++
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(3, images.length) }, worker))
  return missing
}

function downloadPdf(canvas: HTMLCanvasElement, protectedAreas: number[][], name: string) {
  const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4', compress: true })
  const page = document.createElement('canvas')
  page.width = canvas.width
  const height = Math.floor(canvas.width * 281 / 194)
  for (let top = 0; top < canvas.height;) {
    if (top) pdf.addPage()
    let end = Math.min(top + height, canvas.height)
    // 同一行可能有两张高度不同的照片，分页时一起移至下一页。
    for (const [start, bottom] of protectedAreas) {
      if (start > top && start < end && end < bottom && bottom - start < height) end = start
    }
    page.height = end - top
    const ctx = page.getContext('2d')!
    ctx.drawImage(canvas, 0, top, canvas.width, page.height, 0, 0, page.width, page.height)
    pdf.addImage(page.toDataURL('image/jpeg', 0.92), 'JPEG', 8, 8, 194, page.height * 194 / page.width)
    top = end
  }
  pdf.save(name + '.pdf')
}

export async function downloadTrip(plan: TripPlan, map: any, format: 'pdf' | 'image') {
  const source = document.querySelector<HTMLElement>('.main-content')
  if (!source) throw new Error('请先打开旅行计划')
  const copy = source.cloneNode(true) as HTMLElement
  copy.style.cssText = 'position:absolute;top:0;left:-15000px;width:1120px;padding:20px;background:#f5f7fa;'
  // 克隆会重新触发卡片的淡入动画。截取最终状态，避免导出半透明内容。
  copy.querySelectorAll<HTMLElement>('*').forEach(element => {
    element.style.setProperty('animation', 'none', 'important')
    element.style.setProperty('transition', 'none', 'important')
  })
  copy.querySelectorAll<HTMLElement>('.ant-collapse-content').forEach(panel => {
    panel.classList.remove('ant-collapse-content-hidden')
    panel.style.display = 'block'
    panel.style.height = 'auto'
    panel.style.opacity = '1'
  })
  copy.querySelectorAll('.photo-actions button, .attraction-placeholder button').forEach(button => button.remove())
  const mapBox = copy.querySelector<HTMLElement>('#amap-container')!
  mapBox.removeAttribute('id')
  mapBox.replaceChildren()
  const [snapshot, missing] = await Promise.all([exportMap(plan, map), embedPhotos(source, copy)])
  if (snapshot) {
    const img = new Image()
    img.src = snapshot.url
    await img.decode()
    img.style.cssText = 'display:block;width:100%;height:auto'
    mapBox.style.cssText = 'width:100%;height:auto'
    mapBox.appendChild(img)
  } else {
    mapBox.textContent = '本次行程没有可标注的地点。'
  }
  const warnings = []
  if (snapshot?.schematic) warnings.push('高德底图暂不可用，已附地点分布示意图')
  if (missing) warnings.push(missing + ' 个景点缺少可导出的照片')
  const name = '旅行计划_' + plan.city + '_' + Date.now()
  document.body.appendChild(copy)
  try {
    await document.fonts.ready
    const scale = Math.min(2, 30000 / Math.max(1, copy.scrollHeight))
    const offset = copy.getBoundingClientRect().top
    const blocks = [
      '.overview-card', '.map-card', '.map-card img', '.trip-card', '.trip-card li', 'tr',
      '.attraction-card', '.attraction-image-wrapper', '.leg', '.hotel-card', '.meal-block',
      '.weather-section', '.weather-card', '.ant-collapse-header', '.info-row',
    ]
    const protectedAreas = [...copy.querySelectorAll(blocks.join(','))].map(el => {
      const box = el.getBoundingClientRect()
      return [Math.floor((box.top - offset) * scale), Math.ceil((box.bottom - offset) * scale)]
    }).sort((a, b) => b[0] - a[0])
    const canvas = await html2canvas(copy, {
      backgroundColor: '#f5f7fa', scale, logging: false, useCORS: true,
      ignoreElements: el => el.id === 'app', windowWidth: Math.max(window.innerWidth, 1180),
    })
    if (format === 'pdf') {
      downloadPdf(canvas, protectedAreas, name)
    } else {
      const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, 'image/png'))
      if (!blob) throw new Error('浏览器无法生成长图')
      const link = document.createElement('a')
      link.download = name + '.png'
      link.href = URL.createObjectURL(blob)
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    }
    return warnings
  } finally {
    copy.remove()
  }
}
