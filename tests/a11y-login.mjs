import { chromium } from 'playwright'
import path from 'node:path'

const lum = (hex) => {
  const c = hex.replace('#','').match(/../g).map(h => parseInt(h,16)/255)
    .map(v => v <= 0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4))
  return 0.2126*c[0] + 0.7152*c[1] + 0.0722*c[2]
}
const ratio = (a,b) => { const [x,y]=[lum(a),lum(b)].sort((m,n)=>n-m); return (x+0.05)/(y+0.05) }

const PAIRS = [
  ['主文字 ink / 纸 paper',        '#1A1917', '#FBFAF7', 4.5],
  ['次文字 ink-2 / paper',         '#5B5750', '#FBFAF7', 4.5],
  ['辅助 ink-3 / paper',          '#6E6960', '#FBFAF7', 4.5],
  ['占位符 ph / 白',              '#7A7368', '#FFFFFF', 4.5],
  ['印章红 seal / paper',          '#AE3A2D', '#FBFAF7', 4.5],
  ['错误文字 #7E2A21 / #FBF0EE',   '#7E2A21', '#FBF0EE', 4.5],
  ['成功文字 #2F4C38 / #F0F4F0',   '#2F4C38', '#F0F4F0', 4.5],
  ['按钮字 paper / ink',           '#FBFAF7', '#1A1917', 4.5],
]

console.log('=== 对比度 ===')
for (const [label, a, b, need] of PAIRS) {
  const r = ratio(a,b)
  const ok = r >= need
  console.log(`${ok?'✓':'✗'} ${r.toFixed(2)}:1  (需 ${need})  ${label}`)
}

const file = 'file:///' + path.resolve('design/login.html').replace(/\\/g, '/')
const br = await chromium.launch()

console.log('\n=== 页面检查 ===')
for (const vp of [{w:390,h:780,n:'手机 390'},{w:768,h:900,n:'平板 768'},{w:1440,h:900,n:'桌面 1440'}]) {
  const p = await br.newPage({ viewport:{width:vp.w,height:vp.h} })
  await p.goto(file); await p.waitForTimeout(200)
  const m = await p.evaluate(() => ({
    scrollW: document.documentElement.scrollWidth,
    clientW: document.documentElement.clientWidth,
    h1: getComputedStyle(document.querySelector('h1')).fontSize,
    cardW: document.querySelector('.sheet').getBoundingClientRect().width,
  }))
  const overflow = m.scrollW > m.clientW
  console.log(`${overflow?'✗ 横向溢出':'✓ 无横向溢出'} | ${vp.n} | 卡宽 ${m.cardW.toFixed(0)}px | h1 ${m.h1}`)
  await p.close()
}

// 键盘可达性
const p = await br.newPage({ viewport:{width:1440,height:900} })
await p.goto(file)
const order = []
for (let i=0;i<10;i++) {
  await p.keyboard.press('Tab')
  order.push(await p.evaluate(() => {
    const el = document.activeElement
    if (!el || el === document.body) return 'body'
    const label = el.id || el.textContent.trim().slice(0,12) || el.tagName
    const outline = getComputedStyle(el).outlineStyle
    return `${label}[${outline}]`
  }))
}
console.log('\n=== Tab 顺序（含 outline 样式）===')
order.forEach((o,i) => console.log(` ${i+1}. ${o}`))

await br.close()
