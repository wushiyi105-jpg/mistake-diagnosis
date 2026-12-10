"""FastAPI entry point for mistake_diagnosis."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from mistake_diagnosis import __version__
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
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import FactsError
from mistake_diagnosis.domain.model import ModelConfigError, ModelOutputError
from mistake_diagnosis.domain.spec import CAUSES, GATE_CHECKS
from mistake_diagnosis.domain.store import Store

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="错题诊断", version=__version__)
templates = Jinja2Templates(directory=str(ROOT / "templates"))


def _record_json(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "review_id": record["review_id"],
        "case_id": record["case_id"],
        "version": record["version"],
        "status": record["status"],
        "total": record["total"],
        "blocking": record["blocking"],
        "updated_at": record["updated_at"],
        "digests": record["payload"]["digests"],
        "output": record["payload"]["output"],
        "gate": record["payload"]["gate"],
        "facts": record["payload"]["facts"],
        "markdown": record["markdown"],
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    store = Store()
    records = store.list_reviews()
    summary = store.summary()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "错题诊断",
            "difference": "重「归因」非「出题」",
            "model_task": "对错误步骤和分布提出薄弱点归因及专项练习路径",
            "artifact": "错因画像与练习计划",
            "summary": summary,
            "records": records,
            "gate_checks": GATE_CHECKS,
            "causes": CAUSES,
        },
    )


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
            "version": result["version"],
            "gate": result["gate"],
            "digests": result["digests"],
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
            detail={
                "message": "gate failed",
                "failed": exc.gate["failed"],
                "review_id": exc.review_id,
            },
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


@app.get("/sample")
def sample() -> dict[str, Any]:
    path = ROOT / "examples" / "mistake-diagnosis-case.json"
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
