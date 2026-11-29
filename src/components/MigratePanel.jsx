// 数据迁移面板：把现有数据（含离线附件）一次性搬到服务器。
//
// 为什么要单独做一个面板而不是"启动时偷偷传"：
//
//   1. 用户需要知道发生了什么。第一次上云是数据所有权的转移，
//      静默完成会让人怀疑"我的东西是不是已经不在本机了"。
//   2. 附件数量不可预知。几十个 PDF 图传到一半失败，必须能看见进度、
//      能重试，而不是界面卡住什么都不说。
//   3. 迁移必须可重复执行。传到一半断网、换设备再传一次都不该产生重复，
//      也不该把已有 storage_key 的附件再传一遍。
//
// 迁移本身不特殊：附件先上云拿 storage_key 写回文档，然后推一次整份快照。
// 和平时编辑后的自动同步是同一条路径，因此不会出现"迁移的数据和日常数据格式不一致"。
import { useState } from 'react'
import Icon from './Icon'
import { getState, patchAttachmentStorageKeys } from '../store'
import { flushPendingAttachments } from '../utils/attachments'
import { migrateLocalToServer, ping, fetchStorageStats } from '../utils/cloudSync'

const fmtSize = (bytes) => {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

// 统计当前文档规模，给用户一个"要传多少"的直觉
function survey() {
  const s = getState()
  let nodeCount = 0
  let attachCount = 0
  let missingKey = 0

  const walk = (nodes) => {
    for (const n of nodes || []) {
      nodeCount++
      for (const a of n.attachments || []) {
        attachCount++
        if (!a.storage_key) missingKey++
      }
      walk(n.children)
    }
  }
  for (const subject of Object.keys(s.syllabus || {})) walk(s.syllabus[subject])

  let wrongTotal = 0
  let wrongImg = 0
  let wrongImgMissing = 0
  for (const chapters of Object.values(s.wrongQuestions || {})) {
    for (const list of Object.values(chapters || {})) {
      for (const q of list || []) {
        wrongTotal++
        if (q.img?.id) {
          wrongImg++
          if (!q.img.storage_key) wrongImgMissing++
        }
      }
    }
  }

  return {
    nodeCount,
    attachCount,
    missingKey: missingKey + wrongImgMissing,
    wrongTotal,
    wrongImg,
    dailyDays: Object.keys(s.dailyLogs || {}).length,
    exams: (s.exams || []).length,
    payloadBytes: new Blob([JSON.stringify(s)]).size,
  }
}

export default function MigratePanel({ onClose }) {
  const [stat, setStat] = useState(() => survey())
  const [phase, setPhase] = useState('idle') // idle | checking | uploading | pushing | done | error
  const [log, setLog] = useState([])
  const [result, setResult] = useState(null)
  const [serverStats, setServerStats] = useState(null)

  const say = (text) => setLog((prev) => [...prev.slice(-5), text])

  const run = async (overwrite = false) => {
    setPhase('checking')
    if (!overwrite) {
      setLog([])
      setResult(null)
    }

    const alive = await ping()
    if (!alive) {
      setPhase('error')
      say('连不上服务器。请确认网络，或后端服务是否在运行。')
      return
    }
    say('服务器连通')

    try {
      // 第一步：附件上云。
      // flushPendingAttachments 会跳过已上传的（uploaded=true），
      // 所以重复点「开始迁移」不会重复传，只把还缺 key 的补上。
      setPhase('uploading')
      say('正在检查本机附件…')
      const up = await flushPendingAttachments()
      setStat(survey())

      if (up.uploaded > 0) say(`已上传 ${up.uploaded} 个附件`)
      if (up.failed > 0) say(`${up.failed} 个附件暂时传不上去，稍后会自动重试`)

      // 第二步：把 storage_key 写回文档。
      // 不做这步，推上去的文档里附件没有云标识，换设备就是一堆「已丢失」。
      const keyCount = Object.keys(up.keyById || {}).length
      if (keyCount > 0) {
        const patched = patchAttachmentStorageKeys(up.keyById)
        say(`已回填 ${patched} 处附件引用`)
      }

      setStat(survey())

      // 第三步：推整份文档。
      // 用 migrateLocalToServer 而非 pullInitial：迁移的方向是"本机 → 云端"，
      // pullInitial 在云端有数据时会反向覆盖本地，与用户点这个按钮的意图相反。
      setPhase('pushing')
      const r = await migrateLocalToServer({ overwrite })

      if (r.needsConfirm) {
        setPhase('confirm')
        say(`云端已有数据（v${r.serverVersion}），需要你确认是否覆盖`)
        setStat(survey())
        return
      }

      say(`整份数据已上传（v${r.version}）`)

      const stats = await fetchStorageStats().catch(() => null)
      setServerStats(stats)
      setResult({ version: r.version, uploaded: up.uploaded, failed: up.failed })
      setPhase('done')
    } catch (err) {
      setPhase('error')
      say(`迁移中断：${err.message}`)
    }
  }

  const busy = phase === 'checking' || phase === 'uploading' || phase === 'pushing'
  const btn =
    'flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors duration-200 cursor-pointer'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label="迁移数据到服务器"
    >
      <div className="absolute inset-0 bg-slate-900/30" onClick={busy ? undefined : onClose} />
      <div className="relative w-full max-w-lg bg-white rounded-xl border border-slate-200 shadow-xl overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-100 flex items-center gap-2">
          <Icon name="timeline" className="w-4 h-4 text-slate-500" />
          <h2 className="text-sm font-semibold text-slate-900">迁移数据到服务器</h2>
          <button
            onClick={onClose}
            disabled={busy}
            className="ml-auto w-7 h-7 flex items-center justify-center rounded-md text-slate-400 hover:text-slate-700 hover:bg-slate-100 disabled:opacity-40 cursor-pointer"
            aria-label="关闭"
          >
            <Icon name="x" className="w-4 h-4" />
          </button>
        </div>

        <div className="px-5 py-4 space-y-3 max-h-[70vh] overflow-y-auto">
          <p className="text-xs text-slate-600 leading-relaxed">
            把本机现有数据（含章节目录附件、错题图片）传到服务器，之后多台设备打开都看到同一份。
            本机数据不会被删除，迁移可重复执行，已传过的附件不会重传。
          </p>

          <div className="rounded-lg border border-slate-200 divide-y divide-slate-100 text-xs">
            <Row label="文档体积" value={fmtSize(stat.payloadBytes)} />
            <Row label="章节节点" value={`${stat.nodeCount} 个`} />
            <Row
              label="章节附件"
              value={`${stat.attachCount} 个${stat.missingKey ? `（${stat.missingKey} 个未上云）` : ''}`}
              warn={stat.missingKey > 0}
            />
            <Row label="错题" value={`${stat.wrongTotal} 题，其中 ${stat.wrongImg} 张有图`} />
            <Row label="日志 / 月考" value={`${stat.dailyDays} 天 / ${stat.exams} 场`} />
            {serverStats && (
              <Row
                label="服务器附件"
                value={`${serverStats.files} 个，共 ${fmtSize(serverStats.bytes)}`}
              />
            )}
          </div>

          {log.length > 0 && (
            <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2 space-y-1">
              {log.map((line, i) => (
                <p key={i} className="text-[11px] text-slate-600 leading-4">
                  <span className="text-slate-400 mr-1.5">·</span>
                  {line}
                </p>
              ))}
            </div>
          )}

          {phase === 'done' && result && (
            <div className="px-3 py-2 rounded-lg bg-emerald-50 border border-emerald-200 text-xs text-emerald-700 leading-relaxed">
              ✓ 迁移完成（版本 v{result.version}）。现在换任何设备打开都会看到这份数据。
              {result.failed > 0 && (
                <span className="block mt-1 text-amber-700">
                  还有 {result.failed} 个附件没传成功，下次打开应用会自动重试。
                </span>
              )}
            </div>
          )}

          {phase === 'confirm' && (
            <div className="px-3 py-2 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-800 leading-relaxed space-y-2">
              <p className="font-medium">云端已有数据，是否用本机这份覆盖？</p>
              <p>
                覆盖后云端原内容不可恢复。如果那台设备上的数据更新，应该直接关掉这个窗口，
                正常使用即可 —— 应用打开时会自动载入云端版本。
              </p>
              <div className="flex gap-2 pt-1">
                <button
                  onClick={() => run(true)}
                  className="flex-1 px-2.5 py-1.5 rounded-md bg-amber-600 text-white font-medium hover:bg-amber-700 cursor-pointer"
                >
                  确认覆盖云端
                </button>
                <button
                  onClick={() => setPhase('idle')}
                  className="flex-1 px-2.5 py-1.5 rounded-md bg-white border border-amber-300 text-amber-800 font-medium hover:bg-amber-100 cursor-pointer"
                >
                  取消
                </button>
              </div>
            </div>
          )}

          {phase === 'error' && (
            <div className="px-3 py-2 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700 leading-relaxed">
              迁移未完成。本机数据没有受影响，修好网络后再点一次即可。
            </div>
          )}

          <div className="pt-1 space-y-2">
            <button
              onClick={() => run(false)}
              disabled={busy || phase === 'confirm'}
              className={`${btn} w-full justify-center bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50`}
            >
              <Icon name="check" className="w-4 h-4" />
              {phase === 'checking'
                ? '正在连接服务器…'
                : phase === 'uploading'
                  ? '正在上传附件…'
                  : phase === 'pushing'
                    ? '正在上传文档…'
                    : phase === 'done'
                      ? '再执行一次（校验）'
                      : '开始迁移'}
            </button>
            <button
              onClick={onClose}
              disabled={busy}
              className={`${btn} w-full justify-center border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40`}
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

function Row({ label, value, warn }) {
  return (
    <div className="px-3 py-2 flex items-center gap-2">
      <span className="w-20 shrink-0 text-slate-400">{label}</span>
      <span className={`flex-1 ${warn ? 'text-amber-700' : 'text-slate-700'}`}>{value}</span>
    </div>
  )
}