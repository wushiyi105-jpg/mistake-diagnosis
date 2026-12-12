# 页面说明（阶段 C）

七个页面均为 Jinja 模板，共享 `static/app.css`，前端只调用本项目 API 或静态样例，不加载外部 CDN。

| 路由 | 模板 | 作用 | 关键交互 |
| --- | --- | --- | --- |
| `/` | `landing.html` | 价值主张、硬事实/模型分工、最近诊断 | 打开工作台、看统计口径 |
| `/workbench` | `workbench.html` | 输入错题 JSON、跑 agent、看历史 | 载入样例、查证据并生成、跳转详情 |
| `/reviews/{id}` | `detail.html` | 单份诊断的完整复核 | 六维摘要、薄弱点、计划表、轨迹、门禁摘要、导出与确认 |
| `/method` | `method.html` | 统计口径、8 类问题码、7 类错因、21 项门禁 | 只读 |
| `/assistant` | `assistant.html` | 7 个只读工具、tool-or-final 规则、真实轨迹示例 | 只读 |
| `/settings` | `settings.html` | BYOK 连接配置 | 保存并验活、再次验活、清除密钥 |
| `/about` | `about.html` | 四层摘要、失败路径、确认流程与边界 | 只读 |

## 交互与异常

- 工作台提交 `POST /agent/diagnoses`，成功显示复核编号与工具摘要，失败显示 HTTP 状态与服务端 detail；
- 详情页 `GET /diagnoses/{id}` 渲染，确认按钮调用 `POST /diagnoses/{id}/confirm`，篡改或重放失败返回 409 并显示原因；
- 设置页 `GET/POST/DELETE /api/settings` 与 `POST /api/settings/probe`，密钥仅以末四位掩码展示；
- 移动端 390px 单列堆叠，表格横向滚动，不隐藏关键字段。

## 截图

`docs/screenshots/` 共 9 张：桌面 7 页（landing/workbench/detail/method/assistant/settings/about）+ 移动端
workbench/detail。detail 桌面高度 3100px、移动端 5400px，均为整页截图。
