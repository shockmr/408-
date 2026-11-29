// 同步状态条 + 冲突裁决弹窗。
//
// 这一块的唯一职责是"让用户知道数据到底在哪"：
//   - 已同步 → 一行淡淡的绿点 + 时间，不打扰
//   - 离线   → 黄条，明确说"改动已存本机，联网后自动上传"
//   - 冲突   → 必须拦住，让用户在两份数据里选一份，不能替他猜
//
// 冲突弹窗刻意不提供"自动合并"：整份文档是嵌套结构，
// 自动合并两份改过的错题/日志无法保证语义正确，宁可让用户选。
import { useState } from 'react'
import Icon from './Icon'
import {
  useSyncStatus,
  resolveUseRemote,
  resolveUseLocal,
  exportConflictPayload,
  getDeviceId,
} from '../utils/cloudSync'

const STATE_STYLE = {
  idle: { dot: 'bg-slate-300', text: 'text-slate-400', label: '未同步' },
  syncing: { dot: 'bg-blue-400 animate-pulse', text: 'text-slate-500', label: '同步中' },
  synced: { dot: 'bg-emerald-500', text: 'text-slate-400', label: '已同步' },
  offline: { dot: 'bg-amber-400', text: 'text-amber-600', label: '离线' },
  error: { dot: 'bg-rose-400', text: 'text-rose-600', label: '同步异常' },
  conflict: { dot: 'bg-rose-500 animate-pulse', text: 'text-rose-600', label: '版本冲突' },
}

const timeOf = (ts) => {
  if (!ts) return ''
  const d = new Date(ts)
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

// 服务器返回的时间是不带时区后缀的 UTC 字符串（如 2026-10-28T04:29:51.864247）。
// 直接 new Date() 会被浏览器按本地时间解释，显示就差了整整一个时区。
// 补上 Z 再解析，才是真正的 UTC。
const parseServerTime = (s) => {
  if (!s) return '未知时间'
  const raw = String(s)
  const iso = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '未知时间' : d.toLocaleString('zh-CN')
}

// 侧栏底部的一行状态。compact 用于移动端顶部条。
export function SyncIndicator({ onOpenConflict }) {
  const status = useSyncStatus()
  const style = STATE_STYLE[status.state] || STATE_STYLE.idle

  if (status.state === 'conflict') {
    return (
      <button
        onClick={onOpenConflict}
        className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-xs font-medium text-rose-700 bg-rose-50 border border-rose-200 hover:bg-rose-100 transition-colors duration-200 cursor-pointer"
      >
        <span className={`w-1.5 h-1.5 rounded-full ${style.dot}`} />
        版本冲突，需要你决定
      </button>
    )
  }

  return (
    <div className="flex items-center gap-2 px-3 py-1.5" title={status.message || style.label}>
      <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${style.dot}`} />
      <span className={`text-[11px] leading-4 truncate ${style.text}`}>
        {style.label}
        {status.state === 'synced' && status.at ? ` · ${timeOf(status.at)}` : ''}
      </span>
    </div>
  )
}

// 移动端顶部的一个小圆点。空间太小放不下文字，冲突时换成可点的红按钮。
export function MobileSyncDot({ onOpenConflict }) {
  const status = useSyncStatus()
  const style = STATE_STYLE[status.state] || STATE_STYLE.idle

  if (status.state === 'conflict') {
    return (
      <button
        onClick={onOpenConflict}
        className="flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium text-rose-700 bg-rose-50 border border-rose-200 cursor-pointer whitespace-nowrap"
      >
        <span className={`w-1.5 h-1.5 rounded-full ${style.dot}`} />
        冲突
      </button>
    )
  }

  return (
    <span
      className="flex items-center gap-1.5 px-2 text-[11px] text-slate-400 whitespace-nowrap"
      title={status.message || style.label}
    >
      <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${style.dot}`} />
      {style.label}
    </span>
  )
}

