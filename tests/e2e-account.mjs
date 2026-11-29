// v1.3 账号口径的真实 HTTP e2e：用户名登录 + user_id 绑定 + 个人信息隔离。
//
// 用两套独立 Cookie 的 fetch 客户端模拟两台设备，而不是用 TestClient ——
// TestClient 不走真实 socket，测不出 Cookie 的 Path/SameSite 行为。
const BASE = 'http://127.0.0.1:8002/api/v1'

// 测试账号口令从环境变量读取，仓库里不落任何真实口令。
// 本地跑：E2E_PASSWORD='你的口令' node tests/e2e-account.mjs
const E2E_USER = process.env.E2E_USER || 'e2e-user'
const E2E_PASSWORD = process.env.E2E_PASSWORD || 'e2e-test-password'
if (!process.env.E2E_PASSWORD) {
  console.warn('[提示] 未设置 E2E_PASSWORD，使用内置测试口令，仅适用于临时测试库。')
}

const R = []
const ok = (name, cond, extra = '') => {
  R.push(`${cond ? '✓' : '✗'} ${name}${extra ? ' — ' + extra : ''}`)
  if (!cond) process.exitCode = 1
}

// 极简 cookie jar：只记 kaoyan_sid，够用且能明确看到"带没带"
function makeClient(label) {
  const jar = {}
  const call = async (path, { method = 'GET', body, raw = false } = {}) => {
    const headers = { 'Content-Type': 'application/json' }
    const cookie = Object.entries(jar)
      .map(([k, v]) => `${k}=${v}`)
      .join('; ')
    if (cookie) headers.Cookie = cookie

    const resp = await fetch(`${BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      redirect: 'manual',
    })

    const setCookie = resp.headers.getSetCookie?.() || []
    for (const c of setCookie) {
      const [pair] = c.split(';')
      const idx = pair.indexOf('=')
      jar[pair.slice(0, idx)] = pair.slice(idx + 1)
    }

    if (raw) return { status: resp.status, headers: resp.headers, setCookie }
    const text = await resp.text()
    return { status: resp.status, body: text ? JSON.parse(text) : null }
  }
  return { label, jar, call }
}

const A = makeClient('A')
const B = makeClient('B')

// ---- 1. 未登录：全部 401 ----
const anonPaths = [
  ['GET', '/sync'],
  ['GET', '/auth/me'],
  ['GET', '/auth/profile'],
  ['PATCH', '/auth/profile'],
]
for (const [m, p] of anonPaths) {
  const r = await A.call(p, { method: m, body: m === 'PATCH' ? {} : undefined })
  ok(`未登录 ${m} ${p} → 401`, r.status === 401, String(r.status))
}

// ---- 2. 注册 mrshock（纯用户名，不是邮箱）----
const reg = await A.call('/auth/register', {
  method: 'POST',
  body: { username: E2E_USER, password: E2E_PASSWORD },
})
ok('用用户名 mrshock 注册成功', reg.status === 201, String(reg.status))
ok('返回 username 字段', reg.body?.username === E2E_USER, JSON.stringify(reg.body?.username))
ok('返回里有 id（user_id 绑定依据）', typeof reg.body?.id === 'number', String(reg.body?.id))
ok('响应不含 email 字段', !('email' in (reg.body || {})))
ok('响应不含 legacy_email', !('legacy_email' in (reg.body || {})))
ok('响应不泄露 password_hash', !('password_hash' in (reg.body || {})))
const uidA = reg.body?.id

// Cookie 属性
const raw = await A.call('/auth/login', {
  method: 'POST',
  body: { username: E2E_USER, password: E2E_PASSWORD },
  raw: true,
})
const ck = raw.setCookie.join(' ')
ok('Cookie 名为 kaoyan_sid', ck.includes('kaoyan_sid='))
ok('Cookie 带 HttpOnly', /HttpOnly/i.test(ck))
ok('Cookie 带 SameSite=lax', /samesite=lax/i.test(ck.replace(/samesite/g, 'samesite')))
ok('Cookie Path=/', /Path=\//.test(ck))

// ---- 3. 大小写不敏感 ----
const upper = await A.call('/auth/login', {
  method: 'POST',
  body: { username: 'MrShock', password: E2E_PASSWORD },
})
ok('用户名大小写不敏感', upper.status === 200 && upper.body?.username === E2E_USER)

// ---- 4. 邮箱形态被拒 ----
const emailTry = await A.call('/auth/register', {
  method: 'POST',
  body: { username: 'someone@example.com', password: E2E_PASSWORD },
})
ok('邮箱形态注册被拒', emailTry.status === 400, String(emailTry.status))

// ---- 5. 个人信息 ----
const p0 = await A.call('/auth/profile')
ok('新账号有空的个人信息行', p0.status === 200 && p0.body?.real_name === '')
ok('profile.user_id == 用户 id', p0.body?.user_id === uidA, `${p0.body?.user_id} vs ${uidA}`)

const put = await A.call('/auth/profile', {
  method: 'PATCH',
  body: {
    real_name: '席某某',
    target_school: '清华大学',
    target_major: '计算机科学与技术',
    exam_year: 2027,
    target_score: 400,
    phone: '13800138000',
    bio: '一战上岸',
  },
})
ok('写入个人信息成功', put.status === 200 && put.body?.target_school === '清华大学')

const part = await A.call('/auth/profile', { method: 'PATCH', body: { phone: '13900139000' } })
ok('PATCH 是部分更新', part.body?.phone === '13900139000')
ok('未传字段保持不变', part.body?.real_name === '席某某' && part.body?.target_score === 400)
ok('exam_year 保持 2027', part.body?.exam_year === 2027, String(part.body?.exam_year))

// ---- 6. 第二台设备 B 完全看不到 A 的个人信息 ----
const regB = await B.call('/auth/register', {
  method: 'POST',
  body: { username: 'otheruser', password: E2E_PASSWORD },
})
ok('B 注册成功', regB.status === 201)
const uidB = regB.body?.id
ok('B 的 id 与 A 不同', uidB !== uidA, `${uidA} vs ${uidB}`)

const pb = await B.call('/auth/profile')
ok('B 看到的是自己的空资料', pb.body?.real_name === '' && pb.body?.target_school === '')
ok('B 的 profile.user_id 指向 B', pb.body?.user_id === uidB)

// B 想改 A 的资料：传 user_id 应无效
const hijack = await B.call('/auth/profile', {
  method: 'PATCH',
  body: { user_id: uidA, real_name: '冒充' },
})
ok('传 user_id 改不到别人', hijack.body?.user_id === uidB, String(hijack.body?.user_id))
const pa = await A.call('/auth/profile')
ok('A 的资料未被 B 改动', pa.body?.real_name === '席某某')

// ---- 7. 文档与附件按 user_id 隔离 ----
const aPut = await A.call('/sync', {
  method: 'PUT',
  body: { base_version: 0, payload: { owner: 'A', n: 1 } },
})
ok('A 能写自己的文档', aPut.status === 200 && aPut.body?.version === 1)

const bGet = await B.call('/sync')
ok('B 看不到 A 的文档内容（各自独立）', bGet.body?.payload === null || bGet.body?.version === 0,
  `v${bGet.body?.version}`)

const bVer = await B.call('/sync/version')
ok('B 的版本号是 0', bVer.body?.version === 0, String(bVer.body?.version))
const aVer = await A.call('/sync/version')
ok('A 的版本号是 1', aVer.body?.version === 1, String(aVer.body?.version))

// ---- 8. 登出 ----
const out = await A.call('/auth/logout', { method: 'POST' })
ok('登出返回 204', out.status === 204, String(out.status))
const after = await A.call('/auth/me')
ok('登出后 /me 401', after.status === 401)

// ---- 9. 重新登录，资料还在 ----
const relog = await A.call('/auth/login', {
  method: 'POST',
  body: { username: E2E_USER, password: E2E_PASSWORD },
})
ok('重新登录成功', relog.status === 200)
const pAfter = await A.call('/auth/profile')
ok('重登后个人信息仍在', pAfter.body?.real_name === '席某某' && pAfter.body?.target_score === 400)

// ---- 10. 防枚举：密码错与用户不存在，回应一致 ----
const wrongPw = await makeClient('X').call('/auth/login', {
  method: 'POST',
  body: { username: E2E_USER, password: 'wrong-password' },
})
const noUser = await makeClient('Y').call('/auth/login', {
  method: 'POST',
  body: { username: 'nosuchuser', password: E2E_PASSWORD },
})
ok('密码错与用户不存在的消息一致',
  wrongPw.body?.error?.message === noUser.body?.error?.message,
  `${wrongPw.body?.error?.message} vs ${noUser.body?.error?.message}`)
ok('两者状态码都是 401', wrongPw.status === 401 && noUser.status === 401)

console.log(R.join('\n'))
console.log(`\n通过 ${R.filter((r) => r.startsWith('✓')).length}/${R.length}`)