// Shared by every signed-in page: local times, toasts, live updates and SOS banners.
const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
const currentUserId = Number(document.body.dataset.userId);

// Small DOM helper. Text is always inserted as text, never as HTML.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "onclick") node.onclick = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function ago(iso) {
  if (!iso) return "never";
  const seconds = Math.max(0, (Date.now() - new Date(iso)) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

function showLocalTimes() {
  document.querySelectorAll("time[datetime]").forEach((node) => {
    const date = new Date(node.dateTime);
    node.textContent = "ago" in node.dataset ? ago(node.dateTime)
      : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    node.title = date.toLocaleString();
  });
}
showLocalTimes();
setInterval(showLocalTimes, 30000);

let toastTimer;
function toast(message, isError = false) {
  const node = document.getElementById("toast");
  node.textContent = message;
  node.className = isError ? "error" : "";
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (node.hidden = true), 4000);
}

async function post(url, body = {}) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = new Error((await response.json().catch(() => ({}))).error || "Something went wrong.");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

// Confirmation for forms such as <form data-confirm="Remove this device?">
document.addEventListener("submit", (event) => {
  const question = event.target.dataset.confirm;
  if (question && !confirm(question)) event.preventDefault();
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const source = document.getElementById(button.dataset.copy);
  try {
    await navigator.clipboard.writeText(source.textContent.trim());
    toast("Copied.");
  } catch {
    toast("Could not copy. Select the text and copy it yourself.", true);
  }
});

// Devices and open SOS events. Fetched again whenever the server says something changed.
let state = { devices: [], sos: [] };
const stateListeners = [];
let refreshTimer = null;

async function refresh() {
  try {
    const response = await fetch("/api/state");
    if (response.status === 401) {
      location.href = "/login";
      return;
    }
    if (!response.ok) return;
    state = await response.json();
    renderBanners();
    stateListeners.forEach((listener) => listener(state));
  } catch {
    // Offline: the next poll or reconnect tries again.
  }
}

function refreshSoon() {
  if (refreshTimer) return;
  refreshTimer = setTimeout(() => { refreshTimer = null; refresh(); }, 400);
}

async function sosAction(event, action, message) {
  try {
    await post(`/api/sos/${event.sos_id}/${action}`);
    toast(message);
  } catch (error) {
    toast(error.message, true);
  }
  refresh();
}

function bannerText(event) {
  if (event.status === "acknowledged") return `${event.acknowledged_by} is on the way`;
  if (event.latitude === null) return `Started ${ago(event.started_at)}. No location yet.`;
  return `Started ${ago(event.started_at)}`;
}

function banner(event) {
  const buttons = el("div", { class: "row" });
  if (event.latitude !== null) {
    buttons.append(el("a", { class: "btn", href: `/dashboard#sos-${event.sos_id}` }, "Show on map"));
  }
  if (event.status !== "acknowledged") {
    const answer = () => sosAction(event, "acknowledge", "They can see you are on the way.");
    buttons.append(el("button", { class: "btn", onclick: answer }, "I'm on my way"));
  }
  const resolve = () => {
    if (confirm(`Is ${event.name} safe? This ends the SOS.`)) sosAction(event, "resolve", "SOS resolved.");
  };
  buttons.append(el("button", { class: "btn", onclick: resolve }, "Resolve"));

  return el("div", { class: `sos-banner ${event.status}`, role: "alert" },
    el("div", {},
      el("strong", {}, `${event.name} needs help`),
      el("div", { class: "small" }, bannerText(event))),
    buttons);
}

function renderBanners() {
  const others = state.sos.filter((event) => event.user_id !== currentUserId);
  document.getElementById("sos-banners").replaceChildren(...others.map(banner));
}

const socket = window.io ? io() : { on() {} };
["connect", "devices_changed", "sos_location", "sos_acknowledged", "sos_resolved"].forEach((name) => socket.on(name, refreshSoon));
socket.on("sos_alert", (event) => {
  if (event.user_id !== currentUserId && navigator.vibrate) navigator.vibrate([500, 250, 500, 250, 1000]);
  refresh();
});
refresh();
setInterval(refresh, 60000); // safety net if the live connection drops
