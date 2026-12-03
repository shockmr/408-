import { useState, useRef, useEffect, useCallback } from 'react'
import NavPanel, { ChatPanel } from './components/ChatPanel'
import { loadChat, saveChat, clearChatStorage, hydrateChat } from './utils/chatStore'
import BackupPanel from './components/BackupPanel'
import DifyPanel from './components/DifyPanel'
import MigratePanel from './components/MigratePanel'
import ProfilePanel from './components/ProfilePanel'
import Timeline from './pages/Timeline'
import Daily from './pages/Daily'
import Syllabus from './pages/Syllabus'
import Wrong from './pages/Wrong'
import Exam from './pages/Exam'
import Icon from './components/Icon'
import { chatCompletion, getApiKey, MissingKeyError } from './agent/client'
import { buildSystemPrompt } from './agent/systemPrompt'
import { toolSchemas, getTool, describeToolUse } from './agent/tools'
import { filesToParts } from './agent/files'
import { usePersistError, clearPersistError, migrateInlineAttachments } from './store'
import { startAutoSync, pullInitial, ping, useSyncStatus } from './utils/cloudSync'
import { SyncIndicator, SyncAlert, ConflictDialog, MobileSyncDot } from './components/SyncBar'
import LoginPanel from './components/LoginPanel'
import { refreshAuth, getAuthState, subscribeAuth, logout, getUser } from './utils/auth'

// 构建时由 vite.config.js 从 package.json 注入
const APP_VERSION = typeof __APP_VERSION__ === 'undefined' ? 'dev' : __APP_VERSION__

const PAGES = {
  timeline: Timeline,
  daily: Daily,
  syllabus: Syllabus,
  wrong: Wrong,
  exam: Exam,
  chat: ChatPanel,
}

let msgId = 0
const nextId = () => ++msgId

