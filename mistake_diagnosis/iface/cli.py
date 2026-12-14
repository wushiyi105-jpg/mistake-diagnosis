"""Typer command line for mistake_diagnosis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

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
    apply_edits,
    build_draft,
    confirm_diagnosis,
    load_case,
    run_agent_diagnosis,
    run_diagnosis,
)
from mistake_diagnosis.domain.facts import FactsError
from mistake_diagnosis.domain.model import ModelConfigError, ModelOutputError
from mistake_diagnosis.domain.plan import PlanError
from mistake_diagnosis.domain.store import Store

app = typer.Typer(help="错题诊断：重「归因」非「出题」")
console = Console()


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Validate a case and write a model-pending draft."""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print("状态：model_pending（阶段 A 草稿壳，尚未调用模型）")


@app.command()
def run(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    sheet: Annotated[Path | None, typer.Option("--sheet", "-s", dir_okay=False)] = None,
) -> None:
    """Call the runtime model, gate the output and persist the diagnosis."""
    try:
        case = load_case(input_path)
        result = run_diagnosis(case, store=Store())
    except (CaseValidationError, FactsError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelConfigError as exc:
        console.print(f"[red]模型未配置：{exc}[/red]")
        raise typer.Exit(3) from exc
    except ModelOutputError as exc:
        console.print(f"[red]模型输出不合法：{exc}[/red]")
        raise typer.Exit(4) from exc
    except GateFailure as exc:
        console.print(f"[red]门禁未通过：{', '.join(exc.gate['failed'])}[/red]")
        raise typer.Exit(5) from exc
    if sheet is not None:
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text(result["markdown"], encoding="utf-8")
    console.print(f"[green]诊断完成：{result['digests']['review_id']}[/green]")
    console.print(
        f"作答 {result['facts']['counts']['records']} 次，"
        f"错 {result['facts']['counts']['wrong']} 题，"
        f"阻断问题 {result['facts']['counts']['blocking']} 条"
    )
    console.print(f"门禁 {result['gate']['checks_count']} 项全部通过")


@app.command()
def show(review_id: Annotated[str, typer.Argument()]) -> None:
    """Print the stored markdown sheet."""
    stored = Store().get(review_id)
    if stored is None:
        console.print(f"[red]未找到诊断：{review_id}[/red]")
        raise typer.Exit(1)
    console.print(stored["markdown"])


@app.command()
def export(
    review_id: Annotated[str, typer.Argument()],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """Export the stored markdown sheet to a file."""
    stored = Store().get(review_id)
    if stored is None:
        console.print(f"[red]未找到诊断：{review_id}[/red]")
        raise typer.Exit(1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(stored["markdown"], encoding="utf-8")
    console.print(f"[green]已导出：{out}[/green]")


@app.command()
def revise(
    review_id: Annotated[str, typer.Argument()],
    patch: Annotated[Path, typer.Option("--patch", "-p", exists=True, dir_okay=False)],
) -> None:
    """Apply a JSON patch to an unconfirmed diagnosis and re-run the gates."""
    try:
        payload = json.loads(patch.read_text(encoding="utf-8"))
        result = apply_edits(review_id, payload, store=Store())
    except (ReviewNotFound, ConfirmedVersionError, EditsRejected) as exc:
        console.print(f"[red]无法修订：{exc}[/red]")
        raise typer.Exit(1) from exc
    except GateFailure as exc:
        console.print(f"[red]修订后门禁未通过：{', '.join(exc.gate['failed'])}[/red]")
        raise typer.Exit(5) from exc
    console.print(
        f"[green]新版本：{result['digests']['review_id']}（v{result['version']}）[/green]"
    )


@app.command()
def confirm(review_id: Annotated[str, typer.Argument()]) -> None:
    """Confirm a diagnosis after verifying its digest."""
    try:
        stored = confirm_diagnosis(review_id, store=Store())
    except ReviewNotFound as exc:
        console.print(f"[red]未找到诊断：{review_id}[/red]")
        raise typer.Exit(1) from exc
    console.print(f"[green]已确认：{stored['review_id']}（v{stored['version']}）[/green]")


@app.command()
def history() -> None:
    """List stored diagnoses with status and version."""
    store = Store()
    records = store.list_reviews()
    if not records:
        console.print("暂无记录")
        return
    for record in records:
        console.print(
            f"{record['review_id']} v{record['version']} {record['status']} "
            f"作答{record['total']} 阻断{record['blocking']} {record['updated_at']}"
        )
    summary = store.summary()
    console.print(f"合计 {summary['reviews']} 条，已确认 {summary['confirmed']} 条")


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    sheet: Annotated[Path | None, typer.Option("--sheet", "-s", dir_okay=False)] = None,
) -> None:
    """Run the tool-or-final diagnosis: evidence first, then the gated plan."""
    try:
        case = load_case(input_path)
        result = run_agent_diagnosis(case, store=Store())
    except (CaseValidationError, FactsError, json.JSONDecodeError, OSError) as exc:
        console.print(f"[red]输入无效：{exc}[/red]")
        raise typer.Exit(2) from exc
    except ModelConfigError as exc:
        console.print(f"[red]模型未配置：{exc}[/red]")
        raise typer.Exit(3) from exc
    except ModelOutputError as exc:
        console.print(f"[red]模型输出不合法：{exc}[/red]")
        raise typer.Exit(4) from exc
    except PlanError as exc:
        console.print(f"[red]规划被拒绝：{exc}[/red]")
        raise typer.Exit(5) from exc
    except GateFailure as exc:
        console.print(f"[red]门禁未通过：{', '.join(exc.gate['failed'])}[/red]")
        raise typer.Exit(5) from exc
    if sheet is not None:
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text(result["markdown"], encoding="utf-8")
    plan = result["record"]["payload"]["agent_plan"]
    console.print(
        f"[green]诊断完成：{result['digests']['review_id']} · "
        f"工具 {plan['tool_calls']} 次 / {plan['step_count']} 步[/green]"
    )
    console.print(f"门禁 {result['gate']['checks_count']} 项全部通过")


@app.command("settings-show")
def settings_show() -> None:
    """Show the effective BYOK settings with a masked key."""
    view = settings_view()
    sources = view.get("sources", {})
    console.print(f"source={view['source']} base_url={view['base_url']} model={view['model']}")
    console.print(f"key={view['key_masked'] or '未配置'} updated={view['updated_at']}")
    console.print(
        "fields="
        + " ".join(
            f"{name}:{sources.get(name, 'unset')}"
            for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
        )
    )


@app.command("settings-set")
def settings_set(
    base_url: Annotated[str, typer.Option("--base-url")],
    model: Annotated[str, typer.Option("--model")],
    api_key: Annotated[str | None, typer.Option("--api-key")] = None,
) -> None:
    """Save BYOK settings; the key is sealed in local SQLite."""
    try:
        view = save_settings(base_url, model, api_key)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    console.print(
        f"[green]已保存：{view['base_url']} / {view['model']} / {view['key_masked']}[/green]"
    )


@app.command("settings-clear")
def settings_clear() -> None:
    """Remove the stored API key."""
    view = clear_key()
    console.print(f"[green]已清除密钥；当前 key={view['key_masked'] or '未配置'}[/green]")


@app.command("settings-probe")
def settings_probe() -> None:
    """Send one minimal request to verify the saved model connection."""
    try:
        result = probe_saved()
    except ModelConfigError as exc:
        console.print(f"[red]模型未配置：{exc}[/red]")
        raise typer.Exit(3) from exc
    except ModelOutputError as exc:
        console.print(f"[red]验活失败：{exc}[/red]")
        raise typer.Exit(4) from exc
    console.print(f"[green]验活成功：{result['model']}[/green]")


@app.command()
def doctor() -> None:
    """Report package, sample and database availability."""
    sample = Path(__file__).resolve().parents[2] / "examples" / "mistake-diagnosis-case.json"
    console.print(f"package=mistake_diagnosis version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    console.print(f"db={Store().path}")
    view = settings_view()
    console.print(
        f"model={'configured' if view['model'] else 'missing'} "
        f"source={view['source']} key={view['key_masked'] or 'missing'}"
    )
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
