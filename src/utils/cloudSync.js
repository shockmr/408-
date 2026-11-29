// 云端同步客户端。
//
// 设计取舍：整文档快照 + 版本 CAS，不做行级同步。
// 前端数据是一份嵌套文档（日历/错题/月考/目录树互相引用），
// 行级同步要处理跨实体引用失效，复杂度远超收益。单用户多设备场景下，
// "整包提交、冲突时人工裁决"是最省事且不会丢数据的方案。
//
// 离线优先：localStorage 仍是唯一的读取源，同步只是把本地状态推上去、
// 把远程状态拉下来。断网时一切照旧可用，恢复后自动补推。

import { useSyncExternalStore } from 'react'
import {
  getState,
  replaceStateFromRemote,
  onLocalChange,
  patchAttachmentStorageKeys,
} from '../store'
import { flushPendingAttachments } from './attachments'

// 后端把业务接口挂在 /api/v1 下，Caddy 又把整个后端代理在 /kaoyan-api 下。
// 两段拼起来才是完整的基址；这里写成完整值，调用方只管拼 /sync、/files/xxx。
// 换域名/换前缀时用 VITE_API_BASE 覆盖，不用改代码。
const API_BASE = (import.meta.env?.VITE_API_BASE || '/kaoyan-api/api/v1').replace(/\/+$/, '')
const DEVICE_KEY = 'study-progress-device-id'
const LAST_SYNC_KEY = 'study-progress-last-sync'
const PUSH_DEBOUNCE_MS = 1500

export function getApiBase() {
  return API_BASE
}

// ---------- 设备标识 ----------
// 用于在冲突提示里区分"这台设备"和"另一台设备"，不是认证凭据。

function deviceId() {
  try {
    let id = localStorage.getItem(DEVICE_KEY)
    if (!id) {
      id = `dev-${Math.random().toString(36).slice(2, 8)}${Date.now().toString(36).slice(-4)}`
      localStorage.setItem(DEVICE_KEY, id)
    }
    return id
  } catch {
    return 'dev-anonymous'
  }
}

export function getDeviceId() {
  return deviceId()
}

// ---------- 状态通道 ----------
// idle | syncing | synced | offline | conflict | error

const listeners = new Set()
let status = { state: 'idle', at: null, version: null, message: '', conflict: null }

export function subscribeSync(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function getSyncStatus() {
  return status
}

function setStatus(patch) {
  status = { ...status, ...patch, at: Date.now() }
  listeners.forEach((fn) => fn())
}

// ---------- HTTP ----------

class SyncError extends Error {
  constructor(message, kind, payload) {
    super(message)
    this.kind = kind // 'offline' | 'conflict' | 'http' | 'parse'
    this.payload = payload
  }
}

async function request(path, options = {}) {
  let resp
  try {
    resp = await fetch(`${API_BASE}${path}`, {
      // 必须带 Cookie：会话是 HttpOnly Cookie，不带就等于没登录。
      // 同源时浏览器默认会带，但显式写出来，将来换子域才不会静默失效。
      credentials: 'include',
      ...options,
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    })
  } catch (err) {
    // fetch 抛异常基本只有网络层原因（断网、DNS、后端没起）
    throw new SyncError(`无法连接同步服务：${err.message}`, 'offline')
  }

  const text = await resp.text()
  let body = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      throw new SyncError('同步服务返回了非 JSON 内容', 'parse')
    }
  }

  if (!resp.ok) {
    const err = body?.error || {}
    // 401 单独成一类：它不是"同步失败"，而是"没登录"。
    // 混进 http 类的话，前端会显示"同步失败"并不断重试，而正确反应是弹登录。
    if (resp.status === 401) {
      throw new SyncError(err.message || '请先登录', 'unauthorized', body)
    }
    if (resp.status === 409 && err.code === 'conflict') {
      throw new SyncError(err.message || '版本冲突', 'conflict', err.details)
    }
    throw new SyncError(err.message || `请求失败（HTTP ${resp.status}）`, 'http', body)
  }
  return body
}

// ---------- 拉取 / 推送 ----------

