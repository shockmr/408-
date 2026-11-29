/**
 * 登录 / 注册面板。
 *
 * 视觉主题：答题卡 / 准考证 —— 卡头编号、裁切角标、纸墨配色。
 * 红色只用于错误标记（像批卷），主按钮用墨黑，避免"红色=CTA"的俗套。
 *
 * 交互上的几个刻意选择：
 *  1. 不自动聚焦输入框。自动聚焦会让键盘用户按第一个 Tab 就跳过账号框，
 *     触屏上还会立刻弹软键盘遮住布局。
 *  2. 校验失败才显示红框，用户一改字就撤掉，不等到下次提交。
 *  3. 载入态把按钮文字换成转圈 —— 提交后必须立刻有反馈，
 *     否则用户会连点，产生重复注册请求。
 *  4. 所有文案说"下一步做什么"，不说"出错了"。
 */

import { useState, useRef, useCallback } from 'react'
import { login, register, getDeviceId } from '../utils/auth'

const APP_VERSION = typeof __APP_VERSION__ === 'undefined' ? 'dev' : __APP_VERSION__

// 账号既可以是邮箱，也可以是用户名（不含 @）。
// 与后端 crud/users.py 的 _EMAIL_RE / _USERNAME_RE 保持同一份口径 ——
// 前端只是提前给提示，真正的判定仍在服务端。
// 账号是纯用户名，不是邮箱。规则与后端 crud/users.py 的 _USERNAME_RE 一致：
// 2-32 位，字母/数字/下划线/点/中划线，必须以字母或数字开头。
// 前端只是提前给友好提示，真正的判定在服务端。
const RE_USERNAME = /^[a-z0-9][a-z0-9_.-]{1,31}$/

function isValidUsername(v) {
  return RE_USERNAME.test(String(v).trim().toLowerCase())
}

/** 一个自绘的输入框，把"红框 + 红字"的校验样式收在一处 */
function Field({ id, label, type = 'text', autoComplete, placeholder, value, onChange, error, hint, peek }) {
  const [revealed, setRevealed] = useState(false)
  const actualType = peek && revealed ? 'text' : type
  const invalid = Boolean(error)

  return (
    <div className="mb-4">
      <label htmlFor={id} className="mb-1.5 block text-[12px] font-medium text-ink-2">
        {label}
      </label>

      <div className="relative">
        <input
          id={id}
          type={actualType}
          autoComplete={autoComplete}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-invalid={invalid}
          aria-describedby={invalid ? `${id}-err` : undefined}
          className={[
            'field-input h-[42px] w-full rounded-sm border bg-white px-3 text-[14px] text-ink',
            'placeholder:text-[#7a7368] transition-colors duration-150',
            peek ? 'pr-14' : '',
            invalid ? 'border-seal' : 'border-rule hover:border-[#c9c3b6]',
          ].join(' ')}
        />
        {peek && (
          <button
            type="button"
            onClick={() => setRevealed((v) => !v)}
            aria-label={revealed ? '隐藏密码' : '显示密码'}
            className="absolute right-1 top-1 h-10 rounded-sm px-3 text-[11.5px] text-ink-3 hover:text-ink focus-visible:outline-2 focus-visible:outline-ink"
          >
            {revealed ? '隐藏' : '显示'}
          </button>
        )}
      </div>

      {/* 常驻 DOM 只切换显示，避免 aria-describedby 指向不存在的节点 */}
      <p
        id={`${id}-err`}
        className={`mt-1.5 text-[12px] leading-relaxed text-seal ${invalid ? 'block' : 'hidden'}`}
      >
        {error || hint}
      </p>
    </div>
  )
}

function Notice({ tone, text }) {
  if (!text) return null
  const styles =
    tone === 'ok'
      ? 'border-[#d3ded5] bg-[#f0f4f0] text-[#2f4c38]'
      : 'border-[#efd3ce] bg-[#fbf0ee] text-[#7e2a21]'
  return (
    <div
      role="status"
      aria-live="polite"
      className={`mb-4 flex items-start gap-2 rounded-sm border px-3 py-2.5 text-[12.5px] leading-relaxed ${styles}`}
    >
      <span className="w-4 flex-none text-center font-mono opacity-75">{tone === 'ok' ? '✓' : '!'}</span>
      <span>{text}</span>
    </div>
  )
}

const SPINNER = (
  <span
    aria-hidden="true"
    className="h-3.5 w-3.5 animate-spin rounded-full border-[1.5px] border-paper/35 border-t-paper motion-reduce:animate-none"
  />
)

