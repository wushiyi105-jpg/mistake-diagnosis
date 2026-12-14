"""Runtime LLM transport and output parsing for mistake_diagnosis."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from mistake_diagnosis.domain.spec import (
    ACTION_WORDS,
    CAUSES,
    FORBIDDEN_PHRASES,
    LIMITS,
    OUTPUT_KEYS,
)

SYSTEM_PROMPT = """你是一名学科诊断教研员。
程序已经算好错题分布，你只负责归因和练习路径，不得改写数字。
必须只输出一个 JSON 对象，键固定为 summary、weaknesses、plan、priorities、causes、checkpoints。

硬规则：
1. 所有数字必须逐字来自输入事实，不得四舍五入、不得自造。
2. summary（{smin}-{smax} 字）必须写明「共 N 次作答」「错 N 题」「整体错误率 X%」，
   并说明主要薄弱环节；只诊断，不出新题。
3. weaknesses 2-6 条，每条键固定为 kp、cause、explanation、evidence、severity：
   - kp 用知识点编号（如 K3）；cause 用输入中出现过的错因码；
   - explanation（{emin}-{emax} 字）必须包含该知识点的「错误率 X%」，X 与事实一致；
   - evidence 1-3 个错题 qid，必须属于该知识点且确为错题；
   - severity 取 高/中/低，需与错误率匹配（≥80% 高，≥60% 中，其余低）。
4. plan 3-7 讲，键固定为 session_no、kp、focus、drill、minutes：
   - focus 以「第 N 讲」开头并含动作词（{actions} 之一）；
   - drill 写清练什么、练几题；minutes 取 15-40 整数，总和 90-240；
   - focus 中必须写明「限时 M 分钟」，M 等于本题 minutes。
5. priorities 2-5 个知识点编号，按错误率从高到低排列，且只能来自薄弱点。
6. causes 1-4 条，键固定为 cause_code、description、share_note；
   share_note 必须写「占错题 N 处」，N 等于该错因的实际处数。
7. checkpoints 2-4 条，每条 10-80 字，写可核查的复测指标（如某知识点限时 10 题错误率降到 20%）。
8. 禁止出现：{forbidden}。
9. 不得声称某知识点薄弱却给出 0 错的数据；不得遗漏阻断问题。"""


class ModelConfigError(RuntimeError):
    """Raised when the model endpoint is not configured."""


class ModelTimeout(RuntimeError):
    """Raised when the upstream model call exceeds its deadline."""


class ModelHTTPError(RuntimeError):
    """Raised when the upstream model returns a non-2xx response."""


class ModelOutputError(RuntimeError):
    """Raised when the model output cannot be parsed into the required schema."""


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> ModelConfig:
        base_url = os.environ.get("LLM_BASE_URL", "").strip()
        model = os.environ.get("LLM_MODEL", "").strip()
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        if not base_url or not model:
            raise ModelConfigError("LLM_BASE_URL and LLM_MODEL must be configured")
        raw_timeout = os.environ.get("LLM_TIMEOUT_SECONDS", "30").strip() or "30"
        try:
            timeout = float(raw_timeout)
        except ValueError as exc:
            raise ModelConfigError("LLM_TIMEOUT_SECONDS must be numeric") from exc
        return cls(
            base_url=base_url.rstrip("/"),
            model=model,
            api_key=api_key,
            timeout_seconds=timeout,
        )


def resolve_config() -> ModelConfig:
    """Resolve the live environment/SQLite configuration at call time."""
    from mistake_diagnosis.domain import ai_settings

    return ai_settings.effective_config()


def build_messages(facts: dict[str, Any]) -> list[dict[str, str]]:
    """Build a single-shot prompt that carries the deterministic facts."""
    system = SYSTEM_PROMPT.format(
        smin=LIMITS["summary_min"],
        smax=LIMITS["summary_max"],
        emin=LIMITS["weak_explanation_min"],
        emax=LIMITS["weak_explanation_max"],
        actions="、".join(ACTION_WORDS),
        forbidden="、".join(FORBIDDEN_PHRASES),
    )
    payload = {
        "episode": {
            "student": facts["student"],
            "curriculum": facts["curriculum"],
            "window": facts["window"],
            "counts": facts["counts"],
        },
        "knowledge_points": facts["knowledge_points"],
        "types": facts["types"],
        "causes": facts["causes"],
        "problems": facts["problems"],
        "records": facts["records"],
        "cause_labels": CAUSES,
    }
    user = (
        "以下是程序统计出的错题事实，请据此输出诊断 JSON。所有百分比与计数必须照抄。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


class HttpTransport:
    """One-shot chat-completions client with explicit failure modes."""

    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self.requests = 0

    def complete(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body = json.dumps(
            {"model": self.config.model, "messages": messages, "temperature": 0},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        request = urllib.request.Request(
            f"{self.config.base_url}/chat/completions",
            data=body,
            method="POST",
            headers=headers,
        )
        self.requests += 1
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw = response.read()
        except TimeoutError as exc:
            raise ModelTimeout("model call timed out") from exc
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise ModelHTTPError(f"model returned HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ModelTimeout("model call timed out") from exc
            raise ModelHTTPError(f"model endpoint unreachable: {exc.reason}") from exc
        try:
            envelope = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelOutputError("model response is not JSON") from exc
        return parse_envelope(envelope)


def parse_envelope(envelope: Any) -> dict[str, Any]:
    if not isinstance(envelope, dict):
        raise ModelOutputError("envelope must be an object")
    choices = envelope.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelOutputError("envelope.choices must be a non-empty array")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise ModelOutputError("message content must be a non-empty string")
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"model content is not JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ModelOutputError("model content must be a JSON object")
    return parsed


def parse_output(payload: Any) -> dict[str, Any]:
    """Validate the top-level key set; deeper checks live in the gate."""
    if not isinstance(payload, dict):
        raise ModelOutputError("model output must be an object")
    keys = set(payload)
    missing = [key for key in OUTPUT_KEYS if key not in keys]
    extra = sorted(keys - set(OUTPUT_KEYS))
    if missing:
        raise ModelOutputError(f"model output missing keys: {missing}")
    if extra:
        raise ModelOutputError(f"model output has unexpected keys: {extra}")
    for key in ("weaknesses", "plan", "priorities", "causes", "checkpoints"):
        if not isinstance(payload[key], list) or not payload[key]:
            raise ModelOutputError(f"{key} must be a non-empty array")
    if not isinstance(payload["summary"], str) or not payload["summary"].strip():
        raise ModelOutputError("summary must be a non-empty string")
    return payload


PLANNER_SYSTEM = """你是学科错题诊断规划器。
必须遵循 tool-or-final 协议，每次只输出一个 JSON 对象。
允许两种动作，键集必须精确匹配：
1. 查证据：{"action":"tool","tool":"工具名","args":{...},"reason":"为什么现在查它"}
2. 收口：{"action":"final","output":{六个正式键},"reason":"为什么证据已足够"}

