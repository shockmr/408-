// @vitest-environment jsdom
// 同步客户端回归测试。
//
// 重点不是"能不能上传"，而是几个容易静默出错的语义：
//   1. 第二台设备首次打开时，不能用本地种子把云端真数据盖掉
//   2. 冲突必须停在原地等人工裁决，不能自动覆盖
//   3. 应用远端数据不能触发再次上传（否则回环）
//   4. 附件 storage_key 必须能回填进文档，否则换设备就找不到文件
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest'

let cloud
let store

// 每个用例都从干净的存储 + 全新模块开始，避免状态串味
async function fresh() {
  vi.resetModules()
  store = await import('../src/store.js')
  cloud = await import('../src/utils/cloudSync.js')
  return { cloud, store }
}

// 记录所有 fetch 调用，便于断言"有没有多推一次"
let calls = []

function mockFetch(handler) {
  calls = []
  globalThis.fetch = vi.fn(async (url, options = {}) => {
    const method = options.method || 'GET'
    // 一并记下 credentials：会话全在 HttpOnly Cookie 里，漏了它请求照样 200 但取不到数据。
    calls.push({ url: String(url), method, body: options.body, credentials: options.credentials })
    const r = handler(String(url), method, options)
    return {
      ok: r.status ? r.status >= 200 && r.status < 300 : true,
      status: r.status ?? 200,
      text: async () => (r.body === undefined ? '' : JSON.stringify(r.body)),
    }
  })
}

const okJson = (body) => ({ status: 200, body })

beforeEach(async () => {
  localStorage.clear()
  sessionStorage.clear()
  await fresh()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('API 基址', () => {
  it('默认拼成 /kaoyan-api/api/v1，与反代和后端前缀同时对上', () => {
    expect(cloud.getApiBase()).toBe('/kaoyan-api/api/v1')
  })

  it('附件 URL 走同一基址', () => {
    expect(cloud.fileUrl('a'.repeat(64))).toBe(`/kaoyan-api/api/v1/files/${'a'.repeat(64)}`)
  })
})

describe('首次对齐（pullInitial）', () => {
  it('本地无基线、云端有数据 → 用云端覆盖本地，不用种子盖掉真数据', async () => {
    // 本地是全新设备，只有种子数据
    const localSeed = store.getState()
    const seedDates = Object.keys(localSeed.dailyLogs)
    expect(seedDates.length).toBeGreaterThan(0)
    const seedDate = seedDates[0]
    const seedReflection = localSeed.dailyLogs[seedDate].reflection

    // 云端这份用另一份内容，且刻意保留同一个日期键，
    // 这样断言的是"内容被云端替换"，而不是"多了一个本来没有的键"
    const remote = {
      version: 7,
      payload: {
        timeline: [],
        keyDates: [{ label: '初试', date: '2026-12-19' }],
        dailyLogs: { [seedDate]: { day: 1, tasks: [], durations: [], reflection: '云端的复盘' } },
        wrongQuestions: {},
        exams: [],
        syllabus: { 数二: [], 英二: [], 408: [], 政治: [] },
      },
    }

    mockFetch((url) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 7 })
      if (url.endsWith('/sync')) return okJson(remote)
      return okJson({ status: 'ok' })
    })

    const r = await cloud.pullInitial()
    expect(r.action).toBe('pull')
    expect(store.getState().dailyLogs[seedDate].reflection).toBe('云端的复盘')
    expect(store.getState().dailyLogs[seedDate].reflection).not.toBe(seedReflection)
    // 全程不应该发生任何 PUT
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)
  })

  it('云端空、本地有数据 → 推上去作为初始版本', async () => {
    mockFetch((url, method) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 0 })
      if (method === 'PUT') return okJson({ version: 1, payload: {} })
      return okJson({ version: 0, payload: null })
    })

    const r = await cloud.pullInitial()
    expect(r.action).toBe('push-init')
    const puts = calls.filter((c) => c.method === 'PUT')
    expect(puts).toHaveLength(1)
    const body = JSON.parse(puts[0].body)
    expect(body.base_version).toBe(0)
    // 推上去的必须是完整文档，不是空壳
    expect(body.payload.syllabus).toBeDefined()
    expect(body.payload.dailyLogs).toBeDefined()
  })

  it('本地有未推送改动 → 推送而不是拉取覆盖', async () => {
    store.setReflection({ date: '2026-10-01', text: '本地刚写的' })
    cloud.markDirty()

    mockFetch((url, method) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 3 })
      if (method === 'PUT') return okJson({ version: 4, payload: {} })
      return okJson({ version: 3, payload: { dailyLogs: {} } })
    })

    const r = await cloud.pullInitial()
    expect(r.action).toBe('push')
    // 关键：没有去拉那份会覆盖本地的 payload
    expect(calls.some((c) => c.url.endsWith('/sync') && c.method === 'GET')).toBe(false)
    expect(store.getState().dailyLogs['2026-10-01'].reflection).toBe('本地刚写的')
  })
})

