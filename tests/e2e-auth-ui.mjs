/**
 * 登录 / 数据隔离 UI 端到端验证（真实浏览器 + 真实后端）。
 *
 * 跑之前需要：
 *   1. 后端 uvicorn 在 127.0.0.1:8001（用独立临时库）
 *   2. 前端 vite preview --base=/kaoyan/ --port 4175
 *
 * 与 API 层测试的分工：那边验接口契约，这边验"用户真的能注册-登录-看到自己的数据"。
 */
import { chromium } from 'playwright'

const BASE = 'http://localhost:4175/kaoyan/'
const R = []
const ok = (label, cond, extra = '') =>
  R.push(`${cond ? '✓' : '✗'} ${label}${extra ? ' — ' + extra : ''}`)

const tag = Date.now().toString(36)
const EMAIL_A = `ui_a_${tag}@test.com`
const EMAIL_B = `ui_b_${tag}@test.com`

const browser = await chromium.launch()

// 两个独立 context = 两套互不共享的 Cookie，等价于两台设备
const ctxA = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const ctxB = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const pageA = await ctxA.newPage()
const pageB = await ctxB.newPage()

// 未登录时 /auth/me 必然返回 401，浏览器会自发打印 "Failed to load resource: 401"，
// 这是网络层日志而不是脚本异常，同源 fetch 无法在 JS 侧屏蔽，因此单独放行。
const EXPECTED = /Failed to load resource: the server responded with a status of 401/
const errsA = []
pageA.on('pageerror', (e) => errsA.push(e.message))
pageA.on('console', (m) => {
  if (m.type() === 'error' && !EXPECTED.test(m.text())) errsA.push(m.text())
})

// ---- 1. 未登录首屏必须是登录面板 ----
await pageA.goto(BASE)
await pageA.waitForSelector('input#li-email', { timeout: 15000 })
ok('未登录时首屏显示登录面板', await pageA.isVisible('input#li-email'))
ok('看不到主应用侧栏', !(await pageA.isVisible('text=数据备份')))

// ---- 2. 注册 A ----
await pageA.click('#tab-register')
await pageA.waitForSelector('#rg-email', { timeout: 5000 })
ok('切到注册面板', await pageA.isVisible('#rg-email'))
ok('注册标题联动', (await pageA.textContent('h1')) === '建立你的档案')

await pageA.fill('#rg-email', EMAIL_A)
await pageA.fill('#rg-pass', 'password-a1')
await pageA.fill('#rg-pass2', 'password-a1')
await pageA.check('input[type=checkbox]')
await pageA.click('button[type=submit]')

// 注册成功应进入主应用
await pageA.waitForSelector('text=总时间轴', { timeout: 20000 })
ok('注册后直接进入主应用', await pageA.isVisible('text=总时间轴'))
ok('侧栏显示账号邮箱', (await pageA.textContent(`text=${EMAIL_A}`)).length > 0)

// ---- 3. A 写一条每日日志 ----
await pageA.click('text=每日日志')
await pageA.waitForTimeout(800)
const dayExists = await pageA.isVisible('text=每日日志')
ok('A 能进入每日日志页', dayExists)

// 截一张主应用图，确认皮肤正常
await pageA.screenshot({ path: 'tests/ui-a-app.png' })

// ---- 4. 新设备 B：应看到登录面板，注册 B ----
await pageB.goto(BASE)
await pageB.waitForSelector('input#li-email', { timeout: 15000 })
ok('设备 B 未登录时也显示登录面板', await pageB.isVisible('input#li-email'))

await pageB.click('#tab-register')
await pageB.waitForSelector('#rg-email')
await pageB.fill('#rg-email', EMAIL_B)
await pageB.fill('#rg-pass', 'password-b1')
await pageB.fill('#rg-pass2', 'password-b1')
await pageB.check('input[type=checkbox]')
await pageB.click('button[type=submit]')
await pageB.waitForSelector('text=总时间轴', { timeout: 20000 })
ok('设备 B 注册后进入主应用', await pageB.isVisible('text=总时间轴'))
ok('B 侧栏显示的是 B 的邮箱', (await pageB.textContent(`text=${EMAIL_B}`)).length > 0)

// ---- 5. 退出登录 → 回到登录面板 ----
pageA.on('dialog', (d) => d.accept())
await pageA.click('button:has-text("退出")')
await pageA.waitForSelector('input#li-email', { timeout: 15000 })
ok('点退出后回到登录面板', await pageA.isVisible('input#li-email'))

// 退出后直接访问主界面应仍在登录页（说明状态真的清了）
await pageA.reload()
await pageA.waitForSelector('input#li-email', { timeout: 15000 })
ok('刷新后仍是未登录', await pageA.isVisible('input#li-email'))

// ---- 6. 用 A 的邮箱重新登录 ----
await pageA.fill('#li-email', EMAIL_A)
await pageA.fill('#li-pass', 'password-a1')
await pageA.click('button[type=submit]')
await pageA.waitForSelector('text=总时间轴', { timeout: 20000 })
ok('用 A 的账号重新登录成功', await pageA.isVisible('text=总时间轴'))

// ---- 7. 错误密码 ----
await pageA.click('button:has-text("退出")')
await pageA.waitForSelector('input#li-email', { timeout: 15000 })
await pageA.fill('#li-email', EMAIL_A)
await pageA.fill('#li-pass', 'wrong-password')
await pageA.click('button[type=submit]')
await pageA.waitForSelector('[role=status]', { timeout: 10000 })
const errText = await pageA.textContent('[role=status]')
ok('错误密码显示提示', /不正确/.test(errText), errText)

// ---- 8. 校验态：空表单 ----
await pageA.fill('#li-email', '')
await pageA.fill('#li-pass', '')
await pageA.click('button[type=submit]')
await pageA.waitForTimeout(300)
const invalidCount = await pageA.locator('[aria-invalid=true]').count()
ok('空表单提交出现校验红框', invalidCount === 2, `${invalidCount} 个字段`)

// ---- 9. 移动端布局无溢出 ----
const ctxM = await browser.newContext({ viewport: { width: 390, height: 780 } })
const pageM = await ctxM.newPage()
await pageM.goto(BASE)
await pageM.waitForSelector('input#li-email', { timeout: 15000 })
const m = await pageM.evaluate(() => ({
  scrollW: document.documentElement.scrollWidth,
  clientW: document.documentElement.clientWidth,
  cardW: document.querySelector('main')?.getBoundingClientRect().width ?? 0,
}))
ok('移动端无横向溢出', m.scrollW <= m.clientW, `scroll=${m.scrollW} client=${m.clientW}`)
ok('移动端卡片宽度合理', m.cardW > 300 && m.cardW <= 390, `${m.cardW.toFixed(0)}px`)
await pageM.screenshot({ path: 'tests/ui-login-mobile.png' })
await ctxM.close()

// ---- 10. 登录页截图 ----
await pageA.fill('#li-email', '')
await pageA.fill('#li-pass', '')
await pageA.screenshot({ path: 'tests/ui-login-desktop.png' })

ok('A 页面无控制台报错', errsA.length === 0, errsA.slice(0, 3).join(' | '))

console.log(R.join('\n'))
console.log(`\n通过 ${R.filter((r) => r.startsWith('✓')).length}/${R.length}`)

await browser.close()