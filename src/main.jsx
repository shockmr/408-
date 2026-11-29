import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

// 端到端测试用的调试出口。
//
// 只在非生产构建里挂：生产环境不留任何可以绕过 UI 直接改数据的后门。
// 用动态 import 而不是静态引入，让 store / cloudSync 在生产包里
// 仍然只由 App 那条链路决定是否加载。
if (import.meta.env.DEV || import.meta.env.MODE === 'e2e') {
  Promise.all([import('./store'), import('./utils/cloudSync')]).then(([store, sync]) => {
    window.__store = store
    window.__sync = sync
  })
}