describe('版本冲突', () => {
  it('409 后进入 conflict 状态，并保留服务器那份供裁决', async () => {
    mockFetch((url, method) => {
      if (method === 'PUT') {
        return {
          status: 409,
          body: {
            error: {
              code: 'conflict',
              message: '文档已被其他设备更新',
              details: {
                server_version: 5,
                base_version: 0,
                server_payload: { dailyLogs: { '2026-09-02': { reflection: '另一台设备的' } } },
                updated_by: 'dev-other',
              },
            },
          },
        }
      }
      return okJson({ version: 5 })
    })

    await expect(cloud.push({ baseVersion: 0 })).rejects.toThrow()
    const st = cloud.getSyncStatus()
    expect(st.state).toBe('conflict')
    expect(st.conflict.server_version).toBe(5)
    expect(st.conflict.server_payload.dailyLogs['2026-09-02'].reflection).toBe('另一台设备的')
  })

  it('选择云端版本 → 本地被替换，且不反向触发上传', async () => {
    mockFetch((url, method) => {
      if (method === 'PUT') {
        return {
          status: 409,
          body: {
            error: {
              code: 'conflict',
              message: '冲突',
              details: {
                server_version: 2,
                base_version: 0,
                server_payload: {
                  dailyLogs: { '2026-09-03': { day: 1, tasks: [], durations: [], reflection: '云端胜出' } },
                },
              },
            },
          },
        }
      }
      return okJson({ version: 2 })
    })

    await cloud.push({ baseVersion: 0 }).catch(() => {})
    calls = []
    await cloud.resolveUseRemote()

    expect(store.getState().dailyLogs['2026-09-03'].reflection).toBe('云端胜出')
    expect(cloud.getSyncStatus().state).toBe('synced')
    // 应用远端数据绝不能产生新的 PUT，否则形成推送回环
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)
  })

  it('选择本机版本 → 带 force 覆盖，绕过版本校验', async () => {
    mockFetch((url, method) => {
      if (method === 'PUT') {
        const body = JSON.parse(calls.at(-1).body)
        if (!body.force) {
          return {
            status: 409,
            body: { error: { code: 'conflict', message: '冲突', details: { server_version: 2, server_payload: {} } } },
          }
        }
        return okJson({ version: 3, payload: body.payload })
      }
      return okJson({ version: 2 })
    })

    await cloud.push({ baseVersion: 0 }).catch(() => {})
    await cloud.resolveUseLocal()

    const lastPut = calls.filter((c) => c.method === 'PUT').at(-1)
    expect(JSON.parse(lastPut.body).force).toBe(true)
    expect(cloud.getSyncStatus().state).toBe('synced')
  })
})

describe('本地变更通道不产生回环', () => {
  it('replaceStateFromRemote 不触发 onLocalChange', async () => {
    let fired = 0
    const off = store.onLocalChange(() => fired++)

    store.replaceStateFromRemote({ dailyLogs: { '2026-09-05': { reflection: '远端' } } })
    expect(fired).toBe(0)

    // 真实本地改动才会通知
    store.setReflection({ date: '2026-09-06', text: '本地' })
    expect(fired).toBe(1)
    off()
  })

  it('被云端覆盖前会先把本机数据存进自动备份', async () => {
    // 本机先有一份独特数据
    store.setReflection({ date: '2026-09-10', text: '本机独有的内容' })
    expect(store.getState().dailyLogs['2026-09-10'].reflection).toBe('本机独有的内容')

    // 云端来了一份完全不同的数据覆盖它
    store.replaceStateFromRemote({
      dailyLogs: { '2026-09-11': { day: 1, tasks: [], durations: [], reflection: '云端的内容' } },
    })
    expect(store.getState().dailyLogs['2026-09-10']).toBeUndefined()

    // 覆盖发生了，但本机那份必须能在自动备份里找回
    const backup = store.readBackupRaw()
    expect(backup).toBeTruthy()
    expect(JSON.parse(backup).dailyLogs['2026-09-10'].reflection).toBe('本机独有的内容')

    // 而且能从备份恢复回来
    const r = store.importJSON(backup)
    expect(r.ok).toBe(true)
    expect(store.getState().dailyLogs['2026-09-10'].reflection).toBe('本机独有的内容')
  })

  it('内容没变的写入不触发推送', async () => {
    let fired = 0
    const off = store.onLocalChange(() => fired++)
    // 写入与当前相同的值
    const current = store.getState().dailyLogs
    const firstDate = Object.keys(current)[0]
    if (firstDate) {
      const text = current[firstDate].reflection || ''
      store.setReflection({ date: firstDate, text })
    }
    expect(fired).toBe(0)
    off()
  })
})

