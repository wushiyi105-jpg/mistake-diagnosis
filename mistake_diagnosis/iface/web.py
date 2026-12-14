"""FastAPI entry point for mistake_diagnosis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from mistake_diagnosis import __version__
from mistake_diagnosis.domain.ai_settings import (
    clear_key,
    probe_saved,
    save_settings,
    settings_view,
)
from mistake_diagnosis.domain.engine import (
    CaseValidationError,
    ConfirmedVersionError,
    EditsRejected,
    GateFailure,
    ReviewNotFound,
    TamperError,
    apply_edits,
    build_draft,
    confirm_diagnosis,
    run_agent_diagnosis,
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import FactsError
from mistake_diagnosis.domain.model import ModelConfigError, ModelOutputError
from mistake_diagnosis.domain.plan import PlanError
from mistake_diagnosis.domain.spec import CAUSES, GATE_CHECKS
from mistake_diagnosis.domain.store import Store, db_path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
STATIC = Path(__file__).resolve().parents[1] / "static"
app = FastAPI(title="错题诊断", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES))


def _page(request: Request, name: str, title: str, **extra: Any) -> HTMLResponse:
    context = {"request": request, "title": title, "version": __version__, **extra}
    return templates.TemplateResponse(request=request, name=name, context=context)


def _record_json(record: dict[str, Any]) -> dict[str, Any]:
    payload = record["payload"]
    plan = payload.get("agent_plan")
    return {
        "review_id": record["review_id"],
        "case_id": record["case_id"],
        "version": record["version"],
        "status": record["status"],
        "stage": payload.get("stage"),
        "total": record["total"],
        "blocking": record["blocking"],
        "updated_at": record["updated_at"],
        "digests": payload["digests"],
        "output": payload["output"],
        "original_output": payload.get("original_output"),
        "model_output": payload.get("model_output"),
        "edited": bool(payload.get("edited")),
        "edit_log": payload.get("edit_log", []),
        "edits": payload.get("edit_log", []),
        "gate": payload["gate"],
        "facts": payload["facts"],
        "agent_plan": plan,
        "model_meta": payload.get("model_meta"),
        "markdown": record["markdown"],
    }


@app.get("/", response_class=HTMLResponse)
def landing(request: Request) -> HTMLResponse:
    store = Store()
    return _page(
        request,
        "landing.html",
        "错题诊断",
        summary=store.summary(),
        records=store.list_reviews()[:6],
        gate_checks=GATE_CHECKS,
        causes=CAUSES,
    )


@app.get("/workbench", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    return _page(request, "workbench.html", "工作台 · 错题诊断")


@app.get("/method", response_class=HTMLResponse)
def method(request: Request) -> HTMLResponse:
    return _page(
        request,
        "method.html",
        "方法 · 错题诊断",
        gate_checks=GATE_CHECKS,
        causes=CAUSES,
    )


@app.get("/assistant", response_class=HTMLResponse)
def assistant(request: Request) -> HTMLResponse:
    return _page(request, "assistant.html", "模型助手 · 错题诊断")


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    return _page(request, "settings.html", "设置 · 错题诊断")


@app.get("/about", response_class=HTMLResponse)
def about(request: Request) -> HTMLResponse:
    return _page(request, "about.html", "可靠性 · 错题诊断", gate_checks=GATE_CHECKS)


@app.get("/reviews/{review_id}", response_class=HTMLResponse)
def review_page(request: Request, review_id: str) -> HTMLResponse:
    if Store().get(review_id) is None:
        raise HTTPException(status_code=404, detail="review not found")
    return _page(request, "detail.html", "诊断稿详情", review_id=review_id)


@app.post("/intake")
def intake(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return build_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/diagnoses")
def create_diagnosis(case: dict[str, Any]) -> JSONResponse:
    try:
        result = run_diagnosis(case, store=Store())
    except (CaseValidationError, FactsError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=f"model not configured: {exc}") from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except GateFailure as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "gate failed",
                "failed": exc.gate["failed"],
                "review_id": exc.review_id,
            },
        ) from exc
    return JSONResponse(
        {
            "review_id": result["digests"]["review_id"],
            "status": result["status"],
            "stage": result["record"]["payload"]["stage"],
            "version": result["version"],
            "gate": result["gate"],
            "digests": result["digests"],
            "markdown": result["markdown"],
        }
    )


@app.post("/agent/diagnoses")
def create_agent_diagnosis(case: dict[str, Any]) -> JSONResponse:
    try:
        result = run_agent_diagnosis(case, store=Store())
    except (CaseValidationError, FactsError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ModelConfigError as exc:
        raise HTTPException(status_code=502, detail=f"model not configured: {exc}") from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except PlanError as exc:
        raise HTTPException(
            status_code=409, detail={"message": "plan rejected", "error": str(exc)}
        ) from exc
    except GateFailure as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": "gate failed", "failed": exc.gate["failed"]},
        ) from exc
    plan = result["record"]["payload"].get("agent_plan") or {}
    return JSONResponse(
        {
            "review_id": result["digests"]["review_id"],
            "status": result["status"],
            "version": result["version"],
            "gate": result["gate"],
            "digests": result["digests"],
            "facts": {"counts": result["facts"]["counts"]},
            "agent_plan": {
                "tool_calls": plan.get("tool_calls"),
                "step_count": plan.get("step_count"),
                "tools": plan.get("tools", []),
            },
            "markdown": result["markdown"],
        }
    )


@app.get("/diagnoses")
def list_diagnoses() -> dict[str, Any]:
    store = Store()
    return {
        "reviews": [_record_json(record) for record in store.list_reviews()],
        "summary": store.summary(),
    }


@app.get("/diagnoses/{review_id}")
def get_diagnosis(review_id: str) -> dict[str, Any]:
    record = Store().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="review not found")
    return _record_json(record)


@app.get("/diagnoses/{review_id}/card", response_class=HTMLResponse)
def diagnosis_card(request: Request, review_id: str) -> HTMLResponse:
    record = Store().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="review not found")
    payload = record["payload"]
    return templates.TemplateResponse(
        request=request,
        name="card.html",
        context={
            "title": "诊断详情",
            "version": __version__,
            "record": record,
            "output": payload["output"],
            "facts": payload["facts"],
            "gate": payload["gate"],
            "digests": payload["digests"],
            "causes": CAUSES,
        },
    )


@app.get("/diagnoses/{review_id}/sheet", response_class=PlainTextResponse)
def diagnosis_sheet(review_id: str) -> PlainTextResponse:
    record = Store().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="review not found")
    return PlainTextResponse(record["markdown"], media_type="text/markdown; charset=utf-8")


@app.post("/diagnoses/{review_id}/edits")
def edit_diagnosis(review_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    try:
        result = apply_edits(review_id, patch, store=Store())
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="review not found") from exc
    except ConfirmedVersionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except EditsRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GateFailure as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "gate failed", "failed": exc.gate["failed"]},
        ) from exc
    return {
        "review_id": result["digests"]["review_id"],
        "version": result["version"],
        "status": result["status"],
        "gate": result["gate"],
        "edits": result["edits"],
    }


@app.post("/diagnoses/{review_id}/confirm")
def confirm(review_id: str) -> dict[str, Any]:
    try:
        record = confirm_diagnosis(review_id, store=Store())
    except ReviewNotFound as exc:
        raise HTTPException(status_code=404, detail="review not found") from exc
    except TamperError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "review_id": record["review_id"],
        "version": record["version"],
        "status": record["status"],
        "digests": record["payload"]["digests"],
    }


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return {"database": str(db_path()), "settings": settings_view()}


@app.post("/api/settings")
def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        settings = save_settings(
            str(payload.get("base_url", "")),
            str(payload.get("model", "")),
            payload.get("api_key"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    probe: dict[str, Any] | None = None
    try:
        probe = probe_saved()
    except ModelConfigError as exc:
        probe = {"status": "failed", "detail": str(exc)}
    except ModelOutputError as exc:
        probe = {"status": "failed", "detail": str(exc)}
    return {"database": str(db_path()), "settings": settings, "probe": probe}


@app.post("/api/settings/probe")
def probe_settings() -> dict[str, Any]:
    try:
        return probe_saved()
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.delete("/api/settings")
def delete_settings_key() -> dict[str, Any]:
    return {"settings": clear_key()}


@app.get("/sample")
def sample() -> dict[str, Any]:
    path = ROOT / "examples" / "mistake-diagnosis-case.json"
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