export default function LoginPanel({ onDone }) {
  const [tab, setTab] = useState('login')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)

  const tabRefs = useRef([])

  // 登录表单
  const [liUser, setLiUser] = useState('')
  const [liPass, setLiPass] = useState('')
  const [liErr, setLiErr] = useState({})

  // 注册表单
  const [rgUser, setRgUser] = useState('')
  const [rgPass, setRgPass] = useState('')
  const [rgPass2, setRgPass2] = useState('')
  const [rgAgree, setRgAgree] = useState(false)
  const [rgErr, setRgErr] = useState({})

  const say = useCallback((text, tone = 'error') => setNotice(text ? { text, tone } : null), [])

  const switchTab = (next) => {
    setTab(next)
    say(null)
    // 切换时清掉红框，不让上一页的校验态留到下一页
    setLiErr({})
    setRgErr({})
  }

  // 键盘左右键切标签，符合 tablist 惯例
  const onTabKey = (e, idx) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
    e.preventDefault()
    const next = idx === 0 ? 'register' : 'login'
    switchTab(next)
    tabRefs.current[next === 'login' ? 0 : 1]?.focus()
  }

  const doLogin = async (e) => {
    e.preventDefault()
    say(null)

    const err = {}
    if (!isValidUsername(liUser)) err.username = '请输入 2-32 位字母、数字、下划线或中划线。'
    if (!liPass) err.password = '请输入密码。'
    setLiErr(err)
    if (Object.keys(err).length) return

    setBusy(true)
    try {
      await login({ username: liUser.trim(), password: liPass, deviceId: getDeviceId() })
      onDone?.()
    } catch (ex) {
      // 服务端把"账号不存在"和"密码错"合并成同一句话，这里原样呈现
      say(ex.kind === 'offline' ? '连不上服务器，请检查网络后重试。' : ex.message)
      setLiPass('')
    } finally {
      setBusy(false)
    }
  }

  const doRegister = async (e) => {
    e.preventDefault()
    say(null)

    const err = {}
    if (!isValidUsername(rgUser)) err.username = '请输入 2-32 位字母、数字、下划线或中划线。'
    if (rgPass.length < 8) err.password = '密码至少 8 位。'
    if (rgPass2 !== rgPass) err.password2 = '两次输入的密码不一致。'
    setRgErr(err)
    if (Object.keys(err).length) return

    if (!rgAgree) {
      say('请先勾选同意服务条款，再创建账号。')
      return
    }

    setBusy(true)
    try {
      await register({ username: rgUser.trim(), password: rgPass })
      say('账号已创建，正在进入…', 'ok')
      onDone?.()
    } catch (ex) {
      say(ex.kind === 'offline' ? '连不上服务器，请检查网络后重试。' : ex.message)
    } finally {
      setBusy(false)
    }
  }

  const isLogin = tab === 'login'

  return (
    <div className="login-desk grid min-h-screen place-items-center px-5 py-8">
      <main className="login-sheet relative w-full max-w-[428px] rounded-[3px] border border-rule bg-paper px-[30px] pb-[26px] pt-[30px] shadow-[inset_0_1px_0_rgba(255,255,255,.9),0_1px_2px_rgba(26,25,23,.05),0_12px_28px_-12px_rgba(26,25,23,.16),0_32px_64px_-32px_rgba(26,25,23,.14)]">
        {/* 卡头：像卷头的考试编号与科目 */}
        <div className="flex items-baseline justify-between gap-3 border-b border-rule pb-[11px] font-mono text-[10.5px] tracking-[0.08em]">
          <span className="text-seal">NO. 408</span>
          <span className="tracking-[0.14em] text-ink-2">考研进度追踪</span>
        </div>

        <div className="mb-6 mt-[22px]">
          <h1 className="mb-[7px] font-serif text-[26px] font-semibold leading-[1.3] tracking-[0.01em] text-ink">
            {isLogin ? '继续你的进度' : '建立你的档案'}
          </h1>
          <p className="m-0 text-[13px] leading-relaxed text-ink-2">
            {isLogin
              ? '登录后自动载入你在其他设备上的记录。'
              : '只需账号和密码，数据随后会自动同步。'}
          </p>
        </div>

        <div role="tablist" aria-label="登录或注册" className="mb-[22px] flex gap-[22px] border-b border-rule">
          {[
            { key: 'login', label: '登录' },
            { key: 'register', label: '注册' },
          ].map((t, i) => (
            <button
              key={t.key}
              ref={(el) => {
                tabRefs.current[i] = el
              }}
              role="tab"
              id={`tab-${t.key}`}
              aria-selected={tab === t.key}
              aria-controls={`form-${t.key}`}
              tabIndex={tab === t.key ? 0 : -1}
              onClick={() => switchTab(t.key)}
              onKeyDown={(e) => onTabKey(e, i)}
              className={[
                '-mb-px cursor-pointer border-0 border-b-2 border-solid bg-transparent pb-[9px] pt-0',
                'text-[13.5px] font-medium transition-colors duration-150',
                'focus-visible:rounded-t-sm focus-visible:outline-2 focus-visible:outline-offset-[3px] focus-visible:outline-ink',
                tab === t.key
                  ? 'border-b-ink text-ink'
                  : 'border-b-transparent text-ink-3 hover:text-ink-2',
              ].join(' ')}
            >
              {t.label}
            </button>
          ))}
        </div>

        <Notice tone={notice?.tone} text={notice?.text} />

        {isLogin ? (
          <form id="form-login" role="tabpanel" aria-labelledby="tab-login" onSubmit={doLogin} noValidate>
            <Field
              id="li-email"
              label="账号"
              type="text"
              autoComplete="username"
              placeholder="用户名"
              value={liUser}
              onChange={(v) => {
                setLiUser(v)
                if (liErr.username) setLiErr((p) => ({ ...p, username: '' }))
              }}
              error={liErr.username}
            />
            <Field
              id="li-pass"
              label="密码"
              type="password"
              autoComplete="current-password"
              placeholder="至少 8 位"
              value={liPass}
              onChange={(v) => {
                setLiPass(v)
                if (liErr.password) setLiErr((p) => ({ ...p, password: '' }))
              }}
              error={liErr.password}
              peek
            />

            <div className="mb-5 mt-1 flex items-center justify-between gap-3 text-[12.5px]">
              <label className="inline-flex select-none items-center gap-[7px] text-ink-2">
                <input type="checkbox" className="check-box" defaultChecked />
                <span>记住这台设备</span>
              </label>
              <span className="text-[12.5px] text-ink-3" title="会话有效期 30 天，无需手动续期">
                30 天内免登录
              </span>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="inline-flex h-11 w-full cursor-pointer items-center justify-center gap-2 rounded-sm border border-ink bg-ink text-[14px] font-medium tracking-[0.02em] text-paper transition-colors duration-150 hover:bg-black focus-visible:outline-2 focus-visible:outline-offset-[3px] focus-visible:outline-ink active:translate-y-px disabled:cursor-not-allowed disabled:opacity-60"
            >
              {busy ? (
                <>
                  {SPINNER}
                  登录中…
                </>
              ) : (
                '登录'
              )}
            </button>
          </form>
        ) : (
          <form id="form-register" role="tabpanel" aria-labelledby="tab-register" onSubmit={doRegister} noValidate>
            <Field
              id="rg-email"
              label="账号"
              type="text"
              autoComplete="username"
              placeholder="用户名"
              value={rgUser}
              onChange={(v) => {
                setRgUser(v)
                if (rgErr.username) setRgErr((p) => ({ ...p, username: '' }))
              }}
              error={rgErr.username}
            />
            <Field
              id="rg-pass"
              label="密码"
              type="password"
              autoComplete="new-password"
              placeholder="至少 8 位"
              value={rgPass}
              onChange={(v) => {
                setRgPass(v)
                if (rgErr.password) setRgErr((p) => ({ ...p, password: '' }))
              }}
              error={rgErr.password}
              peek
            />
            <Field
              id="rg-pass2"
              label="确认密码"
              type="password"
              autoComplete="new-password"
              placeholder="再输入一次"
              value={rgPass2}
              onChange={(v) => {
                setRgPass2(v)
                if (rgErr.password2) setRgErr((p) => ({ ...p, password2: '' }))
              }}
              error={rgErr.password2}
            />

            <div className="mb-5 flex items-center gap-3 text-[12.5px]">
              <label className="inline-flex select-none items-center gap-[7px] text-ink-2">
                <input
                  type="checkbox"
                  className="check-box"
                  checked={rgAgree}
                  onChange={(e) => setRgAgree(e.target.checked)}
                />
                <span>我已阅读并同意服务条款</span>
              </label>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="inline-flex h-11 w-full cursor-pointer items-center justify-center gap-2 rounded-sm border border-ink bg-ink text-[14px] font-medium tracking-[0.02em] text-paper transition-colors duration-150 hover:bg-black focus-visible:outline-2 focus-visible:outline-offset-[3px] focus-visible:outline-ink active:translate-y-px disabled:cursor-not-allowed disabled:opacity-60"
            >
              {busy ? (
                <>
                  {SPINNER}
                  创建中…
                </>
              ) : (
                '创建账号'
              )}
            </button>
          </form>
        )}

        <div className="mt-[22px] flex items-center justify-between gap-3 border-t border-rule pt-[14px] text-[11.5px] text-ink-3">
          <span className="inline-flex items-center gap-1.5">
            <i className="h-1.5 w-1.5 flex-none rounded-full bg-[#7c8c6e] shadow-[0_0_0_3px_rgba(124,140,110,.14)]" />
            数据仅本账号可见
          </span>
          <span className="font-mono">v{APP_VERSION}</span>
        </div>
      </main>
    </div>
  )
}