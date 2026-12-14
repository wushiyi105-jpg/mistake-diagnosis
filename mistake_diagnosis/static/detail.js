const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

let record = null;

function showError(message) {
  const box = $("detail-error");
  box.textContent = message;
  box.classList.remove("hidden");
}

function badge(kind, text) {
  return `<span class="pill ${kind}">${esc(text)}</span>`;
}

function render() {
  const facts = record.facts;
  const output = record.output;
  const counts = facts.counts;
  const gate = record.gate;
  const plan = record.agent_plan || {};
  $("detail-title").textContent = `复核 ${record.review_id}`;
  $("detail-sub").textContent = `${facts.student.grade || "—"} ${facts.student.subject || ""} · ${facts.window.start} 至 ${facts.window.end}`;
  $("m-records").textContent = counts.records;
  $("m-wrong").textContent = counts.wrong;
  $("m-rate").textContent = `整体错误率 ${counts.error_rate_pct}%`;
  $("m-weak").textContent = counts.weak_points;
  $("m-problems").textContent = counts.problems;
  $("m-severity").textContent = `阻断 ${counts.blocking} · 提醒 ${counts.reminders}`;
  $("detail-badge").textContent = record.status === "confirmed" ? "已确认" : "待确认";
  $("summary").textContent = output.summary;

  $("points").innerHTML = facts.knowledge_points.map((row) => `
    <div class="row"><span><b>${esc(row.kp)}</b> ${esc(row.name)} ${row.weak ? badge("danger", "薄弱") : ""}</span>
    <span class="muted">${esc(row.errors)}/${esc(row.attempts)} · ${esc(row.rate_pct)}%</span></div>`).join("");

  $("types").innerHTML = facts.types.map((row) => `
    <div class="row"><span>${esc(row.type)}题</span><span class="muted">${esc(row.errors)}/${esc(row.attempts)} · ${esc(row.rate_pct)}% ${row.gap ? badge("danger", "短板") : ""}</span></div>`).join("");

  const trend = facts.trend;
  $("trend").innerHTML = `
    <div class="row"><span>近 14 天</span><span class="muted">${esc(trend.recent_errors)}/${esc(trend.recent_attempts)} · ${esc(trend.recent_rate_pct)}%</span></div>
    <div class="row"><span>更早阶段</span><span class="muted">${esc(trend.earlier_errors)}/${esc(trend.earlier_attempts)} · ${esc(trend.earlier_rate_pct)}%</span></div>
    <div class="row"><span>差值</span><span class="muted">${esc(trend.delta_pp)} 个百分点 ${trend.regressed ? badge("danger", "抬升") : ""}</span></div>`;

  $("weaknesses").innerHTML = output.weaknesses.map((item) => `
    <div class="stack-item">
      <div class="row"><span><b>${esc(item.kp)}</b> ${badge("danger", item.severity)}</span><span class="muted">${esc(item.cause)}</span></div>
      <p>${esc(item.explanation)}</p>
      <p class="muted">证据：${esc(item.evidence.join("、"))}</p>
    </div>`).join("");

  $("plan-table").querySelector("tbody").innerHTML = output.plan.map((item) => `
    <tr><td>${esc(item.session_no)}</td><td>${esc(item.kp)}</td><td>${esc(item.focus)}</td>
    <td>${esc(item.drill)}</td><td>${esc(item.minutes)}</td></tr>`).join("");
  $("checkpoints").innerHTML = output.checkpoints.map((item) => `<div class="row"><span>${esc(item)}</span></div>`).join("");

  $("causes").innerHTML = output.causes.map((item) => `
    <div class="row"><span><b>${esc(item.cause_code)}</b> ${esc(item.description)}</span><span class="muted">${esc(item.share_note)}</span></div>`).join("");

  $("problems").innerHTML = facts.problems.map((item) => `
    <div class="row"><span>${badge(item.severity === "阻断" ? "danger" : "muted", item.code)} ${esc(item.detail)}</span><span class="muted">· ${esc(item.anchor)}</span></div>`).join("");

  $("trace").innerHTML = (plan.trace || []).map((item) => `
    <div class="trace-item"><b>第 ${esc(item.step)} 步</b> ${item.action === "tool" ? `查 ${esc(item.tool)}` : "收口"}
    ${item.ok ? badge("ok", "成功") : badge("danger", "失败")} · ${esc(item.reason || item.error || "")}</div>`).join("") || "无轨迹（单次诊断或旧版本）";

  const digests = record.digests;
  $("digests").innerHTML = `
    <dt>门禁</dt><dd>${gate.checks_count || 21} 项 / ${gate.passed ? "全部通过" : `失败 ${esc(gate.failed.join("、"))}`}</dd>
    <dt>input</dt><dd>${esc(digests.input_sha256)}</dd>
    <dt>facts</dt><dd>${esc(digests.facts_sha256)}</dd>
    <dt>原稿</dt><dd>${esc(digests.original_output_sha256 || "—")}</dd>
    <dt>当前稿</dt><dd>${esc(digests.model_output_sha256 || "—")}</dd>
    <dt>编辑终稿</dt><dd>${esc(digests.edited_output_sha256 || "—")}（${esc(digests.edit_count || 0)} 条）</dd>
    <dt>plan</dt><dd>${esc(digests.plan_sha256 || "—")}</dd>
    <dt>final</dt><dd>${esc(digests.final_sha256)}</dd>`;
}

async function load() {
  const response = await fetch(`/diagnoses/${encodeURIComponent(window.REVIEW_ID)}`);
  if (!response.ok) {
    showError(`加载失败：HTTP ${response.status}`);
    return;
  }
  record = await response.json();
  render();
}

async function confirmReview() {
  const response = await fetch(`/diagnoses/${encodeURIComponent(record.review_id)}/confirm`, { method: "POST" });
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    showError(`确认失败：${response.status} ${detail}`);
    return;
  }
  await load();
}

function exportCard() {
  const blob = new Blob([record.markdown], { type: "text/markdown;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `${record.review_id}.md`;
  link.click();
  URL.revokeObjectURL(link.href);
}

$("confirm-review").addEventListener("click", confirmReview);
$("export-card").addEventListener("click", exportCard);
load();
