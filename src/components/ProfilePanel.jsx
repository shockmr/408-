// 个人信息面板：报考信息 + 联系方式 + 备考宣言。
//
// 为什么单独一张表、单独一个面板：
//   users 是凭据表（用户名、密码哈希、会话版本），个人信息属于业务数据。
//   两者混在一起会让"改个报考院校"也碰一次用户的登录凭据行，
//   既没必要，也让权限边界变模糊。
//
// 接口层面：GET/PATCH /auth/profile 都不接收 user_id ——
// 服务端从 Cookie 会话里取当前用户，客户端无法指定"我要改谁的资料"。
import { useEffect, useState } from 'react'
import Icon from './Icon'
import { getProfile, updateProfile } from '../utils/auth'

function Row({ id, label, hint, children }) {
  return (
    <div className="flex items-start gap-3 py-2.5">
      <label htmlFor={id} className="w-[72px] shrink-0 pt-1.5 text-[12.5px] text-slate-600">
        {label}
      </label>
      <div className="min-w-0 flex-1">
        {children}
        {hint && <p className="mt-1 text-[11px] text-slate-400">{hint}</p>}
      </div>
    </div>
  )
}

const inputClass =
  'w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-[13px] text-slate-800 focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/15'

export default function ProfilePanel({ onClose, user }) {
  const [form, setForm] = useState({
    real_name: '',
    target_school: '',
    target_major: '',
    phone: '',
    bio: '',
    exam_year: '',
    target_score: '',
  })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState(null) // { tone, text }

  useEffect(() => {
    let alive = true
    getProfile()
      .then((p) => {
        if (!alive) return
        setForm({
          real_name: p.real_name || '',
          target_school: p.target_school || '',
          target_major: p.target_major || '',
          phone: p.phone || '',
          bio: p.bio || '',
          // 数字字段用字符串托管，否则输入框清空时会变成 NaN
          exam_year: p.exam_year == null ? '' : String(p.exam_year),
          target_score: p.target_score == null ? '' : String(p.target_score),
        })
      })
      .catch((e) => alive && setMsg({ tone: 'err', text: `读取失败：${e.message}` }))
      .finally(() => alive && setLoading(false))
    return () => {
      alive = false
    }
  }, [])

  const set = (key) => (e) => {
    setForm((f) => ({ ...f, [key]: e.target.value }))
    setMsg(null)
  }

  const save = async () => {
    setSaving(true)
    setMsg(null)
    try {
      // 只发真正有值的数字字段：空字符串要发 null（表示清空），
      // 而不是发 "" 让后端去猜。
      const payload = {
        real_name: form.real_name,
        target_school: form.target_school,
        target_major: form.target_major,
        phone: form.phone,
        bio: form.bio,
        exam_year: form.exam_year === '' ? null : Number(form.exam_year),
        target_score: form.target_score === '' ? null : Number(form.target_score),
      }
      await updateProfile(payload)
      setMsg({ tone: 'ok', text: '已保存' })
    } catch (e) {
      setMsg({ tone: 'err', text: e.message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="个人信息"
    >
      <div className="absolute inset-0 bg-slate-900/30" onClick={saving ? undefined : onClose} />

      <div className="relative flex max-h-[86vh] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
        <div className="flex items-center gap-2 border-b border-slate-100 px-5 py-3.5">
          <Icon name="user" className="h-4 w-4 text-slate-500" />
          <h2 className="text-sm font-semibold text-slate-900">个人信息</h2>
          <span className="ml-1 truncate text-[11px] text-slate-400">
            {user ? `@${user.username} · ID ${user.id}` : ''}
          </span>
          <button
            onClick={onClose}
            disabled={saving}
            className="ml-auto flex h-7 w-7 cursor-pointer items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-40"
            aria-label="关闭"
          >
            <Icon name="x" className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-2">
          {loading ? (
            <p className="py-6 text-center text-[13px] text-slate-400">读取中…</p>
          ) : (
            <div className="divide-y divide-slate-50">
              <Row id="pf-name" label="真实姓名">
                <input
                  id="pf-name"
                  className={inputClass}
                  value={form.real_name}
                  onChange={set('real_name')}
                  placeholder="用于导出与打印，可留空"
                  maxLength={64}
                />
              </Row>

              <Row id="pf-school" label="报考院校">
                <input
                  id="pf-school"
                  className={inputClass}
                  value={form.target_school}
                  onChange={set('target_school')}
                  placeholder="例如：清华大学"
                  maxLength={128}
                />
              </Row>

              <Row id="pf-major" label="报考专业">
                <input
                  id="pf-major"
                  className={inputClass}
                  value={form.target_major}
                  onChange={set('target_major')}
                  placeholder="例如：计算机科学与技术"
                  maxLength={128}
                />
              </Row>

              <Row id="pf-year" label="考试年份" hint="四位数年份，例如 2027">
                <input
                  id="pf-year"
                  className={inputClass}
                  value={form.exam_year}
                  onChange={set('exam_year')}
                  inputMode="numeric"
                  placeholder="2027"
                />
              </Row>

              <Row id="pf-score" label="目标总分" hint="四科满分合计 500">
                <input
                  id="pf-score"
                  className={inputClass}
                  value={form.target_score}
                  onChange={set('target_score')}
                  inputMode="numeric"
                  placeholder="400"
                />
              </Row>

              <Row id="pf-phone" label="联系电话">
                <input
                  id="pf-phone"
                  className={inputClass}
                  value={form.phone}
                  onChange={set('phone')}
                  placeholder="可选"
                  maxLength={32}
                />
              </Row>

              <Row id="pf-bio" label="备考宣言">
                <textarea
                  id="pf-bio"
                  className={`${inputClass} min-h-[64px] resize-y`}
                  value={form.bio}
                  onChange={set('bio')}
                  placeholder="写给半年后的自己（可留空）"
                  maxLength={2000}
                />
              </Row>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2 border-t border-slate-100 px-5 py-3">
          {msg && (
            <p
              role="status"
              className={`flex-1 text-[12px] ${msg.tone === 'ok' ? 'text-emerald-600' : 'text-rose-600'}`}
            >
              {msg.text}
            </p>
          )}
          {!msg && (
            <p className="flex-1 text-[11.5px] text-slate-400">
              这些内容只属于 <span className="font-medium text-slate-500">ID {user?.id}</span>
              ，其他账号看不到。
            </p>
          )}
          <button
            onClick={onClose}
            disabled={saving}
            className="shrink-0 cursor-pointer rounded-lg border border-slate-200 px-3 py-1.5 text-[12.5px] text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          >
            关闭
          </button>
          <button
            onClick={save}
            disabled={saving || loading}
            className="shrink-0 cursor-pointer rounded-lg bg-blue-600 px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </div>
  )
}