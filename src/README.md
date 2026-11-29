# src/ — 前端界面代码

本目录是「考研进度追踪」的**前端**，React 单页应用（SPA）。后端在 `server/`。

## 职责

- 渲染全部界面：时间轴、每日日志、章节目录、错题档案、月考分析
- 管理与浏览器本地数据（`localStorage` 存结构化状态，`IndexedDB` 缓存附件）
- 调用 `/api/v1/*` 与后端通信，完成账号登录、多设备同步、附件上传

## 目录速览

| 路径 | 说明 |
|------|------|
| `main.jsx` | 入口（含 e2e 调试出口，仅非生产构建） |
| `App.jsx` | 主控制器（AI 循环 + 路由 + 同步启动） |
| `store.js` | 数据层（localStorage + 字段级迁移 + 变更通道） |
| `data.js` | 种子数据 + 科目配置（数二 150 / 英二 100 / 408 150 / 政治 100） |
| `pages/` | 5 个数据页面：Timeline / Daily / Syllabus / Wrong / Exams |
| `components/` | 登录面板、对话面板、备份面板、迁移面板、同步状态条等 |
| `agent/` | AI 智能体（对话式操作数据，17 个工具，写操作需确认后落盘） |
| `utils/` | `auth.js` 会话状态、`cloudSync.js` 同步客户端、`attachments.js` 附件层 |

## 启动

在**仓库根目录**执行（`package.json` 与 `vite.config.js` 都在根目录）：

```bash
npm install
npm run dev      # 开发，默认 5173 端口，/api/v1 代理到后端 8001
npm run build    # 产出 dist/（不入库）
```

---

后端说明见 [server/README.md](../server/README.md)，整体说明见根目录 [README.md](../README.md)。