import { chromium } from 'playwright'
import path from 'node:path'
const file = 'file:///' + path.resolve('design/login.html').replace(/\\/g, '/')
const b = await chromium.launch()
const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
const errs = []
p.on('pageerror', e => errs.push(e.message))
p.on('console', m => { if (m.type() === 'error') errs.push(m.text()) })
await p.goto(file)

const R = []
const ok = (label, cond, extra='') => R.push(`${cond?'✓':'✗'} ${label}${extra?' — '+extra:''}`)

// 1 默认在登录页
ok('默认显示登录面板', await p.isVisible('#form-login') && !(await p.isVisible('#form-reg')))

// 2 空提交拦住
await p.click('#btn-login'); await p.waitForTimeout(150)
ok('空表单提交被拦截', await p.evaluate(() => document.querySelector('#li-email').closest('.field').classList.contains('invalid')))

// 3 改字后红框撤掉
await p.fill('#li-email', 'a')
ok('开始输入即撤销红框', await p.evaluate(() => !document.querySelector('#li-email').closest('.field').classList.contains('invalid')))

// 4 非法邮箱拦截
await p.fill('#li-email', 'abc'); await p.fill('#li-pass', 'x'); await p.click('#btn-login'); await p.waitForTimeout(150)
ok('非法邮箱被拦截', await p.evaluate(() => document.querySelector('#li-email').closest('.field').classList.contains('invalid')))

// 5 合法但错误的凭据 -> 提示条
await p.fill('#li-email', 'me@example.com'); await p.fill('#li-pass', 'wrongpass')
await p.click('#btn-login')
await p.waitForTimeout(200)
const loading = await p.textContent('#btn-login')
await p.waitForTimeout(1000)
const noticeTone = await p.getAttribute('#notice', 'data-tone')
const noticeText = await p.textContent('#notice-text')
ok('提交时按钮进入载入态', /登录中/.test(loading), loading)
ok('凭据错误时出现错误提示', noticeTone === 'error' && /不正确/.test(noticeText), noticeText)

// 6 显示/隐藏密码
await p.click('[data-peek="li-pass"]')
const t1 = await p.getAttribute('#li-pass', 'type')
const l1 = await p.textContent('[data-peek="li-pass"]')
await p.click('[data-peek="li-pass"]')
const t2 = await p.getAttribute('#li-pass', 'type')
ok('显示/隐藏密码可切换', t1 === 'text' && l1 === '隐藏' && t2 === 'password', `${t1}/${l1} → ${t2}`)

// 7 忘记密码：空邮箱先要求填
await p.fill('#li-email', '')
await p.click('#forgot'); await p.waitForTimeout(150)
ok('忘记密码先要求填邮箱', /先填入/.test(await p.textContent('#notice-text')))

await p.fill('#li-email', 'me@example.com')
await p.click('#forgot'); await p.waitForTimeout(150)
ok('填入邮箱后提示已发送', /已发往/.test(await p.textContent('#notice-text')), await p.textContent('#notice-text'))

// 8 切到注册
await p.click('#tab-reg'); await p.waitForTimeout(150)
ok('切到注册面板', await p.isVisible('#form-reg') && !(await p.isVisible('#form-login')))
ok('注册标题联动', (await p.textContent('#title')) === '建立你的档案')
ok('切换时清空提示条', (await p.getAttribute('#notice', 'data-show')) === null)

// 9 注册校验
await p.fill('#rg-email', 'nope'); await p.fill('#rg-pass', '123'); await p.fill('#rg-pass2', '4567')
await p.click('#btn-reg'); await p.waitForTimeout(150)
const inv = await p.evaluate(() => ['rg-email','rg-pass','rg-pass2'].map(id => document.querySelector('#'+id).closest('.field').classList.contains('invalid')))
ok('注册三项校验同时生效', inv.every(Boolean), JSON.stringify(inv))

// 10 合法但未勾选条款
await p.fill('#rg-email', 'new@example.com'); await p.fill('#rg-pass', 'abcd1234'); await p.fill('#rg-pass2', 'abcd1234')
await p.click('#btn-reg'); await p.waitForTimeout(150)
ok('未勾选条款被拦下', /勾选同意/.test(await p.textContent('#notice-text')))

// 11 勾选后成功
await p.check('#rg-agree')
await p.click('#btn-reg'); await p.waitForTimeout(1150)
ok('注册成功后提示', /账号已创建/.test(await p.textContent('#notice-text')))

await p.waitForTimeout(1200)
ok('注册后回到登录并带入邮箱', await p.isVisible('#form-login') && (await p.inputValue('#li-email')) === 'new@example.com',
   await p.inputValue('#li-email'))
ok('回到登录后有下一步指引', /用刚设置的密码/.test(await p.textContent('#notice-text')))

// 12 方向键切换标签
await p.focus('#tab-login')
await p.keyboard.press('ArrowRight'); await p.waitForTimeout(150)
ok('方向键可切换标签', await p.isVisible('#form-reg'))
await p.keyboard.press('ArrowLeft'); await p.waitForTimeout(150)
ok('方向键可切回', await p.isVisible('#form-login'))

ok('无控制台报错', errs.length === 0, errs.join(' | '))

console.log(R.join('\n'))
console.log('\n通过 ' + R.filter(r=>r.startsWith('✓')).length + '/' + R.length)
await b.close()
