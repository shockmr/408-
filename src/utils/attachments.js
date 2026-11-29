// 附件存储层。
//
// 三级读取，二级写入：
//   写入：先传服务器（storage_key），失败则降级存 IndexedDB（本地暂存，联网后补传）
//   读取：元数据里的 dataURL（最老的内联格式）→ IndexedDB 本地 → 服务器回源
//
// 为什么保留 IndexedDB：断网时仍要能上传和查看。
// 上传失败的文件先落本地，附件的元数据带 `pendingUpload` 标记，
// 联网后由 flushPendingAttachments() 补传并回填 storage_key。
import { fileUrl, uploadFile as uploadToServer, deleteRemoteFile } from './cloudSync'

const DB_NAME = 'study-progress-attachments'
const DB_VERSION = 1
const STORE_NAME = 'files'

let dbPromise = null

// 缺 store 的库（上次升级中断、或别的脚本建了个空库）会让应用永远拿不到表：
// open() 的版本号相同就不触发 upgradeneeded，之后所有事务都报 Object store not found。
// 这里打开后自检一次，缺表就关掉、抬版本号重开，靠 onupgradeneeded 补建。
function openDB(version = DB_VERSION) {
  if (dbPromise) return dbPromise
  dbPromise = new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('当前浏览器不支持 IndexedDB'))
      return
    }
    const req = indexedDB.open(DB_NAME, version)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'id' })
      }
    }
    req.onsuccess = () => {
      const db = req.result
      if (db.objectStoreNames.contains(STORE_NAME)) {
        resolve(db)
        return
      }
      // 自愈：关掉当前连接，用更高版本重开以触发建表
      const next = db.version + 1
      db.close()
      dbPromise = null
      openDB(next).then(resolve, reject)
    }
    req.onerror = () => reject(req.error || new Error('打开附件库失败'))
  })
  return dbPromise
}

// data:image/png;base64,xxx → Blob（迁移旧数据用）
export function dataUrlToBlob(dataUrl) {
  const str = String(dataUrl || '')
  const comma = str.indexOf(',')
  if (comma < 0) throw new Error('不是合法的 dataURL')
  const head = str.slice(0, comma)
  const body = str.slice(comma + 1)
  const mime = /:(.*?);/.exec(head)?.[1] || 'application/octet-stream'
  const binary = atob(body)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return new Blob([bytes], { type: mime })
}

export function blobToDataUrl(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result)
    reader.onerror = () => reject(new Error('读取附件失败'))
    reader.readAsDataURL(blob)
  })
}

// 写入一条附件。blob 可以是 File（浏览器里 File 继承 Blob，IDB 可直接存）。
//
// 优先上传到服务器，拿回 storage_key 作为权威标识；
// 服务器不可用时退回 IndexedDB，并把 blob 留在本地等联网补传。
// 返回的元数据里 storage_key 存在即代表已在云端。
export async function putAttachment({ id, name, type, size, blob, dataUrl }) {
  let body = blob || null
  if (!body && dataUrl) body = dataUrlToBlob(dataUrl)
  if (!body) throw new Error('附件内容为空')

  const meta = {
    id,
    name: name || '',
    type: type || '',
    size: typeof size === 'number' && size > 0 ? size : body.size || 0,
  }

  // 先本地留一份：即便上传成功也存，离线打开时不用回源，体验更好
  const localRecord = { ...meta, blob: body, savedAt: Date.now(), uploaded: false }
  await writeLocal(localRecord)

  try {
    const asFile = body instanceof File ? body : new File([body], meta.name || 'attachment', { type: meta.type })
    const uploaded = await uploadToServer(asFile)
    localRecord.uploaded = true
    localRecord.storage_key = uploaded.storage_key
    await writeLocal(localRecord)
    return { ...meta, storage_key: uploaded.storage_key, ext: uploaded.ext }
  } catch (err) {
    // 服务器不可用不是失败：文件已在本地，标记待补传
    return { ...meta, pendingUpload: true, uploadError: err?.message || '上传失败' }
  }
}

function writeLocal(record) {
  return openDB().then(
    (db) =>
      new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, 'readwrite')
        tx.objectStore(STORE_NAME).put(record)
        tx.oncomplete = () => resolve(record)
        tx.onerror = () => reject(tx.error || new Error('附件写入失败'))
        tx.onabort = () => reject(tx.error || new Error('附件写入被中断'))
      }),
  )
}

