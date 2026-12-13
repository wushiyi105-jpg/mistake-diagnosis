# 错题诊断

重「归因」非「出题」。本仓从「教育/培训」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 C：在单次模型诊断之上补齐 tool-or-final 证据规划、BYOK、七页 UI 与 85 分自检。模型先查 7 个只读工具（最多 5 步），再输出综述、薄弱点归因、错因分布与 3-7 讲专项练习；所有数字由程序计算并逐字校验，21 项门禁通过后才允许确认。确认时重算统计、逐工具重放并重跑门禁。

## 页面与接口

- 七页：`/`、`/workbench`、`/reviews/{id}`、`/method`、`/assistant`、`/settings`、`/about`
- 独立执行：`POST /agent/diagnoses`，或 CLI `python -m mistake_diagnosis agent -i case.json`
- BYOK：设置页或 CLI `settings-set/show/probe/clear`，密钥仅以末四位显示

## 核心模型任务

> 对错误步骤和分布提出薄弱点归因及专项练习路径

正式产物：错因画像与练习计划（Markdown 成稿 + JSON 载荷 + SQLite 版本）。

## 硬事实

- 按知识点、题型、知识点×题型矩阵统计作答/错题/错误率；
- 错因计数与占比、同一知识点连续错题、近 14 天对比更早阶段；
- 薄弱判定阈值、题型短板、错因聚集、样本不足与未覆盖提醒；
- 上述数字与百分比字符串进入模型提示，门禁逐字比对，模型不得改写。

## 门禁（21 项，七族）

| 族 | 项数 | 内容 |
| --- | --- | --- |
| G1 结构 | 6 | 综述长度、薄弱点键集、练习讲次与时长、优先级、错因、检查点 |
| G2 覆盖 | 3 | 阻断问题全覆盖、薄弱点须由程序判定、每个薄弱点都有练习 |
| G3 数字 | 6 | 总作答/错题/整体错误率、薄弱点错误率、限时分钟、错因处数 |
| G4 证据 | 3 | 证据须为真实错题、须属于该知识点、错因须来自该点错题 |
| G5 可执行 | 1 | 练习重点与练法含动作词 |
| G6 引用 | 1 | 优先级与程序薄弱序一致 |
| G7 禁用 | 1 | 禁止「多刷题就行」「保证提分」「重新出题」等话术 |

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 只校验输入，写 model_pending 草稿
python -m mistake_diagnosis intake -i examples/mistake-diagnosis-case.json -o draft.json

# 真实调用运行时模型（需配置 LLM_BASE_URL / LLM_MODEL / LLM_API_KEY）
python -m mistake_diagnosis run -i examples/mistake-diagnosis-case.json --sheet sheet.md
python -m mistake_diagnosis history
python -m mistake_diagnosis confirm MD-XXXXXXXXXXXX

uvicorn mistake_diagnosis.iface.web:app --reload
```

## 接口

CLI 8 命令：`intake / run / show / export / revise / confirm / history / doctor`。

Web 11 端点：`GET /`、`POST /intake`、`POST /diagnoses`、`GET /diagnoses`、`GET /diagnoses/{id}`、`GET /diagnoses/{id}/card`、`GET /diagnoses/{id}/sheet`、`POST /diagnoses/{id}/edits`、`POST /diagnoses/{id}/confirm`、`GET /sample`、`GET /healthz`。

## 输入样例

`examples/mistake-diagnosis-case.json`：34 次作答、19 题错、7 个知识点、3 种题型，埋入符号错误聚集、连续错题、近期退步与未覆盖知识点。仅用于契约测试与合成证据，不代表真实学生数据。

## 目录

```text
mistake_diagnosis/
  domain/       spec / facts / model / gate / render / store / engine
  iface/        Typer CLI / FastAPI Web
  templates/    工作台与诊断详情页
examples/       合成输入
docs/           商用标准、AI 能力边界、构建状态
tests/          契约、事实、模型、门禁、流程测试
```

## 开发边界

- Python 3.10+；运行时依赖与开发依赖见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- CI 使用合成 OpenAI 兼容端点，覆盖 3.10/3.12 双版本；真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`。

## 作者

Caspian Rhodes · GitHub @wuCaspian Rhodes105-jpg · BurkhardKellie@outlook.com