规则：
- 最多 5 步；final 之前必须至少成功调用一个只读工具，不能凭记忆直接收口。
- 工具只读，返回作答/错题/错误率、知识点、题型、错因、趋势与问题；不得要求修改这些事实。
- final output 必须与单次诊断任务同一 schema，且只能基于工具实际返回的证据。
- 不得改写百分比与计数，不得自造错因码，不得出新题，不得建议忽略阻断问题。
- 只输出 JSON，不要 Markdown 代码块，不要解释文本。

final output 固定六键：
{
  "summary": "120-400 字综述（共 N 次作答、错 N 题、整体错误率 X%）",
  "weaknesses": [{"kp": "K3", "cause": "C-SIGN", "explanation": "40-220 字",
                  "evidence": ["Q01"], "severity": "高"}],
  "plan": [{"session_no": 1, "kp": "K3", "focus": "第 1 讲：…限时 30 分钟",
            "drill": "练什么、练几题", "minutes": 30}],
  "priorities": ["K3"],
  "causes": [{"cause_code": "C-SIGN", "description": "错因说明",
              "share_note": "占错题 6 处"}],
  "checkpoints": ["两周后 K3 限时 10 题错误率降到 20%"]
}"""


def chat_json(
    messages: list[dict[str, str]],
    config: ModelConfig | None = None,
    transport: HttpTransport | None = None,
) -> dict[str, Any]:
    """One model decision through the same explicit failure path."""
    cfg = config or (getattr(transport, "config", None) if transport else None)
    cfg = cfg or resolve_config()
    client = transport or HttpTransport(cfg)
    return client.complete(messages)


def planner_messages(
    case: dict[str, Any],
    facts: dict[str, Any],
    state: dict[str, Any],
    trace: list[dict[str, Any]],
) -> list[dict[str, str]]:
    history = [
        {
            "step": item.get("step"),
            "action": item.get("action"),
            "tool": item.get("tool"),
            "args": item.get("args"),
            "reason": item.get("reason"),
            "ok": item.get("ok"),
            "observation": item.get("observation"),
            "observation_sha256": item.get("observation_sha256"),
            "error": item.get("error"),
        }
        for item in trace
        if item.get("action") == "tool"
    ]
    payload = {
        "case_id": case["case_id"],
        "context": case["context"],
        "step": state["step"],
        "tools": state["tools"],
        "facts": {
            "student": facts["student"],
            "curriculum": facts["curriculum"],
            "window": facts["window"],
            "counts": facts["counts"],
            "knowledge_points": facts["knowledge_points"],
            "types": facts["types"],
            "causes": facts["causes"],
            "trend": facts["trend"],
            "problems": facts["problems"],
        },
        "previous_steps": history,
    }
    return [
        {"role": "system", "content": PLANNER_SYSTEM},
        {
            "role": "user",
            "content": (
                "以下为唯一证据。请决定下一步：查一个工具，或证据足够时输出 final。\n"
                + json.dumps(payload, ensure_ascii=False, sort_keys=True)
            ),
        },
    ]


def probe_model(
    config: ModelConfig | None = None,
    transport: HttpTransport | None = None,
) -> dict[str, Any]:
    cfg = config or (getattr(transport, "config", None) if transport else None)
    cfg = cfg or resolve_config()
    data = chat_json(
        [{"role": "user", "content": '只输出一个 JSON 对象：{"ok": true}'}],
        config=cfg,
        transport=transport,
    )
    if data.get("ok") is not True:
        raise ModelOutputError("探测响应缺少 ok=true")
    return {"status": "ok", "model": cfg.model, "base_url": cfg.base_url}