// 把离线期间暂存的附件补传到服务器。
//
// 返回 { uploaded, failed, keyById }：
//   keyById 是 attachmentId → storage_key 的全量映射（含此前已经传好的），
//   调用方拿它回填文档里的附件元数据 —— 只报数量没法回填，换设备就仍看不到文件。
export async function flushPendingAttachments() {
  const db = await openDB()
  const all = await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).getAll()
    req.onsuccess = () => resolve(req.result || [])
    req.onerror = () => reject(req.error || new Error('读取待传附件失败'))
  })

  const keyById = {}
  let uploaded = 0
  let failed = 0

  for (const rec of all) {
    if (!rec?.id) continue
    // 之前已经传成功的，直接收进映射（文档里可能还缺这个 key）
    if (rec.uploaded && rec.storage_key) {
      keyById[rec.id] = rec.storage_key
      continue
    }
    if (!rec.blob) {
      failed++
      continue
    }
    try {
      const asFile = new File([rec.blob], rec.name || 'attachment', { type: rec.type || '' })
      const result = await uploadToServer(asFile)
      rec.uploaded = true
      rec.storage_key = result.storage_key
      await writeLocal(rec)
      keyById[rec.id] = result.storage_key
      uploaded++
    } catch {
      // 仍不通就留着，下次启动再试
      failed++
    }
  }
  return { uploaded, failed, keyById }
}

// 读取本地暂存记录（含 blob），不访问网络
export async function getAttachmentRecord(id) {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).get(id)
    req.onsuccess = () => resolve(req.result || null)
    req.onerror = () => reject(req.error || new Error('附件读取失败'))
  })
}

export async function getAttachment(id) {
  return getAttachmentRecord(id)
}

// 删除：本地与云端都清。云端失败不阻塞——孤儿文件由后端定期清理，
// 而用户眼前这条记录必须消失。
export async function deleteAttachment(id, storageKey) {
  const db = await openDB()
  const record = await getAttachmentRecord(id).catch(() => null)
  const key = storageKey || record?.storage_key

  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).delete(id)
    tx.oncomplete = () => resolve(true)
    tx.onerror = () => reject(tx.error || new Error('附件删除失败'))
  })

  if (key) await deleteRemoteFile(key)
  return true
}

export async function clearAttachments() {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).clear()
    tx.oncomplete = () => resolve(true)
    tx.onerror = () => reject(tx.error || new Error('附件库清空失败'))
  })
}

export async function listAttachmentIds() {
  const db = await openDB()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const req = tx.objectStore(STORE_NAME).getAllKeys()
    req.onsuccess = () => resolve(req.result || [])
    req.onerror = () => reject(req.error || new Error('附件索引读取失败'))
  })
}

// ---------- 查看 / 下载 ----------

const PREVIEWABLE = ['png', 'jpg', 'jpeg', 'webp', 'gif', 'pdf', 'bmp', 'svg']

// 取附件的可访问 URL。
//
// 注意这里和旧实现的差别：旧版返回的是 blob: URL（需要 revoke）；
// 现在若附件在云端，直接返回服务器 URL —— 浏览器可以自己缓存，
// 也能让 PDF 在线翻页（blob URL 在部分浏览器里不支持 PDF 分段加载）。
//
// 返回 { url, revoke }。revoke 对服务器 URL 是空函数，调用方不用分支。
export async function resolveAttachment(att) {
  // 1) 最老的格式：base64 直接内联在元数据里
  if (att?.data) return { url: att.data, revoke: () => {} }

  // 2) 本地暂存（离线上传的，或上传成功时顺手留的那份）
  const record = await getAttachmentRecord(att?.id).catch(() => null)
  if (record?.blob) {
    const url = URL.createObjectURL(record.blob)
    return { url, revoke: () => URL.revokeObjectURL(url) }
  }

  // 3) 云端回源：元数据里带 storage_key 就说明在服务器上
  const key = att?.storage_key || record?.storage_key
  if (key) return { url: fileUrl(key), revoke: () => {} }

  return { url: '', revoke: () => {} }
}

// 图片 / PDF 新窗口预览，Word 等直接下载保存
export async function openAttachment(att) {
  const { url, revoke } = await resolveAttachment(att)
  if (!url) throw new Error('附件内容已丢失，请重新上传')

  const ext = String(att.type || att.ext || '').toLowerCase().replace(/^\./, '')
  if (PREVIEWABLE.includes(ext)) {
    window.open(url, '_blank', 'noopener')
    window.setTimeout(revoke, 60_000)
    return
  }

  // 云端 URL 是跨源/同源直链，用 <a download> 让浏览器按 filename 保存；
  // 若跨源，download 属性会被忽略，退化为新窗口打开，仍可用。
  const a = document.createElement('a')
  a.href = url
  a.download = att.name || 'attachment'
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(revoke, 60_000)
}