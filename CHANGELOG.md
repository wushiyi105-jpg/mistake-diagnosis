# Changelog

## 0.4.1 - 2026-12-14

- MD-R1：确认时从原始 case 重建 draft/facts，逐字段核对输入、事实摘要与兼容字段；严格绑定 B/C 阶段与完整 plan，重放成功/失败工具、唯一 final 和原模型稿；编辑改为保存原稿、终稿、逐字段 before/after 日志并重放；Markdown 从可信 case/facts/output 重渲染并核对原始字节 SHA。
- MD-R2：Web/CLI/Agent/probe 每次实时解析逐字段 effective config，非空外部环境优先、SQLite 回退；`apply_env()` 改为 no-op，clear 只清数据库密钥，不再沿用旧 Bearer；设置页显示整体和逐字段来源。
- MD-R3：新增真实 HTTP 双合法模型产物、Agent 多轮 exchange、合法编辑与确认、失败工具恢复、live BYOK、15 文件原始字节 manifest 和单字节篡改证据。
- 版本升 0.4.1；测试增至 82 例（含 8 个整改回归与 1 个证据归档用例）。

## 0.4.0 - 2026-12-12

- 阶段 C：tool-or-final 证据规划，7 个只读工具、最多 5 步、final 前必须有成功取证。
- 计划摘要（轨迹、工具、观察 SHA）纳入终稿摘要；确认时逐工具重放并重跑 21 项门禁。
- BYOK：单行 SQLite 封印密钥、末四位掩码、数据库优先、验活与清除；Web 与 CLI 共用。
- 七页 UI（落地、工作台、详情、方法、助手、设置、可靠性），`POST /agent/diagnoses` 与设置 API。
- CLI 新增 `agent` 与 `settings-show/set/clear/probe`；测试新增 9 例 agent/BYOK，共 73 例。
- 9 张整页截图与 PAGES / SELF_CHECK 文档。

## 0.2.0 - 2026-12-11

- 运行时模型参与核心任务：一次 HTTP 调用产出综述、薄弱点归因、练习计划、错因分布、优先级与复测检查点。
- 七族 21 项门禁：结构、阻断覆盖、数字一致、证据可查、可执行、优先级引用、禁用话术。
- SQLite 多版本存储（`review_id` 主键 + `version`）、修订重跑门禁、确认前校验成稿摘要。
- CLI 8 命令、Web 11 端点、工作台与诊断详情页、合成 HTTP 证据。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