export async function pull() {
  setStatus({ state: 'syncing', message: '正在拉取云端数据…' })
  try {
    const doc = await request('/sync')
    // 记录同步基线：即使云端是空的（payload 为 null）也算一次成功的"对齐"，
    // 否则每次启动都会被当成没同步过，反复走首次同步分支。
    markSynced(doc.version, { empty: doc.payload == null })
    setStatus({
      state: 'synced',
      version: doc.version,
      message: doc.payload ? '已从云端同步' : '云端尚无数据',
    })
    return doc
  } catch (err) {
    handleError(err)
    throw err
  }
}

/**
 * 启动时的首次对齐。这是"多设备同步"真正生效的那一步：
 *
 *   本地无基线（这台设备第一次连上）+ 云端有数据 → 用云端覆盖本地
 *   本地有基线 + 云端版本更新             → 拉下来覆盖本地
 *   本地有未推送的改动                    → 推上去
 *
 * 关键取舍：**本地首次连上且云端已有数据时，以云端为准**。
 * 否则第二台设备一打开就用它自己的种子数据把云端真数据盖掉——
 * 这是整文档快照同步最容易踩的坑，必须显式处理。
 *
 * @returns {Promise<{action: string, applied?: boolean}>}
 */
export async function pullInitial() {
  const local = getLastSync()
  let remote
  setStatus({ state: 'syncing', message: '正在连接同步服务…' })
  try {
    remote = await request('/sync/version')
  } catch (err) {
    handleError(err)
    throw err
  }

  const remoteHasData = (remote.version ?? 0) > 0
  const baseline = local?.version ?? 0

  // 已有本地改动时不能无脑拉取覆盖
  const dirty = hasPendingLocalChange()

  if (remoteHasData && !dirty) {
    if (!local || remote.version > baseline) {
      const doc = await request('/sync')
      if (doc.payload) {
        replaceStateFromRemote(doc.payload)
        markSynced(doc.version)
        setStatus({
          state: 'synced',
          version: doc.version,
          message: local ? '已获取其他设备的更新' : '已载入云端数据',
        })
        return { action: 'pull', applied: true }
      }
    }
    // 云端版本与本地基线一致：已经是最新，只更新状态显示
    markSynced(remote.version)
    setStatus({ state: 'synced', version: remote.version, message: '已是最新' })
    return { action: 'noop' }
  }

  if (dirty) {
    await push({ baseVersion: remoteHasData ? remote.version : 0 })
    return { action: 'push' }
  }

  // 云端空、本地也没有改动 → 把本地这份（种子或已导入的数据）作为初始版本推上去
  await push({ baseVersion: remote.version ?? 0 })
  return { action: 'push-init' }
}

// 有没有"还没推上去"的本地改动。manifest：「花名册」。
// 这里用一个时间戳判断：上次推送之后又发生过本地变更。
const DIRTY_KEY = 'study-progress-dirty-at'

export function markDirty() {
  try {
    localStorage.setItem(DIRTY_KEY, String(Date.now()))
  } catch {
    // 记不上不影响：退化成"每次都拉"，只会多一点流量
  }
}

export function clearDirty() {
  try {
    localStorage.removeItem(DIRTY_KEY)
  } catch {
    // 同上
  }
}

export function hasPendingLocalChange() {
  try {
    return !!localStorage.getItem(DIRTY_KEY)
  } catch {
    return false
  }
}

function markSynced(version, extra) {
  try {
    localStorage.setItem(LAST_SYNC_KEY, JSON.stringify({ version, at: Date.now(), ...extra }))
  } catch {
    // 记不上不影响功能
  }
}

export function getLastSync() {
  try {
    return JSON.parse(localStorage.getItem(LAST_SYNC_KEY) || 'null')
  } catch {
    return null
  }
}

/**
 * 推送本地状态。
 * @param {object} opts
 * @param {boolean} opts.force 忽略版本冲突强制覆盖（用户在冲突弹窗里选的）
 * @param {number}  opts.baseVersion 不传则用上次同步记录的版本
 */
export async function push({ force = false, baseVersion } = {}) {
  const snapshot = getState()
  const base = Number.isInteger(baseVersion)
    ? baseVersion
    : getLastSync()?.version ?? 0

  setStatus({ state: 'syncing', message: '正在上传…' })
  try {
    const doc = await request('/sync', {
      method: 'PUT',
      body: JSON.stringify({
        base_version: base,
        payload: snapshot,
        device: deviceId(),
        force,
      }),
    })
    markSynced(doc.version)
    clearDirty()
    setStatus({ state: 'synced', version: doc.version, message: '已同步到云端', conflict: null })
    return doc
  } catch (err) {
    if (err.kind === 'conflict') {
      // 冲突要停在这里等人决定：自动合并两份嵌套文档无法保证语义正确
      setStatus({
        state: 'conflict',
        message: err.message,
        conflict: err.payload,
        version: err.payload?.server_version ?? null,
      })
    } else {
      handleError(err)
    }
    throw err
  }
}

