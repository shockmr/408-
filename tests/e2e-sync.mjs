// 多设备同步的浏览器端端到端验证。
//
// 这个脚本做的是单测做不到的事：开两个真实的浏览器上下文
// （相当于两台设备，各自独立的 localStorage / IndexedDB），
// 让它们连同一个后端，验证数据是否真的在设备间流动。
//
// 前置：后端跑在 127.0.0.1:8001，预览站点跑在 5199 且代理 /kaoyan-api。
import { chromium } from 'playwright'

const URL = 'http://localhost:5199/kaoyan/'
const API = 'http://127.0.0.1:8001/api/v1'

const results = []
const step = async (name, fn) => {
  try {
    await fn()
    results.push(`✓ ${name}`)
    console.log(`✓ ${name}`)
  } catch (e) {
    results.push(`✗ ${name}\n    ${e.message.split('\n')[0]}`)
    console.log(`✗ ${name}\n    ${e.message.split('\n')[0]}`)
  }
}

const assert = (cond, msg) => {
  if (!cond) throw new Error(msg)
}

const browser = await chromium.launch()

// 先清空服务器上的文档，保证每次运行从同一个起点开始
const resetServer = async () => {
  const r = await fetch(`${API}/sync`, {
    headers: { 'Content-Type': 'application/json' },
  })
  const doc = await r.json()
  // 用 force 推一份空文档，把版本抬上去但不含业务数据
  await fetch(`${API}/sync`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ base_version: doc.version, payload: {}, device: 'harness', force: true }),
  })
}

const consoleErrors = []

// 建一个"设备"：独立上下文 = 独立存储
const newDevice = async (label) => {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 950 } })
  const page = await ctx.newPage()
  page.on('console', (m) => {
    if (m.type() === 'error') consoleErrors.push(`[${label}] ${m.text()}`)
  })
  page.on('pageerror', (e) => consoleErrors.push(`[${label}] PAGEERROR: ${e.message}`))
  return { ctx, page }
}

// 等同步状态稳定（状态条上的文字）
const waitSynced = async (page, timeout = 15000) => {
  await page.waitForFunction(
    () => {
      const s = localStorage.getItem('study-progress-last-sync')
      return !!s
    },
    { timeout },
  )
}

console.log('='.repeat(60))
console.log('多设备同步端到端验证')
console.log('='.repeat(60))

await resetServer()

// ---------- 设备 A：写入数据 ----------
const A = await newDevice('A')
await step('设备 A 打开应用，自动建同步基线', async () => {
  await A.page.goto(URL, { waitUntil: 'networkidle' })
  await waitSynced(A.page)
  const raw = await A.page.evaluate(() => localStorage.getItem('study-progress-last-sync'))
  assert(raw, '没有写入同步基线')
})

const markText = `来自设备A-${Date.now()}`

await step('设备 A 在每日日志写下复盘内容', async () => {
  await A.page.evaluate(() => {
    // 直接调 store 的公开接口，避免依赖具体 UI 结构
    window.__store.setReflection({ date: '2026-10-20', text: '' })
  })
  await A.page.evaluate((t) => {
    window.__store.setReflection({ date: '2026-10-20', text: t })
  }, markText)
  await A.page.waitForTimeout(2500) // 等防抖推送
})

await step('设备 A 已把改动推到云端', async () => {
  const r = await fetch(`${API}/sync`)
  const doc = await r.json()
  assert(doc.payload, '云端文档为空')
  assert(
    doc.payload.dailyLogs?.['2026-10-20']?.reflection === markText,
    `云端内容不符：${JSON.stringify(doc.payload.dailyLogs?.['2026-10-20'])}`,
  )
})

// ---------- 设备 B：全新设备，应自动接收 ----------
const B = await newDevice('B')
await step('设备 B 首次打开，自动载入云端数据而非用本地种子', async () => {
  await B.page.goto(URL, { waitUntil: 'networkidle' })
  await waitSynced(B.page)
  const got = await B.page.evaluate(() => window.__store.getState().dailyLogs['2026-10-20']?.reflection)
  assert(got === markText, `设备 B 拿到的是「${got}」，期望「${markText}」`)
})

// ---------- 反向：B 改，A 切回标签页后应看到 ----------
const markB = `来自设备B-${Date.now()}`
await step('设备 B 修改后推送', async () => {
  await B.page.evaluate((t) => {
    window.__store.setReflection({ date: '2026-10-21', text: t })
  }, markB)
  await B.page.waitForTimeout(2500)
})

await step('设备 A 切回标签页后自动拉到设备 B 的改动', async () => {
  // 真实场景是切标签页触发 visibilitychange，这里直接派发事件模拟
  await A.page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await A.page.waitForTimeout(3000)
  const got = await A.page.evaluate(() => window.__store.getState().dailyLogs['2026-10-21']?.reflection)
  assert(got === markB, `设备 A 拿到的是「${got}」，期望「${markB}」`)
})

// ---------- 冲突：两台同时在旧版本上改 ----------
await step('两台设备的并发修改触发冲突而非静默覆盖', async () => {
  // 人为把 A 的基线调旧，模拟"这台设备很久没同步"
  await A.page.evaluate(() => {
    localStorage.setItem('study-progress-last-sync', JSON.stringify({ version: 1, at: Date.now() }))
    localStorage.setItem('study-progress-dirty-at', String(Date.now()))
  })
  await A.page.evaluate(() => {
    window.__store.setReflection({ date: '2026-10-22', text: '冲突测试-A' })
  })
  await A.page.waitForTimeout(2500)

  const state = await A.page.evaluate(() => window.__sync.getSyncStatus().state)
  assert(state === 'conflict', `期望进入 conflict，实际是 ${state}`)
})

await step('冲突弹窗出现并给出两个选项', async () => {
  await A.page.waitForTimeout(500)
  const hasRemote = await A.page.getByText('用本机版本覆盖云端').isVisible()
  const hasLocal = await A.page.getByText('放弃本机改动，用云端版本').isVisible()
  assert(hasRemote && hasLocal, '冲突弹窗的选项没出现')
})

await step('选择云端版本后冲突解除，且不产生回环上传', async () => {
  const before = (await (await fetch(`${API}/sync/version`)).json()).version
  await A.page.getByText('放弃本机改动，用云端版本').click()
  await A.page.waitForTimeout(2000)
  const state = await A.page.evaluate(() => window.__sync.getSyncStatus().state)
  assert(state === 'synced', `冲突应已解决，实际 ${state}`)
  const after = (await (await fetch(`${API}/sync/version`)).json()).version
  assert(after === before, `应用远端数据不应抬版本号：之前 v${before}，之后 v${after}`)
})

await step('控制台无真正报错', async () => {
  // 409 是冲突机制的正常响应，浏览器会把它记成 console error。
  // 这个用例本身就是故意制造冲突的，所以按状态码过滤掉，只留真正的脚本错误。
  const allowed = ['favicon', 'Download the React DevTools', 'status of 409']
  const real = consoleErrors.filter((e) => !allowed.some((a) => e.includes(a)))
  assert(real.length === 0, real.join('\n'))
})

await browser.close()

console.log('='.repeat(60))
const failed = results.filter((r) => r.startsWith('✗'))
console.log(`通过 ${results.length - failed.length}/${results.length}`)
if (failed.length) {
  console.log('\n失败项：')
  failed.forEach((f) => console.log(f))
  process.exit(1)
}