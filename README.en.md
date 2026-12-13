# 错题诊断

重「归因」非「出题」. This repository is an independent task tool for the "教育/培训" domain, not a generic chat wrapper.

## Stage

Stage A: original repository skeleton. The runtime model path is not implemented yet. The CLI and Web entry points currently validate input, summarize deterministic facts, and emit a `model_pending` draft only. Stage B will add the real model call, confirmation, persistence, and export.

## Core model task

> 对错误步骤和分布提出薄弱点归因及专项练习路径

Formal artifact: 错因画像与练习计划

The model performs semantic judgement, evidence selection, attribution, routing, or generation. Amounts, ratios, thresholds, and eligibility are computed by code first and cannot be rewritten by the model. Missing model configuration, timeouts, invalid output, and unknown references keep an explicit failure state; they never fabricate success.

## Quick start

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m mistake_diagnosis intake --input examples/mistake-diagnosis-case.json --out draft.json
uvicorn mistake_diagnosis.iface.web:app --reload
```

## Author

Caspian Rhodes · GitHub @wuCaspian Rhodes105-jpg · BurkhardKellie@outlook.com
