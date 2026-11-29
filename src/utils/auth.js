/**
 * 账号客户端：注册、登录、登出、当前用户。
 *
 * Cookie 是 HttpOnly 的，JS 读不到也不该读。因此判断"是否登录"不能看 Cookie，
 * 只能打一次 /auth/me 让服务端回答。这是唯一可靠的判断方式，
 * 也避免了"localStorage 里有个 token 就以为登录了"的经典错误。
 */

import { getApiBase } from './cloudSync'

const API_BASE = getApiBase()

// 会话状态放内存，不放 localStorage：
// 刷新页面重新问一次 /auth/me 即可，比缓存一份可能过期的状态更可靠。
let currentUser = null
let state = 'unknown' // 'unknown' | 'authed' | 'anon' | 'checking'
const listeners = new Set()

function emit() {
  listeners.forEach((fn) => fn())
}

export function subscribeAuth(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function getAuthState() {
  return state
}

export function getUser() {
  return currentUser
}

function setState(next, user) {
  state = next
  currentUser = user ?? null
  emit()
}

class AuthError extends Error {
  constructor(message, kind, payload) {
    super(message)
    this.kind = kind // 'offline' | 'http' | 'invalid'
    this.payload = payload
  }
}

async function call(path, options = {}) {
  let resp
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      // 同源部署时浏览器默认会带 Cookie，但显式写上更稳：
      // 一旦将来 API 换到子域，这里不动就会静默失效。
      credentials: 'include',
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    })
  } catch (err) {
    throw new AuthError(`无法连接服务器：${err.message}`, 'offline')
  }

  if (resp.status === 204) return null

  const text = await resp.text()
  let body = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      throw new AuthError('服务器返回了非 JSON 内容', 'invalid')
    }
  }

  if (!resp.ok) {
    const err = body?.error || {}
    throw new AuthError(err.message || `请求失败（HTTP ${resp.status}）`, 'http', body)
  }
  return body
}

/**
 * 启动时对齐登录状态。
 * 401 是正常路径（未登录），不能当错误抛给用户。
 */
export async function refreshAuth() {
  setState('checking')
  try {
    const me = await call('/auth/me')
    setState('authed', me)
    return me
  } catch (err) {
    if (err.kind === 'http' && err.payload?.error?.code === 'unauthorized') {
      setState('anon')
      return null
    }
    // 断网时保留"未知"状态，不要误判成未登录 —— 否则离线打不开应用
    setState('unknown')
    throw err
  }
}

export async function login({ username, password, deviceId }) {
  const user = await call('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password, device_id: deviceId || null }),
  })
  setState('authed', user)
  return user
}

export async function register({ username, password, displayName }) {
  const user = await call('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ username, password, display_name: displayName || null }),
  })
  setState('authed', user)
  return user
}

/** 个人信息：只读写当前登录用户那一份，接口不接收 user_id。 */
export async function getProfile() {
  return call('/auth/profile')
}

export async function updateProfile(fields) {
  return call('/auth/profile', { method: 'PATCH', body: JSON.stringify(fields) })
}

export async function logout() {
  try {
    await call('/auth/logout', { method: 'POST' })
  } finally {
    // 无论请求成败都清本地状态：用户点了退出，界面就该退出
    setState('anon')
  }
}

/** 遗留数据认领：有没有、认不认。 */
export async function checkLegacy() {
  return call('/auth/legacy')
}

export async function claimLegacy() {
  return call('/auth/legacy/claim', { method: 'POST' })
}

/** 设备标识：同一台设备多次登录共用一个 id，便于"登录设备"列表。 */
export function getDeviceId() {
  const KEY = 'study-progress-device-id'
  try {
    let id = localStorage.getItem(KEY)
    if (!id) {
      id = 'dev-' + Math.random().toString(36).slice(2, 12)
      localStorage.setItem(KEY, id)
    }
    return id
  } catch {
    return null
  }
}

export { AuthError }