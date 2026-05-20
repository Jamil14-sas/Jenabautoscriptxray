const state = {
  accounts: [],
  status: null,
  activity: [],
  backups: [],
  csrfToken: "",
  currentLinks: [],
  currentAccount: null,
  filters: { query: "", protocol: "all", status: "all" },
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

async function api(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(state.csrfToken ? { "X-CSRF-Token": state.csrfToken } : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(`./api/${path}`, {
    credentials: "same-origin",
    headers,
    ...options,
  });

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Request failed with ${response.status}`);
  }
  return payload;
}

function show(view) {
  $("#loginView").hidden = view !== "login";
  $("#passwordChangeView").hidden = view !== "passwordChange";
  $("#dashboardView").hidden = view !== "dashboard";
}

function setMessage(message, type = "") {
  const node = $("#formMessage");
  node.textContent = message;
  node.className = type ? `message-${type}` : "";
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size >= 10 || unit === 0 ? size.toFixed(0) : size.toFixed(1)} ${units[unit]}`;
}

function formatUptime(seconds) {
  let remaining = Number(seconds || 0);
  const days = Math.floor(remaining / 86400);
  remaining %= 86400;
  const hours = Math.floor(remaining / 3600);
  remaining %= 3600;
  const minutes = Math.floor(remaining / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function serviceState(value) {
  const normalized = String(value || "unknown").toLowerCase();
  if (["active", "running", "online"].includes(normalized)) return "active";
  if (["inactive", "failed", "offline", "dead"].includes(normalized)) return normalized === "inactive" ? "inactive" : "failed";
  return "unknown";
}

function setServiceStatus(selector, value) {
  const node = $(selector);
  node.textContent = value || "-";
  node.dataset.state = serviceState(value);
}

function setBar(selector, percent) {
  const value = Math.max(0, Math.min(100, Number(percent || 0)));
  $(selector).style.width = `${value}%`;
}

function renderCounts(counts = {}) {
  const node = $("#countsText");
  node.replaceChildren();
  [
    ["VLESS", counts.vless || 0],
    ["VMess", counts.vmess || 0],
    ["Trojan", counts.trojan || 0],
    ["SS", counts.ssws || 0],
  ].forEach(([label, count]) => {
    const chip = document.createElement("span");
    chip.className = "count-chip";
    chip.textContent = `${label} ${count}`;
    node.appendChild(chip);
  });
}

function renderStatus() {
  const status = state.status || {};
  const counts = status.counts || {};
  const metrics = status.metrics || {};
  const domain = status.domain || "-";
  const memory = metrics.memory || {};
  const disk = metrics.disk || {};
  const network = metrics.network || {};

  $("#domainText").textContent = domain;
  $("#domainMirror").textContent = domain;
  $("#sidebarDomain").textContent = domain;
  $("#totalUsers").textContent = status.totalUsers ?? "0";
  $("#onlineUsers").textContent = metrics.activeConnections ?? "0";
  $("#soonExpiring").textContent = status.soonExpiring ?? "0";
  $("#serverTime").textContent = status.serverTime || "-";
  $("#cpuPercent").textContent = `${metrics.cpu?.percent ?? 0}%`;
  $("#memoryPercent").textContent = `${memory.percent ?? 0}%`;
  $("#diskPercent").textContent = `${disk.percent ?? 0}%`;
  $("#memoryText").textContent = `${formatBytes(memory.used)} / ${formatBytes(memory.total)}`;
  $("#diskText").textContent = `${formatBytes(disk.used)} / ${formatBytes(disk.total)}`;
  $("#uptimeText").textContent = formatUptime(metrics.uptime);
  $("#networkText").textContent = `${formatBytes(network.rxRate)}/s in | ${formatBytes(network.txRate)}/s out`;
  setBar("#cpuBar", metrics.cpu?.percent);
  setBar("#memoryBar", memory.percent);
  setBar("#diskBar", disk.percent);
  setServiceStatus("#xrayStatus", status.services?.xray);
  setServiceStatus("#nginxStatus", status.services?.nginx);
  renderCounts(counts);
}

function setCurrentLinks(links = [], account = null) {
  state.currentLinks = links;
  state.currentAccount = account;
}

function renderLinks(links = [], account = null) {
  setCurrentLinks(links, account);
  const list = $("#resultLinks");
  const empty = $("#resultEmpty");
  const template = $("#linkTemplate");
  list.replaceChildren();
  empty.hidden = links.length > 0;

  links.forEach((link) => {
    const fragment = template.content.cloneNode(true);
    fragment.querySelector(".link-name").textContent = link.name;
    fragment.querySelector("code").textContent = link.value;
    fragment.querySelector(".copy-button").addEventListener("click", async (event) => {
      await navigator.clipboard.writeText(link.value);
      event.currentTarget.textContent = "Copied";
      setTimeout(() => {
        event.currentTarget.textContent = "Copy";
      }, 1200);
    });
    fragment.querySelector(".qr-button").addEventListener("click", () => showQr(link));
    list.appendChild(fragment);
  });
}

function filteredAccounts() {
  const query = state.filters.query.toLowerCase();
  return state.accounts.filter((account) => {
    if (query && !account.username.toLowerCase().includes(query)) return false;
    if (state.filters.protocol !== "all" && account.protocol !== state.filters.protocol) return false;
    if (state.filters.status === "active" && (account.expired || account.expiresSoon)) return false;
    if (state.filters.status === "soon" && !account.expiresSoon) return false;
    if (state.filters.status === "expired" && !account.expired) return false;
    return true;
  });
}

function expiryLabel(account) {
  if (account.expired) return "Expired";
  if (account.expiresSoon) return `${account.daysLeft}d left`;
  if (account.daysLeft === null || account.daysLeft === undefined) return "Active";
  return `${account.daysLeft}d left`;
}

function renderAccounts() {
  const body = $("#accountsBody");
  const accounts = filteredAccounts();
  body.replaceChildren();

  if (!accounts.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    cell.className = "empty-table";
    cell.textContent = state.accounts.length ? "No accounts match the filters." : "No accounts yet.";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }

  accounts.forEach((account) => {
    const row = document.createElement("tr");
    const protocol = document.createElement("td");
    const username = document.createElement("td");
    const expires = document.createElement("td");
    const status = document.createElement("td");
    const actions = document.createElement("td");
    const protocolBadge = document.createElement("span");
    const pill = document.createElement("span");
    const actionWrap = document.createElement("div");
    const linksButton = document.createElement("button");
    const renewButton = document.createElement("button");
    const deleteButton = document.createElement("button");

    protocolBadge.className = `protocol-badge protocol-${account.protocol}`;
    protocolBadge.textContent = account.protocolLabel;
    protocol.appendChild(protocolBadge);
    username.textContent = account.username;
    expires.textContent = account.expires || "-";
    pill.className = `status-pill${account.expired ? " expired" : account.expiresSoon ? " soon" : ""}`;
    pill.textContent = expiryLabel(account);
    status.appendChild(pill);

    linksButton.type = "button";
    linksButton.className = "ghost-button compact";
    linksButton.textContent = "Links";
    linksButton.addEventListener("click", () => renderLinks(account.links, account));

    renewButton.type = "button";
    renewButton.className = "compact";
    renewButton.textContent = "Renew";
    renewButton.addEventListener("click", () => openRenewModal(account));

    deleteButton.type = "button";
    deleteButton.className = "danger-button compact";
    deleteButton.textContent = "Delete";
    deleteButton.addEventListener("click", () => openDeleteModal(account));

    actionWrap.className = "row-actions";
    actionWrap.append(linksButton, renewButton, deleteButton);
    actions.appendChild(actionWrap);
    row.append(protocol, username, expires, status, actions);
    body.appendChild(row);
  });
}

function renderActivity() {
  const node = $("#activityList");
  node.replaceChildren();
  if (!state.activity.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state small";
    empty.textContent = "No activity yet.";
    node.appendChild(empty);
    return;
  }
  state.activity.forEach((entry) => {
    const item = document.createElement("article");
    item.className = "activity-item";
    const time = document.createElement("span");
    const kind = document.createElement("strong");
    const message = document.createElement("p");
    time.textContent = entry.time || "-";
    kind.textContent = entry.kind || "event";
    message.textContent = entry.message || "";
    item.append(time, kind, message);
    node.appendChild(item);
  });
}

function renderBackups() {
  const node = $("#backupList");
  node.replaceChildren();
  if (!state.backups.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state small";
    empty.textContent = "No backups yet.";
    node.appendChild(empty);
    return;
  }
  state.backups.forEach((backup) => {
    const item = document.createElement("article");
    item.className = "backup-item";
    const meta = document.createElement("div");
    const restore = document.createElement("button");
    const name = document.createElement("strong");
    const details = document.createElement("span");
    name.textContent = backup.name || "-";
    details.textContent = `${backup.createdAt || "-"} / ${formatBytes(backup.size)}`;
    meta.append(name, details);
    restore.type = "button";
    restore.className = "ghost-button compact";
    restore.textContent = "Restore";
    restore.addEventListener("click", () => openRestoreModal(backup));
    item.append(meta, restore);
    node.appendChild(item);
  });
}

async function loadDashboard() {
  const [statusPayload, accountPayload, activityPayload, backupPayload] = await Promise.all([
    api("status"),
    api("accounts"),
    api("activity?limit=80"),
    api("backups"),
  ]);
  state.status = statusPayload;
  state.accounts = accountPayload.accounts || [];
  state.activity = activityPayload.activity || [];
  state.backups = backupPayload.backups || statusPayload.backups || [];
  renderStatus();
  renderAccounts();
  renderActivity();
  renderBackups();
}

async function createAccount(event) {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button[type='submit']");
  button.disabled = true;
  setMessage("Creating account...");

  try {
    const payload = {
      protocol: $("#protocol").value,
      username: $("#username").value.trim(),
      days: Number($("#days").value),
    };
    const result = await api("accounts", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    renderLinks(result.account.links || [], result.account);
    setMessage(`Created ${result.account.username}`, "ok");
    $("#username").value = "";
    await loadDashboard();
  } catch (error) {
    setMessage(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function openModal(title, bodyNode, actions = []) {
  $("#modalTitle").textContent = title;
  $("#modalBody").replaceChildren(bodyNode);
  const actionNode = $("#modalActions");
  actionNode.replaceChildren();
  actions.forEach((action) => actionNode.appendChild(action));
  $("#modalBackdrop").hidden = false;
}

function closeModal() {
  $("#modalBackdrop").hidden = true;
}

function modalButton(label, className, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

function safeSvgNode(svgText) {
  const documentParser = new DOMParser();
  const parsed = documentParser.parseFromString(String(svgText || ""), "image/svg+xml");
  if (parsed.querySelector("parsererror") || parsed.documentElement.nodeName.toLowerCase() !== "svg") {
    throw new Error("Invalid QR image");
  }
  parsed.querySelectorAll("script, foreignObject, iframe, object, embed").forEach((node) => node.remove());
  parsed.querySelectorAll("*").forEach((node) => {
    Array.from(node.attributes).forEach((attribute) => {
      const name = attribute.name.toLowerCase();
      const value = attribute.value.trim().toLowerCase();
      if (name.startsWith("on") || ((name === "href" || name === "xlink:href") && value.startsWith("javascript:"))) {
        node.removeAttribute(attribute.name);
      }
    });
  });
  return document.importNode(parsed.documentElement, true);
}

function openRenewModal(account) {
  const body = document.createElement("div");
  body.className = "modal-stack";
  const summary = document.createElement("p");
  const protocol = document.createElement("strong");
  protocol.textContent = account.protocolLabel;
  summary.append(protocol, document.createTextNode(` / ${account.username}`));
  const expiry = document.createElement("p");
  expiry.textContent = `Current expiry: ${account.expires || "-"}`;
  const label = document.createElement("label");
  label.textContent = "Add Days";
  const input = document.createElement("input");
  input.type = "number";
  input.min = "1";
  input.max = "3650";
  input.value = "30";
  label.appendChild(input);
  body.append(summary, expiry, label);

  const cancel = modalButton("Cancel", "ghost-button", closeModal);
  const confirm = modalButton("Renew", "", async () => {
    confirm.disabled = true;
    try {
      const result = await api("accounts/renew", {
        method: "POST",
        body: JSON.stringify({ protocol: account.protocol, username: account.username, days: Number(input.value) }),
      });
      renderLinks(result.account.links || [], account);
      closeModal();
      await loadDashboard();
    } catch (error) {
      alert(error.message);
    } finally {
      confirm.disabled = false;
    }
  });
  openModal("Renew Account", body, [cancel, confirm]);
  input.focus();
}

function openDeleteModal(account) {
  const body = document.createElement("div");
  body.className = "modal-stack";
  const summary = document.createElement("p");
  const protocol = document.createElement("strong");
  const username = document.createElement("strong");
  protocol.textContent = account.protocolLabel;
  username.textContent = account.username;
  summary.append("Delete ", protocol, " user ", username, "?");
  const details = document.createElement("p");
  details.textContent = "This removes the user from Xray and the account database.";
  body.append(summary, details);
  const cancel = modalButton("Cancel", "ghost-button", closeModal);
  const confirm = modalButton("Delete", "danger-button", async () => {
    confirm.disabled = true;
    try {
      await api(`accounts?protocol=${encodeURIComponent(account.protocol)}&username=${encodeURIComponent(account.username)}`, { method: "DELETE" });
      renderLinks([]);
      closeModal();
      await loadDashboard();
    } catch (error) {
      alert(error.message);
    } finally {
      confirm.disabled = false;
    }
  });
  openModal("Delete Account", body, [cancel, confirm]);
}

async function showQr(link) {
  const body = document.createElement("div");
  body.className = "modal-stack qr-stack";
  const loading = document.createElement("div");
  loading.className = "qr-box loading";
  loading.textContent = "Loading QR...";
  body.appendChild(loading);
  openModal(link.name, body, [modalButton("Close", "ghost-button", closeModal)]);
  try {
    const result = await api("qr", { method: "POST", body: JSON.stringify({ value: link.value }) });
    body.replaceChildren();
    const box = document.createElement("div");
    box.className = "qr-box";
    box.replaceChildren(safeSvgNode(result.svg));
    const code = document.createElement("code");
    code.textContent = link.value;
    body.append(box, code);
  } catch (error) {
    body.replaceChildren();
    const message = document.createElement("p");
    message.className = "error-text";
    message.textContent = error.message;
    body.appendChild(message);
  }
}

function openRestoreModal(backup) {
  const body = document.createElement("div");
  body.className = "modal-stack";
  const summary = document.createElement("p");
  const name = document.createElement("strong");
  name.textContent = backup.name;
  summary.append("Restore backup ", name, "?");
  const details = document.createElement("p");
  details.textContent = "The current config is backed up before restore.";
  body.append(summary, details);
  const cancel = modalButton("Cancel", "ghost-button", closeModal);
  const confirm = modalButton("Restore", "danger-button", async () => {
    confirm.disabled = true;
    try {
      await api("backups", { method: "POST", body: JSON.stringify({ action: "restore", name: backup.name }) });
      closeModal();
      await loadDashboard();
    } catch (error) {
      alert(error.message);
    } finally {
      confirm.disabled = false;
    }
  });
  openModal("Restore Backup", body, [cancel, confirm]);
}

async function createBackup() {
  const button = $("#createBackupButton");
  button.disabled = true;
  try {
    await api("backups", { method: "POST", body: JSON.stringify({ action: "create" }) });
    await loadDashboard();
  } catch (error) {
    alert(error.message);
  } finally {
    button.disabled = false;
  }
}

function linksText() {
  return state.currentLinks.map((link) => `${link.name}\n${link.value}`).join("\n\n");
}

async function copyAllLinks() {
  if (!state.currentLinks.length) return;
  await navigator.clipboard.writeText(linksText());
  const button = $("#copyAllButton");
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = "Copy All"; }, 1200);
}

function downloadLinks() {
  if (!state.currentLinks.length) return;
  const name = state.currentAccount?.username || "vpn-links";
  const blob = new Blob([linksText() + "\n"], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${name}-links.txt`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

async function login(event) {
  event.preventDefault();
  $("#loginError").textContent = "";
  try {
    const result = await api("login", {
      method: "POST",
      body: JSON.stringify({ username: $("#loginUsername").value, password: $("#loginPassword").value, totp: $("#loginTotp").value }),
    });
    state.csrfToken = result.csrfToken || "";
    if (result.mustChangePassword) {
      $("#currentPassword").value = $("#loginPassword").value;
      show("passwordChange");
      return;
    }
    show("dashboard");
    await loadDashboard();
  } catch (error) {
    $("#loginError").textContent = error.message;
  }
}

async function changePassword(event) {
  event.preventDefault();
  const error = $("#passwordChangeError");
  const currentPassword = $("#currentPassword").value;
  const newPassword = $("#newPassword").value;
  const confirmPassword = $("#confirmPassword").value;
  error.textContent = "";
  if (newPassword !== confirmPassword) {
    error.textContent = "New passwords do not match";
    return;
  }
  const button = event.currentTarget.querySelector("button[type='submit']");
  button.disabled = true;
  try {
    await api("password", {
      method: "POST",
      body: JSON.stringify({ currentPassword, newPassword }),
    });
    state.csrfToken = "";
    $("#loginPassword").value = "";
    $("#currentPassword").value = "";
    $("#newPassword").value = "";
    $("#confirmPassword").value = "";
    error.className = "message-ok";
    error.textContent = "Password changed. Sign in again with the new password.";
    setTimeout(() => show("login"), 1600);
  } catch (err) {
    error.className = "error-text";
    error.textContent = err.message;
  } finally {
    button.disabled = false;
  }
}

async function logout() {
  await api("logout", { method: "POST", body: "{}" }).catch(() => {});
  state.csrfToken = "";
  show("login");
}

function setSidebar(open) {
  $("#sidebar").classList.toggle("open", open);
  $("#sidebarOverlay").hidden = !open;
}

function bindEvents() {
  $("#loginForm").addEventListener("submit", login);
  $("#passwordChangeForm").addEventListener("submit", changePassword);
  $("#createForm").addEventListener("submit", createAccount);
  $("#refreshButton").addEventListener("click", () => loadDashboard().catch((error) => alert(error.message)));
  $("#logoutButton").addEventListener("click", logout);
  $("#clearResultButton").addEventListener("click", () => renderLinks([]));
  $("#copyAllButton").addEventListener("click", copyAllLinks);
  $("#downloadLinksButton").addEventListener("click", downloadLinks);
  $("#createBackupButton").addEventListener("click", createBackup);
  $("#refreshActivityButton").addEventListener("click", () => loadDashboard().catch((error) => alert(error.message)));
  $("#modalCloseButton").addEventListener("click", closeModal);
  $("#modalBackdrop").addEventListener("click", (event) => { if (event.target.id === "modalBackdrop") closeModal(); });
  $("#menuButton").addEventListener("click", () => setSidebar(true));
  $("#sidebarOverlay").addEventListener("click", () => setSidebar(false));
  $$(".side-link").forEach((link) => link.addEventListener("click", () => setSidebar(false)));
  $("#accountSearch").addEventListener("input", (event) => { state.filters.query = event.target.value.trim(); renderAccounts(); });
  $("#protocolFilter").addEventListener("change", (event) => { state.filters.protocol = event.target.value; renderAccounts(); });
  $("#statusFilter").addEventListener("change", (event) => { state.filters.status = event.target.value; renderAccounts(); });
}

async function boot() {
  bindEvents();
  const session = await api("session").catch(() => ({ authenticated: false }));
  state.csrfToken = session.csrfToken || "";
  $("#adminName").textContent = session.username || "admin";
  if (!session.authenticated) {
    show("login");
    return;
  }
  if (session.mustChangePassword) {
    show("passwordChange");
    return;
  }
  show("dashboard");
  await loadDashboard();
}

boot().catch((error) => {
  show("login");
  $("#loginError").textContent = error.message;
});