function handleError(err) {
  if (err.kind === 'offline') {
    setStatus({ state: 'offline', message: '离线：改动已存到本机，联网后自动上传' })
  } else if (err.kind === 'unauthorized') {
    // 未登录不是"同步故障"，界面应弹登录面板而不是显示红色错误条。
    // 这里只置一个专用状态，由 App 决定怎么呈现。
    setStatus({ state: 'unauthorized', message: '登录已失效，请重新登录' })
  } else {
    setStatus({ state: 'error', message: err.message })
  }
}

// ---------- 自动同步 ----------
// 本地每次改动后防抖推送。防抖是因为编辑时长、复盘这类输入会连续触发。

let debounceTimer = null
let pendingPush = false
let autoStarted = false
let unsubscribeLocal = null

function schedulePush() {
  pendingPush = true
  markDirty()
  if (debounceTimer) clearTimeout(debounceTimer)
  debounceTimer = setTimeout(async () => {
    if (!pendingPush) return
    // 上一次还卡在冲突里，就别再推了——先把冲突解决掉
    if (status.state === 'conflict') return
    pendingPush = false
    try {
      // 先把离线期间攒下的附件传上去，并把 key 回填到文档，
      // 再推整份快照。顺序反了的话推上去的文档里没有 storage_key，
      // 另一台设备看到的就是一堆打不开的附件。
      await backfillAttachments()
      await push()
    } catch {
      // push 内部已把状态写进 status 通道，这里不再重复提示
    }
  }, PUSH_DEBOUNCE_MS)
}

// 补传离线附件并把 storage_key 写回文档。返回补传条数。
async function backfillAttachments() {
  let result
  try {
    result = await flushPendingAttachments()
  } catch {
    // 本地附件库打不开（隐私模式 / IDB 被禁用）不影响文档同步
    return 0
  }
  if (result?.keyById && Object.keys(result.keyById).length) {
    patchAttachmentStorageKeys(result.keyById)
  }
  return result?.uploaded || 0
}

/**
 * 启动自动同步：
 *   1. 首次对齐（拉远端 or 推本地）
 *   2. 订阅本地变更，防抖推送
 *   3. 页面重新可见时拉一次（切回标签页可能别的设备已改）
 */
export async function startAutoSync() {
  if (autoStarted) return
  autoStarted = true

  unsubscribeLocal = onLocalChange(schedulePush)

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return
    // 冲突未解决时不自动拉，避免把用户的待提交内容冲掉
    if (status.state === 'conflict') return
    pullThenMaybePush().catch(() => {})
  })

  window.addEventListener('beforeunload', (e) => {
    // 还有没推上去的改动时提醒一下，不然关机就白写了
    if (pendingPush || status.state === 'syncing') {
      e.preventDefault()
      e.returnValue = ''
    }
  })

  await pullInitial()
}

/** 切回标签页时的对齐：逻辑与启动时一致，统一走 pullInitial */
async function pullThenMaybePush() {
  await pullInitial()
}

/**
 * 把本机数据作为权威版本上传（用于「迁移到服务器」）。
 *
 * 与 pullInitial 的区别正是方向：pullInitial 在云端有数据时以云端为准，
 * 而迁移的意图是"把我这台机器的数据放上去"。两者不能混用，
 * 否则迁移会被静默变成一次覆盖，用户以为传上去了其实本地被换掉了。
 *
 * 云端已有数据时不直接覆盖，先返回 needsConfirm 让调用方问一句——
 * 覆盖别的设备辛苦攒的数据是不可逆的，必须由人来点。
 */
