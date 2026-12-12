const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

function showError(message) {
  const box = $("error");
  box.textContent = message;
  box.classList.remove("hidden");
}

function clearError() {
  $("error").classList.add("hidden");
}

function renderResult(data) {
  $("result-badge").textContent = data.status || "model_validated";
  $("result-badge").classList.remove("muted");
  const facts = data.facts || {};
  const counts = facts.counts || {};
  $("review-result").classList.remove("empty");
  $("review-result").innerHTML = `
    <div class="result-line"><b>复核编号</b><span>${esc(data.review_id)}</span></div>
    <div class="result-line"><b>作答</b><span>${esc(counts.records)} 次，错 ${esc(counts.wrong)} 题</span></div>
    <div class="result-line"><b>错误率</b><span>${esc(counts.error_rate_pct)}%</span></div>
    <div class="result-line"><b>阻断问题</b><span>${esc(counts.blocking)} 条</span></div>
    <div class="inline"><a class="button primary" href="/reviews/${encodeURIComponent(data.review_id)}">打开诊断稿</a></div>`;
  const plan = data.agent_plan || {};
  $("plan-summary").innerHTML = plan.tool_calls
    ? `<p class="muted">证据 ${esc(plan.step_count)} 步 / 工具 ${esc(plan.tool_calls)} 次：${esc((plan.tools || []).join(" → "))}</p>`
    : "";
}

async function runAgent() {
  clearError();
  let payload;
  try {
    payload = JSON.parse($("case-json").value);
  } catch (error) {
    showError(`JSON 解析失败：${error.message}`);
    return;
  }
  const button = $("run-agent");
  button.disabled = true;
  button.textContent = "模型查证据中…";
  try {
    const response = await fetch("/agent/diagnoses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail;
      const message = typeof detail === "string" ? detail : JSON.stringify(detail);
      showError(`${response.status}：${message}`);
      return;
    }
    renderResult(data);
    await loadList();
  } catch (error) {
    showError(`请求失败：${error.message}`);
  } finally {
    button.disabled = false;
    button.textContent = "查证据并生成诊断";
  }
}

async function loadSample() {
  clearError();
  const response = await fetch("/sample");
  $("case-json").value = JSON.stringify(await response.json(), null, 2);
}

async function loadList() {
  const response = await fetch("/diagnoses");
  const data = await response.json();
  const list = $("review-list");
  if (!data.reviews.length) {
    list.textContent = "暂无诊断记录。";
    return;
  }
  list.innerHTML = data.reviews.slice(0, 20).map((item) => `
    <a class="row" href="/reviews/${encodeURIComponent(item.review_id)}">
      <span><b>${esc(item.review_id)}</b> · 作答 ${esc(item.total)} 次 · 阻断 ${esc(item.blocking)}</span>
      <span class="muted">v${esc(item.version)} ${esc(item.status)} ${esc(item.updated_at)}</span>
    </a>`).join("");
}

$("load-sample").addEventListener("click", loadSample);
$("run-agent").addEventListener("click", runAgent);
loadSample();
loadList();
