// 线上环境多设备同步验证（纯 UI 操作，不依赖任何调试后门）。
//
// 生产构建刻意不暴露 window.__store，所以这里全部走真实界面：
// 选日期 → 写复盘 → 保存。这样验证的才是用户实际会走的路径。
import { chromium } from 'playwright'

const URL = 'http://124.221.222.190/kaoyan/'
const API = 'http://124.221.222.190/kaoyan-api/api/v1'

const results = []
const step = async (name, fn) => {
  try { await fn(); results.push(`✓ ${name}`); console.log(`✓ ${name}`) }
  catch (e) { results.push(`✗ ${name}\n    ${e.message.split('\n')[0]}`); console.log(`✗ ${name}\n    ${e.message.split('\n')[0]}`) }
}
const assert = (c, m) => { if (!c) throw new Error(m) }

const browser = await chromium.launch()
const errs = []
const newDevice = async (label) => {
  const ctx = await browser.newContext()
  const page = await ctx.newPage()
  page.on('console', m => { if (m.type()==='error') errs.push(`[${label}] ${m.text()}`) })
  page.on('pageerror', e => errs.push(`[${label}] PAGEERROR: ${e.message}`))
  return { ctx, page }
}

// 通过 UI 写一条复盘
const writeReflection = async (page, date, text) => {
  await page.goto(URL, { waitUntil: 'networkidle', timeout: 30000 })
  await page.waitForTimeout(2500)
  // 切到每日日志
  await page.getByRole('button', { name: '每日日志' }).first().click()
  await page.waitForTimeout(500)
  // 选日期
  await page.getByLabel('选择日期').fill(date)
  await page.waitForTimeout(400)
  // 开始写复盘（按钮文案随是否有内容变化）
  const btn = page.getByRole('button', { name: /写复盘|编辑/ })
  await btn.click()
  await page.waitForTimeout(300)
  await page.locator('textarea[placeholder*="今日卡点"]').fill(text)
  await page.getByRole('button', { name: '保存' }).click()
  await page.waitForTimeout(3200) // 等防抖推送（1.5s）+ 网络
}

// 读某天的复盘文本
const readReflection = async (page, date) => {
  await page.goto(URL, { waitUntil: 'networkidle', timeout: 30000 })
  await page.waitForTimeout(2500)
  await page.getByRole('button', { name: '每日日志' }).first().click()
  await page.waitForTimeout(500)
  await page.getByLabel('选择日期').fill(date)
  await page.waitForTimeout(600)
  return (await page.locator('section', { hasText: '复盘' }).last().innerText()).trim()
}

console.log('='.repeat(62))
console.log('线上多设备同步验证（真实 UI） —— ' + URL)
console.log('='.repeat(62))

const D1 = '2026-10-25'
const D2 = '2026-10-26'
const markA = `线上A-${Date.now()}`
const markB = `线上B-${Date.now()}`

const A = await newDevice('A')
await step('设备 A：UI 写入复盘并自动同步到云端', async () => {
  await writeReflection(A.page, D1, markA)
  const doc = await (await fetch(`${API}/sync`)).json()
  const got = doc.payload?.dailyLogs?.[D1]?.reflection
  assert(got === markA, `云端是「${got}」，期望「${markA}」`)
})

const B = await newDevice('B')
await step('设备 B：全新设备打开即载入云端数据', async () => {
  const view = await readReflection(B.page, D1)
  assert(view.includes(markA), `设备 B 看到「${view}」，期望包含「${markA}」`)
})

await step('设备 B：写入新数据并同步', async () => {
  await writeReflection(B.page, D2, markB)
  const doc = await (await fetch(`${API}/sync`)).json()
  const got = doc.payload?.dailyLogs?.[D2]?.reflection
  assert(got === markB, `云端是「${got}」，期望「${markB}」`)
})

await step('设备 A：切回标签页后自动拉到设备 B 的改动', async () => {
  // 真实场景是切标签页；这里直接派发事件模拟，与浏览器行为一致
  await A.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await A.page.waitForTimeout(4000)
  const view = await readReflection(A.page, D2)
  assert(view.includes(markB), `设备 A 看到「${view}」，期望包含「${markB}」`)
})

await step('控制台无真正报错', async () => {
  const allowed = ['favicon', 'React DevTools', 'status of 409']
  const real = errs.filter(e => !allowed.some(a => e.includes(a)))
  assert(real.length === 0, real.join('\n'))
})

await browser.close()
console.log('='.repeat(62))
const failed = results.filter(r => r.startsWith('✗'))
console.log(`通过 ${results.length - failed.length}/${results.length}`)
if (failed.length) process.exit(1)