export async function migrateLocalToServer({ overwrite = false } = {}) {
  setStatus({ state: 'syncing', message: '正在校验云端版本…' })
  let serverVersion = 0
  try {
    const remote = await request('/sync/version')
    serverVersion = remote?.version ?? 0
  } catch (err) {
    // /version 在文档尚未初始化时会 404，等同于"云端为空"，不是错误
    if (err.kind !== 'http') {
      handleError(err)
      throw err
    }
  }

  if (serverVersion > 0 && !overwrite) {
    setStatus({ state: 'idle', message: '等待确认是否覆盖云端' })
    return { needsConfirm: true, serverVersion }
  }

  setStatus({ state: 'syncing', message: '正在上传整份数据…' })
  const doc = await push({ baseVersion: serverVersion, force: serverVersion > 0 && overwrite })
  return { needsConfirm: false, version: doc.version }
}

export function stopAutoSync() {
  if (debounceTimer) clearTimeout(debounceTimer)
  if (unsubscribeLocal) unsubscribeLocal()
  unsubscribeLocal = null
  autoStarted = false
}

// ---------- 冲突处理 ----------

/** 用服务器的版本覆盖本地（放弃本地未推送的改动） */
export async function resolveUseRemote() {
  const detail = status.conflict
  if (!detail?.server_payload) throw new Error('没有可用的服务器数据')
  replaceStateFromRemote(detail.server_payload)
  markSynced(detail.server_version)
  clearDirty()
  setStatus({ state: 'synced', version: detail.server_version, message: '已采用云端版本', conflict: null })
}

/** 用本地覆盖服务器 */
export async function resolveUseLocal() {
  return push({ force: true })
}

/** 关掉冲突提示但不动数据（用户先想继续编辑、稍后再决定） */
export function dismissConflict() {
  setStatus({ state: 'error', message: '有未解决的版本冲突，改动暂存本机', conflict: null })
}

/** 导出服务器冲突版本的 JSON，供用户手工比对 */
export function exportConflictPayload() {
  const detail = status.conflict
  if (!detail?.server_payload) return null
  return JSON.stringify(detail.server_payload, null, 2)
}

// ---------- 附件 ----------

export function fileUrl(storageKey) {
  return `${API_BASE}/files/${storageKey}`
}

export async function uploadFile(file) {
  const form = new FormData()
  form.append('file', file, file.name)
  let resp
  try {
    // 不能带 Content-Type：浏览器要自己加 boundary。
    // 但必须带 credentials，否则无 Cookie → 401。
    resp = await fetch(`${API_BASE}/files`, {
      method: 'POST',
      body: form,
      credentials: 'include',
    })
  } catch (err) {
    throw new SyncError(`附件上传失败（网络）：${err.message}`, 'offline')
  }
  const text = await resp.text()
  const body = text ? JSON.parse(text) : null
  if (!resp.ok) {
    if (resp.status === 401) {
      throw new SyncError('请先登录', 'unauthorized', body)
    }
    throw new SyncError(body?.error?.message || `附件上传失败（HTTP ${resp.status}）`, 'http', body)
  }
  return body
}

export async function deleteRemoteFile(storageKey) {
  try {
    const resp = await fetch(`${API_BASE}/files/${storageKey}`, {
      method: 'DELETE',
      credentials: 'include',
    })
    return resp.ok
  } catch {
    return false
  }
}

/**
 * 取附件内容。
 *
 * 不能直接用 <img src={fileUrl(key)}>：那是浏览器的裸请求，
 * 虽然同源会带上 Cookie，但**出错时拿不到状态码**，
 * 401（未登录）和 404（不存在）在界面上都会显示成一个碎图。
 * 走 fetch 才能区分这两种情况并给出正确提示。
 */
export async function fetchRemoteFile(storageKey) {
  const resp = await fetch(`${API_BASE}/files/${storageKey}`, { credentials: 'include' })
  if (resp.status === 401) throw new SyncError('请先登录', 'unauthorized')
  if (!resp.ok) throw new SyncError('附件不存在或无权访问', 'http')
  return resp.blob()
}

/** 探活：用来在 UI 上区分"后端没起"和"没数据" */
export async function ping() {
  try {
    await request('/health')
    return true
  } catch {
    return false
  }
}

/** 附件存储占用（服务器端统计）。README 里展示给用户看"图片占了多少空间"。 */
export async function fetchStorageStats() {
  return request('/files/-/stats')
}

// ---------- React 绑定 ----------

/** 订阅同步状态，供状态条使用 */
export function useSyncStatus() {
  return useSyncExternalStore(subscribeSync, getSyncStatus, getSyncStatus)
}