export default function App() {
  const [page, setPage] = useState('timeline')
  const [messages, setMessages] = useState(() => hydrateChat(loadChat()))
  const [pendingFiles, setPendingFiles] = useState([])
  const [thinking, setThinking] = useState(false)
  const [needsKey, setNeedsKey] = useState(!getApiKey())
  const [showBackup, setShowBackup] = useState(false)
  // 冲突弹窗不需要独立的开关状态：它是否显示完全由同步状态决定。
  // 存成 state 再拿 effect 同步，会多一次渲染，且状态可能与真实情况不一致。
  const [conflictDismissed, setConflictDismissed] = useState(false)
  const [showMigrate, setShowMigrate] = useState(false)
  const [showProfile, setShowProfile] = useState(false)
  const [showDify, setShowDify] = useState(false)
  const persistError = usePersistError()

  // 登录态。'unknown' 表示还没问过服务器（或断网问不到）——
  // 这时不要抢先渲染登录页，否则每次刷新都会闪一下登录框。
  const [authState, setAuthState] = useState(getAuthState)
  const [user, setUser] = useState(getUser)

  useEffect(() => subscribeAuth(() => {
    setAuthState(getAuthState())
    setUser(getUser())
  }), [])
  // 用 ref 保存最新的 messages，供异步循环里读取（避免闭包拿到旧值）
  const messagesRef = useRef(messages)
  messagesRef.current = messages
  const Page = PAGES[page] ?? Timeline

  // 对话落 sessionStorage：刷新页面后助手还记得刚才聊到哪儿
  useEffect(() => {
    saveChat(messages)
  }, [messages])

  // 启动流程：先确认登录态，再搬旧附件，最后连云端。
  //
  // 登录必须在同步之前：未登录时打 /sync 只会拿到 401，
  // 而且会让状态条显示"同步异常"，看起来像坏了。
  //
  // 附件迁移放到登录之后：它只动本地 IndexedDB，不依赖网络，
  // 但没必要在读屏时白跑 —— 用户看不到登录页之前，
  // 搬几千个 base64 只会拖慢首屏。
  //
  // 同步完全失败也不影响使用 —— 仍然是离线优先，本地数据才是读取源，
  // 失败只体现在状态条上（离线）。后端没起时不弹错、不阻塞。
  useEffect(() => {
    let cancelled = false
    const boot = async () => {
      try {
        await refreshAuth()
      } catch {
        // 断网：保持 'unknown'，仍然允许进入（离线可用），
        // 由同步状态条告诉用户"现在连不上服务器"。
      }
      if (cancelled) return

      const authed = getAuthState() === 'authed'
      if (!authed) return

      const moved = await migrateInlineAttachments().catch(() => 0)
      if (moved > 0) console.info(`[附件迁移] 已把 ${moved} 个旧附件转入 IndexedDB`)
      if (cancelled) return
      await startAutoSync().catch(() => {})
    }
    boot()
    return () => {
      cancelled = true
    }
  }, [])

  // 进入冲突状态就弹窗。用订阅而不是轮询：冲突一旦出现必须立刻让用户看到，
  // 否则后续改动都在"推不上去"的状态下静默累积。
  //
  // 冲突状态本身是真实来源，弹窗只是它的投影 —— 用户手动关掉时记一个
  // dismissed 标记，一旦离开冲突状态就清零，下次再冲突还能弹出来。
  const syncStatus = useSyncStatus()
  const showConflict = syncStatus.state === 'conflict' && !conflictDismissed

  const retrySync = useCallback(async () => {
    // 先探活：后端没起时反复重试没有意义，直接如实报离线
    const alive = await ping()
    if (alive) await pullInitial().catch(() => {})
  }, [])

  // 把 React 的 message 列表转成 OpenAI messages（含历史 tool_calls / tool 结果）
  const toApiMessages = () =>
    messagesRef.current.flatMap((m) => {
      if (m.role === 'user') {
        // 如果有存储的 API content parts（含图片/文本内容），重放它们；否则只发文本
        if (m._apiContent) {
          return [{ role: 'user', content: m._apiContent }]
        }
        const names = m.files?.length ? `\n（附件：${m.files.map((f) => f.name).join('、')}）` : ''
        return [{ role: 'user', content: (m.text || '（上传了文件）') + names }]
      }
      // 确认卡：折成一条 assistant 文本摘要。带上 tool_calls 会要求紧跟配对的
      // tool 结果，跨轮重建时很容易失配，摘要足够让模型知道上一轮做了什么。
      if (m.role === 'tool-pending') {
        const done = m.calls
          .filter((c) => c.state !== 'pending')
          .map((c) => `${c.summary}：${c.state === 'confirmed' ? c.result || '已执行' : '用户已拒绝'}`)
        const parts = [m.text, ...done].filter(Boolean)
        return parts.length ? [{ role: 'assistant', content: parts.join('\n') }] : []
      }
      if (!m.text) return []
      return [{ role: 'assistant', content: m.text }]
    })

  // 执行一条 tool_call。write 类需要确认，read 类直接跑。
  // 返回 { ok, text }，或抛错。
  function runToolCall(call) {
    const tool = getTool(call.function.name)
    if (!tool) return { ok: false, text: `未知工具 ${call.function.name}` }
    const input = safeParse(call.function.arguments)
    const result = tool.run(input, { navigate: setPage })
    return { ok: true, text: typeof result === 'string' ? result : String(result) }
  }

  // 主循环：调 API，处理 tool_calls。返回给 UI 的最终文本。
  // 必须设轮次上限：只有 read 工具时会 continue 再问一次，模型若一直只调工具不给文本，
  // 原来这种 for(;;) 会无限循环，界面就永久停在「…」。
  const MAX_TOOL_ROUNDS = 6

  async function runLoop(initialApiMessages) {
    let apiMessages = initialApiMessages
    for (let round = 1; ; round += 1) {
      if (round > MAX_TOOL_ROUNDS) {
        throw new Error(
          `助手连续 ${MAX_TOOL_ROUNDS} 轮都在调用工具、始终没给出回答，已中止以免无限循环。把问题说得更具体一点再试一次。`
        )
      }
      console.debug(`[agent] 第 ${round} 轮请求，消息数 ${apiMessages.length}`)
      const resp = await chatCompletion({
        messages: [{ role: 'system', content: buildSystemPrompt() }, ...apiMessages],
        tools: toolSchemas,
        tool_choice: 'auto',
        temperature: 0.2,
      })

      const choice = resp.choices?.[0]
      if (!choice) throw new Error('中转站返回为空')

      const msg = choice.message
      const text = msg.content || ''
      const calls = msg.tool_calls || []

      // 无工具调用：正常文本回复，结束
      if (calls.length === 0) {
        return { text }
      }

      // 拆 read / write
      const reads = []
      const writes = []
      calls.forEach((c) => {
        const tool = getTool(c.function.name)
        if (tool?.kind === 'write') writes.push(c)
        else reads.push(c)
      })

      // 先执行 read
      const readResults = []
      reads.forEach((c) => {
        const r = runToolCall(c)
        readResults.push({ call: c, ...r })
      })

      // 若本轮已有文本（模型可能边解释边调用），先落地一条助手文本消息
      if (text) {
        const assistantMsg = { id: nextId(), role: 'assistant', text, pending: true }
        setMessages((prev) => [...prev, assistantMsg])
        apiMessages.push({ role: 'assistant', content: text })
      }

      // 有写操作 → 暂停，弹确认。把已执行的 read 结果和待确认的 write 存进一条消息
      if (writes.length > 0) {
        // 已执行的 read 结果和待确认的 write 属于同一轮 tool_calls，
        // 恢复时会在 handleConfirm 里一起补回消息栈
        const pendingMsg = {
          id: nextId(),
          role: 'tool-pending',
          text,
          calls: writes.map((c) => ({
            call: c,
            summary: describeToolUse(c.function.name, safeParse(c.function.arguments)),
            state: 'pending', // pending | confirmed | rejected
            result: '',
          })),
          readResults,
          // 保存暂停时的 API 消息栈，恢复时从这里继续
          _apiMessages: apiMessages,
        }
        setMessages((prev) => [...prev, pendingMsg])
        setThinking(false)
        return { pending: true }
      }

      // 只有 read（或无工具但有文本）→ 把 read 结果回给模型，继续循环
      // 注意：OpenAI 要求 tool 调用必须紧跟 assistant(tool_calls) → tool 结果
      const assistantCallMsg = { role: 'assistant', content: null, tool_calls: reads.map((r) => r.call) }
      const toolResults = reads.map((r) => ({
        role: 'tool',
        tool_call_id: r.call?.id || `fallback-${Math.random().toString(36).slice(2)}`,
        content: r.text,
      }))
      apiMessages.push(assistantCallMsg, ...toolResults)
      // 无写操作、无文本时，不产生可见消息，直接续跑
      if (!text) {
        continue
      }
      // 有文本但无写操作：文本已落，继续
      continue
    }
  }

  // 用户发送消息
  async function handleSend(text) {
    const files = [...pendingFiles]
    setPendingFiles([])

    const userText = text || '（上传了文件）'
    // 先取历史快照再入队：下面有 await，ref 可能已经被重渲染更新，
    // 那样这条用户消息会被算进历史又追加一次。
    const history = toApiMessages()
    setThinking(true)

    try {
      // 有附件时用 content parts 数组，否则保持纯字符串（中转站兼容性更好）
      let content = userText
      if (files.length > 0) {
        const parts = await filesToParts(files)
        content = [{ type: 'text', text: userText }, ...parts]
      }
      // 把 content 存到消息上，后续轮次 toApiMessages 会原样重放（含图片 base64）
      const userMsg = { id: nextId(), role: 'user', text: userText, files, _apiContent: content }
      setMessages((prev) => [...prev, userMsg])
      const apiMessages = [...history, { role: 'user', content }]
      const result = await runLoop(apiMessages)

      if (result.pending) return // 已弹确认卡，等用户处理

      if (result.text) {
        setMessages((prev) => [...prev, { id: nextId(), role: 'assistant', text: result.text }])
      }
    } catch (err) {
      if (err instanceof MissingKeyError) {
        setNeedsKey(true)
        setMessages((prev) => [
          ...prev,
          { id: nextId(), role: 'assistant', text: '请先配置中转站密钥（见输入框上方的设置）。' },
        ])
      } else {
        setMessages((prev) => [
          ...prev,
          { id: nextId(), role: 'assistant', text: `出错：${err.message}` },
        ])
      }
    } finally {
      setThinking(false)
    }
  }

  // 处理用户对写操作的确认/拒绝
  async function handleConfirm(pendingMsgId, choice) {
    // choice: { index, approved }
    const target = messagesRef.current.find((m) => m.id === pendingMsgId)
    if (!target) return

    const call = target.calls[choice.index]
    if (call.state !== 'pending') return

    // 先在 setState 之外执行工具（保持 updater 纯净），再把结果写进消息
    let decided
    if (choice.approved) {
      const r = runToolCall(call.call)
      decided = { ...call, state: r.ok ? 'confirmed' : 'rejected', result: r.text }
    } else {
      decided = { ...call, state: 'rejected', result: '用户已拒绝' }
    }

    const after = {
      ...target,
      calls: target.calls.map((c, i) => (i === choice.index ? decided : c)),
    }
    setMessages((prev) => prev.map((m) => (m.id === pendingMsgId ? after : m)))

    // 还有未处理的写操作 → 等用户全部处理完再继续循环
    if (after.calls.some((c) => c.state === 'pending')) return

    // 组装 tool 结果（拒绝的记为 is_error）
    const toolResults = after.calls.map((c) => ({
      role: 'tool',
      tool_call_id: c.call.id,
      content: c.state === 'confirmed' ? c.result : '用户拒绝了此操作',
    }))
    // 也补上暂停前已执行的 read 结果
    const readResults = (after.readResults || []).map((r) => ({
      role: 'tool',
      tool_call_id: r.call.id,
      content: r.text,
    }))

    const apiMessages = [...(after._apiMessages || [])]
    // tool 结果必须与紧邻的 assistant.tool_calls 一一对应，read / write 都要列进去
    apiMessages.push(
      {
        role: 'assistant',
        content: null,
        tool_calls: [
          ...(after.readResults || []).map((r) => r.call),
          ...after.calls.map((c) => c.call),
        ],
      },
      ...readResults,
      ...toolResults,
    )

    setThinking(true)
    try {
      const result = await runLoop(apiMessages)
      if (result.pending) return
      if (result.text) {
        setMessages((prev) => [...prev, { id: nextId(), role: 'assistant', text: result.text }])
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { id: nextId(), role: 'assistant', text: `出错：${err.message}` },
      ])
    } finally {
      setThinking(false)
    }
  }

  const handleUpload = (fileList) => {
    setPendingFiles((prev) => [...prev, ...fileList])
  }

  const handleRemoveFile = (index) => {
    setPendingFiles((prev) => prev.filter((_, i) => i !== index))
  }

  const handleClearChat = () => {
    if (!confirm('确定清空所有对话记录？')) return
    setMessages([])
    clearChatStorage()
  }

  // ---- 登录守卫 ----
  // 三种情况：
  //   anon    → 画登录面板
  //   unknown → 还没问到（首次加载 / 断网）。给一个中性的等待态，
  //             不直接画登录页，否则已登录用户每次刷新都会闪一下登录框。
  //   authed  → 正常应用
  if (authState === 'anon') {
    return (
      <LoginPanel
        onDone={() => {
          // 登录成功后把同步补上：boot 里因为未登录而提前退出了
          migrateInlineAttachments()
            .then(() => startAutoSync())
            .catch(() => {})
        }}
      />
    )
  }

  if (authState === 'unknown' || authState === 'checking') {
    return (
      <div className="login-desk grid min-h-screen place-items-center px-5">
        <div className="flex flex-col items-center gap-3">
          <span
            aria-hidden="true"
            className="h-5 w-5 animate-spin rounded-full border-2 border-ink-3/25 border-t-ink motion-reduce:animate-none"
          />
          <p className="text-[13px] text-ink-2">正在连接服务器…</p>
          <button
            type="button"
            onClick={() => refreshAuth().catch(() => {})}
            className="text-[12px] text-ink-3 underline decoration-rule underline-offset-[3px] hover:text-ink"
          >
            连不上？重试
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-screen overflow-hidden">
      {/* 左侧栏：导航 + 备份入口 */}
      <aside className="hidden md:flex flex-col w-64 shrink-0 bg-white border-r border-slate-200 h-screen">
        <NavPanel active={page} onChange={setPage} />
        <div className="mt-auto px-3 py-3 border-t border-slate-200">
          <button
            onClick={() => setShowProfile(true)}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors duration-200 cursor-pointer"
          >
            <Icon name="user" className="w-4 h-4" />
            个人信息
          </button>
          <button
            onClick={() => setShowBackup(true)}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors duration-200 cursor-pointer"
          >
            <Icon name="download" className="w-4 h-4" />
            数据备份
          </button>
          <button
            onClick={() => setShowMigrate(true)}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors duration-200 cursor-pointer"
          >
            <Icon name="timeline" className="w-4 h-4" />
            迁移到服务器
          </button>
          {/* 后台管理器：考研账号 ↔ Dify 账号的打通入口。
              放在"服务器相关"这一组的最后，因为它同样属于"平台级"操作，
              而不是日常记账，混进上面的功能导航会干扰使用节奏。 */}
          <button
            onClick={() => setShowDify(true)}
            className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900 transition-colors duration-200 cursor-pointer"
          >
            <Icon name="settings" className="w-4 h-4" />
            后台管理器
          </button>
          <SyncIndicator onOpenConflict={() => setConflictDismissed(false)} />
          <p className="px-3 pt-1 text-[11px] text-slate-400 leading-relaxed">
            数据自动同步到服务器，多设备共享；仍建议定期导出备份。
          </p>

          {/* 账号：让用户随时知道"现在是哪个账号"，并能主动退出。
              没有这块的话，换账号只能靠清 Cookie，用户根本做不到。 */}
          {user && (
            <div className="mt-2 flex items-center gap-2 rounded-lg border border-slate-200 px-2.5 py-2">
              <div
                className="flex h-6 w-6 flex-none items-center justify-center rounded-full bg-slate-100 text-[11px] font-medium text-slate-600"
                aria-hidden="true"
              >
                {(user.display_name || user.username || '?').slice(0, 1).toUpperCase()}
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[12px] font-medium text-slate-700" title={user.username}>
                  {user.display_name || user.username}
                </p>
                <p className="truncate text-[10.5px] text-slate-400" title={`ID ${user.id}`}>
                  @{user.username} · ID {user.id}
                </p>
              </div>
              <button
                onClick={async () => {
                  if (!confirm('退出登录？本机数据会保留，下次登录自动同步。')) return
                  await logout().catch(() => {})
                }}
                className="flex-none cursor-pointer rounded px-1.5 py-1 text-[11px] text-slate-500 hover:bg-slate-50 hover:text-slate-700 focus-visible:outline-2 focus-visible:outline-blue-500"
              >
                退出
              </button>
            </div>
          )}

          <p className="px-3 pt-2 text-[11px] text-slate-400">v{APP_VERSION}</p>
        </div>
      </aside>

      {/* 移动端：顶部 tab 切换 */}
      <div className="md:hidden fixed top-0 inset-x-0 z-10 bg-white border-b border-slate-200 px-3 py-2 flex gap-2 overflow-x-auto">
        {Object.keys(PAGES).map((key) => (
          <button
            key={key}
            onClick={() => setPage(key)}
            className={`px-3 py-1.5 rounded-lg text-sm whitespace-nowrap transition-colors duration-200 cursor-pointer ${
              page === key ? 'bg-blue-600 text-white' : 'text-slate-600 bg-slate-50'
            }`}
          >
            {{ timeline: '总时间轴', daily: '每日日志', syllabus: '章节目录', wrong: '错题档案', exam: '月考分析', chat: '对话' }[key]}
          </button>
        ))}
        <button
          onClick={() => setShowBackup(true)}
          className="px-3 py-1.5 rounded-lg text-sm whitespace-nowrap text-slate-600 bg-slate-50 shrink-0 cursor-pointer"
        >
          备份
        </button>
        {/* 移动端没有侧栏，同步状态只能挤在这一行里；冲突时变成可点的红按钮 */}
        <div className="shrink-0 flex items-center pl-1 border-l border-slate-200">
          <MobileSyncDot onOpenConflict={() => setConflictDismissed(false)} />
        </div>
      </div>

      {/* 右侧：内容展示区 */}
      <main className="flex-1 min-w-0 overflow-hidden bg-slate-50 flex flex-col">
        {/* 离线/同步异常提示：改动不会丢，但要让人知道没上云 */}
        <SyncAlert onRetry={retrySync} />
        {/* 存储写入失败提示：配额满 / 隐私模式下必须让用户知道改动没落盘 */}
        {persistError && (
          <div className="shrink-0 px-4 py-2 bg-amber-50 border-b border-amber-200 flex items-start gap-2">
            <span className="text-amber-600 text-sm leading-5">⚠</span>
            <p className="flex-1 text-xs text-amber-800 leading-5">{persistError.message}</p>
            <button
              onClick={() => setShowBackup(true)}
              className="shrink-0 text-xs font-medium text-amber-800 underline hover:text-amber-900 cursor-pointer"
            >
              去备份
            </button>
            <button
              onClick={clearPersistError}
              className="shrink-0 w-5 h-5 flex items-center justify-center rounded text-amber-600 hover:bg-amber-100 cursor-pointer"
              aria-label="关闭提示"
            >
              <Icon name="x" className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
        {page === 'chat' ? (
          <ChatPanel
            messages={messages}
            thinking={thinking}
            needsKey={needsKey}
            onKeySaved={() => setNeedsKey(false)}
            onSend={handleSend}
            onUpload={handleUpload}
            pendingFiles={pendingFiles}
            onRemoveFile={handleRemoveFile}
            onConfirm={handleConfirm}
            onClearChat={handleClearChat}
          />
        ) : (
          <div className="flex-1 overflow-y-auto">
            <div className="max-w-5xl mx-auto px-4 md:px-8 py-6 md:py-8 pt-16 md:pt-8">
              <Page />
            </div>
          </div>
        )}
      </main>

      {showBackup && <BackupPanel onClose={() => setShowBackup(false)} />}
      {showMigrate && <MigratePanel onClose={() => setShowMigrate(false)} />}
      {showProfile && <ProfilePanel user={user} onClose={() => setShowProfile(false)} />}
      {showDify && <DifyPanel onClose={() => setShowDify(false)} />}
      <ConflictDialog open={showConflict} onClose={() => setConflictDismissed(true)} />
    </div>
  )
}

function safeParse(s) {
  if (s == null) return {}
  try {
    return typeof s === 'string' ? JSON.parse(s) : s
  } catch {
    return {}
  }
}
