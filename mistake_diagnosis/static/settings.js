const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

function showError(message) {
  const box = $("settings-error");
  box.textContent = message;
  box.classList.remove("hidden");
}

function clearError() {
  $("settings-error").classList.add("hidden");
}

function sourceLabel(source) {
  return ({
    database: "数据库",
    environment: "环境变量",
    mixed: "混合来源",
    unset: "未配置",
  })[source] || source || "未配置";
}

function render(data) {
  const settings = data.settings || data;
  const sources = settings.sources || {};
  $("base-url").value = settings.base_url || "";
  $("model").value = settings.model || "";
  $("db-path").textContent = data.database || "SQLite";
  $("settings-state").textContent = sourceLabel(settings.source);
  $("settings-state").classList.remove("muted");
  $("settings-view").innerHTML = `
    <dt>整体来源</dt><dd>${esc(sourceLabel(settings.source))}</dd>
    <dt>接口</dt><dd>${esc(settings.base_url || "未配置")} <span class="muted">(${esc(sourceLabel(sources.LLM_BASE_URL))})</span></dd>
    <dt>模型</dt><dd>${esc(settings.model || "未配置")} <span class="muted">(${esc(sourceLabel(sources.LLM_MODEL))})</span></dd>
    <dt>密钥</dt><dd>${esc(settings.key_masked || "未配置")} <span class="muted">(${esc(sourceLabel(sources.LLM_API_KEY))})</span></dd>
    <dt>保存值</dt><dd>${esc(settings.saved?.base_url || "—")} / ${esc(settings.saved?.model || "—")} / ${esc(settings.saved?.key_masked || "未保存")}</dd>
    <dt>更新时间</dt><dd>${esc(settings.updated_at || "—")}</dd>`;
}

async function load() {
  const response = await fetch("/api/settings");
  const data = await response.json();
  render(data);
}

async function save() {
  clearError();
  const payload = {
    base_url: $("base-url").value.trim(),
    model: $("model").value.trim(),
    api_key: $("api-key").value.trim() || null,
  };
  const response = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) {
    showError(`${response.status}：${typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)}`);
    return;
  }
  render(data);
  $("api-key").value = "";
  if (data.probe && data.probe.status === "ok") {
    $("probe-result").classList.remove("empty");
    $("probe-result").textContent = `验活成功：${data.probe.model}`;
  }
}

async function probe() {
  clearError();
  const response = await fetch("/api/settings/probe", { method: "POST" });
  const data = await response.json();
  if (!response.ok) {
    showError(`${response.status}：${typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)}`);
    return;
  }
  $("probe-result").classList.remove("empty");
  $("probe-result").textContent = `验活成功：${data.model}`;
}

async function clearKey() {
  clearError();
  const response = await fetch("/api/settings", { method: "DELETE" });
  const data = await response.json();
  if (!response.ok) {
    showError(`清除失败：HTTP ${response.status}`);
    return;
  }
  render(data.settings ? data : { settings: data });
}

$("save-settings").addEventListener("click", save);
$("probe").addEventListener("click", probe);
$("clear-settings").addEventListener("click", clearKey);
load();