describe('附件 storage_key 回填', () => {
  it('章节目录里的附件能拿到 storage_key', async () => {
    store.setSyllabus('英二', [
      {
        title: '阅读理解',
        children: [
          { title: '细节题', attachments: [{ id: 'att-1', name: 'a.pdf', type: 'pdf', size: 100 }] },
        ],
      },
    ])
    const patched = store.patchAttachmentStorageKeys({ 'att-1': 'f'.repeat(64) })
    expect(patched).toBe(1)

    const node = store.getState().syllabus['英二'][0].children[0]
    expect(node.attachments[0].storage_key).toBe('f'.repeat(64))
  })

  it('错题图片也能回填', async () => {
    store.addWrongQuestion({
      subject: '数二',
      module: '高数',
      topic: '极限',
      reason: '算错',
      img: { id: 'qimg-1', name: 'q.jpg', type: 'jpg', size: 10 },
    })
    const patched = store.patchAttachmentStorageKeys({ 'qimg-1': 'a'.repeat(64) })
    expect(patched).toBe(1)

    const q = store.getState().wrongQuestions['数二']['高数'][0]
    expect(q.img.storage_key).toBe('a'.repeat(64))
  })

  it('storage_key 能扛过一次文档读写周期，不会被 normalizeTree 丢掉', async () => {
    store.setSyllabus('政治', [
      { title: '马原', attachments: [{ id: 'att-2', name: 'b.png', type: 'png', size: 5, storage_key: 'b'.repeat(64) }] },
    ])
    // 重新写入同一棵树（模拟编辑后保存），key 必须还在
    const tree = store.getState().syllabus['政治']
    store.setSyllabus('政治', tree)
    expect(store.getState().syllabus['政治'][0].attachments[0].storage_key).toBe('b'.repeat(64))
  })

  it('没有匹配的 id 时不做改动', async () => {
    const patched = store.patchAttachmentStorageKeys({ 'no-such-id': 'c'.repeat(64) })
    expect(patched).toBe(0)
  })
})

describe('迁移方向', () => {
  it('云端有数据时不直接覆盖，先要求确认', async () => {
    mockFetch((url) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 9 })
      return okJson({ version: 9 })
    })

    const r = await cloud.migrateLocalToServer()
    expect(r.needsConfirm).toBe(true)
    expect(r.serverVersion).toBe(9)
    // 未确认时不许写
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(0)
  })

  it('确认后用 force 覆盖，base_version 不应拦住写入', async () => {
    mockFetch((url, method) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 9 })
      if (method === 'PUT') {
        const body = JSON.parse(calls.at(-1).body)
        expect(body.force).toBe(true)
        return okJson({ version: 10, payload: body.payload })
      }
      return okJson({ version: 9 })
    })

    const r = await cloud.migrateLocalToServer({ overwrite: true })
    expect(r.needsConfirm).toBe(false)
    expect(r.version).toBe(10)
  })
})

// 会话是 HttpOnly Cookie，前端拿不到也不该拿。这里守的是两个"静默失效"：
//   1. 请求忘带 credentials → 同源能过、换子域就掉登录，且不报错
//   2. 401 被当成普通同步失败 → 状态条显示"同步异常"并无限重试，而正确反应是弹登录
describe('会话鉴权', () => {
  it('所有同步请求都带 credentials: include', async () => {
    mockFetch((url, method) => {
      if (url.endsWith('/sync/version')) return okJson({ version: 3 })
      if (method === 'PUT') return okJson({ version: 4, payload: {} })
      return okJson({ version: 3, payload: store.getState() })
    })

    await cloud.pull()
    cloud.markDirty()
    await cloud.push({ baseVersion: 3 })

    expect(calls.length).toBeGreaterThan(0)
    for (const c of calls) {
      expect(c.credentials, `${c.method} ${c.url} 少了 credentials`).toBe('include')
    }
  })

  it('401 单独归成 unauthorized，不混进普通 http 错误', async () => {
    mockFetch(() => ({ status: 401, body: { error: { code: 'unauthorized', message: '请先登录' } } }))

    const err = await cloud.pull().catch((e) => e)
    expect(err.kind).toBe('unauthorized')
  })

  it('401 时状态条显示登录失效，而不是"同步异常"', async () => {
    mockFetch(() => ({ status: 401, body: { error: { code: 'unauthorized', message: '请先登录' } } }))

    await cloud.push().catch(() => {})
    const st = cloud.getSyncStatus()
    expect(st.state).toBe('unauthorized')
    expect(st.message).toContain('登录')
  })

  it('上传附件也带 credentials', async () => {
    mockFetch(() => okJson({ storage_key: 'd'.repeat(64), size: 3, name: 'x.txt' }))

    const file = new File(['abc'], 'x.txt', { type: 'text/plain' })
    await cloud.uploadFile(file)
    expect(calls).toHaveLength(1)
    expect(calls[0].credentials).toBe('include')
  })
})