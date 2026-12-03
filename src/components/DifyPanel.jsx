// 后台管理器：把考研账号和 Dify 账号打通，一键免密进 Dify 控制台。
//
// 免密的实现不在前端：后端拿着绑定的 Dify 凭据去 Dify 换一张新的登录
// Cookie，通过 /dify/handoff 的响应头下发。Cookie 按主机名匹配、不区分端口，
// 所以浏览器访问 localhost 上的 Dify 时会自动带上，表现为"点开就是登录状态"。
// 前端这里只负责：发起请求 → 拿到 url → 新开标签。
import { useEffect, useState } from 'react'
import Icon from './Icon'
import { getApiBase } from '../utils/cloudSync'

const API_BASE = getApiBase()

async function call(path, options = {}) {
  const resp = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (resp.status === 204) return null

  let body = null
  try {
    body = await resp.json()
  } catch {
    body = null
  }
  if (!resp.ok) {
    // 后端统一错误信封：{ error: { message } }，兜底再取 detail
    const msg =
      body?.error?.message || body?.detail || body?.message || `请求失败（${resp.status}）`
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
  }
  return body
}

const fmtTime = (iso) => {
  if (!iso) return '从未'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '从未'
  return d.toLocaleString('zh-CN', { hour12: false })
}

export default function DifyPanel({ onClose }) {
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [editing, setEditing] = useState(false)

  const load = async () => {
    setLoading(true)
    try {
      const s = await call('/dify/status')
      setStatus(s)
      setEmail(s?.email || '')
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  // 新标签必须同步打开，否则会被浏览器当弹窗拦掉：
  // 先开一个空白页拿到窗口句柄，拿到 url 后再把它的 location 换掉。
  const openDify = async () => {
    setError('')
    setNotice('')
    setBusy(true)
    const win = window.open('', '_blank')
    try {
      const out = await call('/dify/handoff', { method: 'POST' })
      if (win) {
        win.location.href = out.url
      } else {
        // 被拦截时退回同标签跳转，至少不会什么都没发生
        window.location.href = out.url
      }
      if (!out.auto_login) {
        setNotice(out.message || 'Dify 未下发登录凭据，可能需要在 Dify 页面手动登录一次')
      } else {
        setNotice('已在新标签页打开 Dify，且已自动登录')
      }
      load()
    } catch (err) {
      if (win) win.close()
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const bindThenOpen = async () => {
    setError('')
    setNotice('')
    if (!email.trim() || (!password.trim() && !status?.bound)) {
      setError('请填写 Dify 的登录邮箱和密码')
      return
    }
    setBusy(true)
    try {
      await call('/dify/bind', {
        method: 'POST',
        body: JSON.stringify({ email: email.trim(), password: password.trim() }),
      })
      setPassword('')
      setEditing(false)
      await load()
      setNotice('绑定成功')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const unbind = async () => {
    if (!confirm('解除绑定后，后台管理器将无法再免密进入 Dify。继续？')) return
    setBusy(true)
    setError('')
    try {
      await call('/dify/bind', { method: 'DELETE' })
      setStatus((prev) => ({ ...prev, bound: false, email: null, last_error: null }))
      setEmail('')
      setNotice('已解除绑定')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const showForm = !status?.bound || editing
  const field =
    'w-full px-3 py-2 rounded-lg border border-slate-200 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-blue-500'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="后台管理器"
    >
      <div className="absolute inset-0 bg-slate-900/30" onClick={busy ? undefined : onClose} />
      <div className="relative w-full max-w-lg bg-white rounded-xl border border-slate-200 shadow-xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <Icon name="settings" className="w-4 h-4 text-slate-500" />
          <h2 className="text-sm font-semibold text-slate-900">后台管理器</h2>
          <button
            onClick={onClose}
            disabled={busy}
            className="ml-auto w-7 h-7 flex items-center justify-center rounded-md text-slate-400 hover:text-slate-700 hover:bg-slate-100 disabled:opacity-40 cursor-pointer"
            aria-label="关闭"
          >
            <Icon name="x" className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          <p className="text-xs text-slate-500 leading-relaxed">
            用考研账号一键进入 Dify 控制台。绑定一次之后，点「打开 Dify」会直接进入已登录状态，
            不用再输密码。
          </p>

          {loading ? (
            <p className="text-sm text-slate-400">正在读取绑定状态…</p>
          ) : (
            <>
              <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2.5 text-xs text-slate-600 space-y-1">
                <div className="flex justify-between gap-3">
                  <span className="text-slate-400">Dify 地址</span>
                  <span className="font-mono">{status?.dify_base_url || '—'}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span className="text-slate-400">绑定状态</span>
                  <span className={status?.bound ? 'text-emerald-600' : 'text-amber-600'}>
                    {status?.bound ? '已绑定' : '未绑定'}
                  </span>
                </div>
                {status?.bound && (
                  <>
                    <div className="flex justify-between gap-3">
                      <span className="text-slate-400">Dify 账号</span>
                      <span className="truncate font-mono">{status.email}</span>
                    </div>
                    <div className="flex justify-between gap-3">
                      <span className="text-slate-400">上次跳转</span>
                      <span>{fmtTime(status.last_login_at)}</span>
                    </div>
                  </>
                )}
                {status?.last_error && (
                  <div className="flex justify-between gap-3 text-rose-600">
                    <span className="text-rose-400">最近错误</span>
                    <span className="truncate text-right">{status.last_error}</span>
                  </div>
                )}
              </div>

              {showForm && (
                <div className="space-y-2.5">
                  <label className="block">
                    <span className="text-[11px] text-slate-500">Dify 登录邮箱</span>
                    <input
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="例如 admin@example.com"
                      className={field}
                      autoComplete="username"
                    />
                  </label>
                  <label className="block">
                    <span className="text-[11px] text-slate-500">
                      Dify 密码
                      {status?.bound && <span className="text-slate-400">（留空则不修改）</span>}
                    </span>
                    <input
                      type="password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="••••••••"
                      className={field}
                      autoComplete="current-password"
                    />
                  </label>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    密码会用服务端主密钥加密后存入本地数据库，仅用于换取 Dify 的登录票据，
                    不会明文保存，也不会回传到前端。
                  </p>
                </div>
              )}

              {error && (
                <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
                  {error}
                </div>
              )}
              {notice && (
                <div className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-700">
                  {notice}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                {showForm ? (
                  <button
                    onClick={bindThenOpen}
                    disabled={busy}
                    className="px-3.5 py-2 rounded-lg bg-blue-600 text-white text-xs font-medium hover:bg-blue-700 disabled:opacity-50 cursor-pointer"
                  >
                    {busy ? '处理中…' : '绑定'}
                  </button>
                ) : (
                  <button
                    onClick={openDify}
                    disabled={busy}
                    className="px-3.5 py-2 rounded-lg bg-blue-600 text-white text-xs font-medium hover:bg-blue-700 disabled:opacity-50 cursor-pointer"
                  >
                    {busy ? '正在登录 Dify…' : '打开 Dify'}
                  </button>
                )}

                {status?.bound && !editing && (
                  <>
                    <button
                      onClick={() => setEditing(true)}
                      disabled={busy}
                      className="px-3.5 py-2 rounded-lg border border-slate-200 text-slate-600 text-xs font-medium hover:bg-slate-50 disabled:opacity-50 cursor-pointer"
                    >
                      换绑账号
                    </button>
                    <button
                      onClick={unbind}
                      disabled={busy}
                      className="px-3.5 py-2 rounded-lg border border-rose-200 text-rose-600 text-xs font-medium hover:bg-rose-50 disabled:opacity-50 cursor-pointer"
                    >
                      解除绑定
                    </button>
                  </>
                )}

                {editing && (
                  <button
                    onClick={() => {
                      setEditing(false)
                      setPassword('')
                      setError('')
                    }}
                    disabled={busy}
                    className="px-3.5 py-2 rounded-lg border border-slate-200 text-slate-600 text-xs font-medium hover:bg-slate-50 cursor-pointer"
                  >
                    取消
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