// 离线/异常的提示条，挂在内容区顶部
export function SyncAlert({ onRetry }) {
  const status = useSyncStatus()
  if (status.state !== 'offline' && status.state !== 'error') return null

  return (
    <div className="shrink-0 px-4 py-2 bg-amber-50 border-b border-amber-200 flex items-center gap-2">
      <span className="text-amber-600 text-sm leading-5">⚠</span>
      <p className="flex-1 text-xs text-amber-800 leading-5">
        {status.message || '同步服务不可用'}
      </p>
      <button
        onClick={onRetry}
        className="shrink-0 text-xs font-medium text-amber-800 underline hover:text-amber-900 cursor-pointer"
      >
        重试
      </button>
    </div>
  )
}

// 冲突裁决弹窗。两份数据必须都摆在明面上，用户才敢点。
export function ConflictDialog({ open, onClose }) {
  const status = useSyncStatus()
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState(null)

  // 冲突已解决（状态不再是 conflict）时自动关掉，避免用户对着过期的弹窗做决定
  if (!open || status.state !== 'conflict') return null

  const detail = status.conflict || {}
  const serverAt = parseServerTime(detail.synced_at)
  const remoteDevice = detail.updated_by || '另一台设备'

  const run = async (kind) => {
    setBusy(kind)
    setMsg(null)
    try {
      if (kind === 'remote') await resolveUseRemote()
      else await resolveUseLocal()
      onClose?.()
    } catch (err) {
      setMsg(`操作失败：${err.message}`)
    } finally {
      setBusy('')
    }
  }

  const downloadRemote = () => {
    const json = exportConflictPayload()
    if (!json) return setMsg('服务器上没有可导出的数据')
    const blob = new Blob([json], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `云端冲突版本-${new Date().toISOString().slice(0, 10)}.json`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="版本冲突处理"
    >
      <div className="absolute inset-0 bg-slate-900/40" />
      <div className="relative w-full max-w-lg bg-white rounded-xl border border-slate-200 shadow-xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <span className="w-2 h-2 rounded-full bg-rose-500" />
          <h2 className="text-sm font-semibold text-slate-900">云端和本机都有改动</h2>
        </div>

        <div className="px-5 py-4 space-y-3">
          <p className="text-xs text-slate-600 leading-relaxed">
            同一份数据在两处被分别修改过，系统没有替你合并（自动合并会把错题、日志这类
            结构化内容拼坏）。请选一份作为准，另一份会被覆盖。
          </p>

          <div className="rounded-lg border border-slate-200 divide-y divide-slate-100 text-xs">
            <div className="px-3 py-2 flex items-start gap-2">
              <span className="shrink-0 w-14 text-slate-400">云端</span>
              <div className="flex-1 text-slate-700">
                <p>版本 v{detail.server_version ?? '?'}</p>
                <p className="text-slate-400 mt-0.5">
                  {remoteDevice} · {serverAt}
                </p>
              </div>
            </div>
            <div className="px-3 py-2 flex items-start gap-2">
              <span className="shrink-0 w-14 text-slate-400">本机</span>
              <div className="flex-1 text-slate-700">
                <p>基于版本 v{detail.base_version ?? '?'} 修改后未提交</p>
                <p className="text-slate-400 mt-0.5">这台设备 · {getDeviceId()}</p>
              </div>
            </div>
          </div>

          {msg && (
            <div className="px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">
              {msg}
            </div>
          )}

          <div className="space-y-2 pt-1">
            <button
              onClick={() => run('local')}
              disabled={!!busy}
              className="w-full flex items-center gap-2 px-3 py-2.5 rounded-lg text-sm font-medium bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50 transition-colors duration-200 cursor-pointer"
            >
              <Icon name="download" className="w-4 h-4" />
              {busy === 'local' ? '正在上传本机版本…' : '用本机版本覆盖云端'}
            </button>
            <button
              onClick={() => run('remote')}
              disabled={!!busy}
              className="w-full flex items-center gap-2 px-3 py-2.5 rounded-lg text-sm font-medium border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50 transition-colors duration-200 cursor-pointer"
            >
              <Icon name="clock" className="w-4 h-4" />
              {busy === 'remote' ? '正在载入云端版本…' : '放弃本机改动，用云端版本'}
            </button>
            <button
              onClick={downloadRemote}
              disabled={!!busy}
              className="w-full text-xs text-slate-500 hover:text-slate-800 underline py-1 cursor-pointer"
            >
              先把云端那份导出成 JSON（手工比对后再决定）
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}