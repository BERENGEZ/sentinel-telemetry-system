const map = L.map("map", { zoomControl: false }).setView([20, 0], 2);
L.control.zoom({ position: "bottomright" }).addTo(map);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

const layer = L.layerGroup().addTo(map);
let markers = {};
let selected = null;
let view = "mine";
let framed = false; // move the map automatically only once, never while someone is looking at it

const cards = document.getElementById("cards");
const statusText = { online: "Online", offline: "Offline", waiting: "Not set up", lost: "Lost" };

// The map runs underneath the panels, so centre on the part that stays visible.
function covered() {
  const list = document.querySelector(".map-list").getBoundingClientRect();
  const top = document.getElementById("sos-banners").getBoundingClientRect().bottom;
  if (matchMedia("(max-width: 760px)").matches) {
    return { left: 0, top, bottom: innerHeight - list.top };
  }
  return { left: list.right, top, bottom: 0 };
}

function goTo(latLng, zoom, animate = true) {
  const { left, top, bottom } = covered();
  const target = map.unproject(map.project(latLng, zoom).add([-left / 2, (bottom - top) / 2]), zoom);
  if (animate) map.flyTo(target, zoom, { duration: 0.8 });
  else map.setView(target, zoom);
}

function inView(device) {
  if (view === "all") return true;
  return view === "mine" ? device.mine : device.circle;
}

function pin(kind) {
  const size = kind === "sos" ? 26 : 18;
  return L.divIcon({ className: "", html: `<div class="pin ${kind}"></div>`, iconSize: [size, size] });
}

function lostForm(device) {
  return el("form", { method: "post", action: `/devices/${encodeURIComponent(device.id)}/lost` },
    el("input", { type: "hidden", name: "csrf_token", value: csrfToken }),
    el("input", { type: "hidden", name: "lost", value: device.lost ? "0" : "1" }),
    el("input", { type: "hidden", name: "from", value: "map" }),
    el("button", { class: "btn" }, device.lost ? "Mark as found" : "Mark as lost"));
}

function devicePopup(device) {
  const box = el("div", { style: "display:contents" },
    el("strong", {}, device.name),
    el("span", { class: "muted" }, device.mine ? "Your device" : device.owner),
    el("span", {}, `Position from ${ago(device.located_at)}`));
  if (device.battery !== null) box.append(el("span", {}, `Battery ${device.battery}%`));
  box.append(lostForm(device));
  return box;
}

function sosPopup(event) {
  const directions = `https://www.google.com/maps/dir/?api=1&destination=${event.latitude},${event.longitude}`;
  return el("div", { style: "display:contents" },
    el("strong", {}, `SOS: ${event.name}`),
    el("a", { href: directions, target: "_blank", rel: "noopener" }, "Get directions"));
}

function select(id) {
  selected = id;
  const marker = markers[id];
  if (marker) {
    goTo(marker.getLatLng(), Math.max(map.getZoom(), 15));
    marker.openPopup();
  } else {
    toast("This device has not sent a position yet.", true);
  }
  renderCards();
}

function emptyList() {
  if (view === "circle") {
    return el("div", { class: "empty" }, el("p", {}, "Nobody else in your circle has added a device yet."));
  }
  return el("div", { class: "empty" },
    el("p", {}, "No devices yet."),
    el("a", { class: "btn primary", href: "/enroll" }, "Add a device"));
}

function card(device) {
  const status = device.lost ? "lost" : device.status;
  const seen = `seen ${ago(device.last_seen)}`;
  const details = el("div", { class: "row between small muted" },
    el("span", {}, device.mine ? `Last ${seen}` : `${device.owner}, ${seen}`));
  if (device.battery !== null) {
    details.append(el("span", { class: device.battery <= 15 ? "low" : "" }, `Battery ${device.battery}%`));
  }
  return el("button", { class: "device", "aria-pressed": selected === device.id, onclick: () => select(device.id) },
    el("div", { class: "row between" },
      el("span", { class: "name" }, device.name),
      el("span", { class: `pill ${status}` }, statusText[status])),
    details);
}

function renderCards() {
  const visible = state.devices.filter(inView);
  cards.replaceChildren(...(visible.length ? visible.map(card) : [emptyList()]));
}

function renderMap() {
  const reopen = selected && markers[selected]?.isPopupOpen() ? selected : null;
  layer.clearLayers();
  markers = {};
  const points = [];

  state.devices.filter((device) => inView(device) && device.latitude !== null).forEach((device) => {
    const at = [device.latitude, device.longitude];
    if (device.trail.length > 1) {
      L.polyline(device.trail, { color: device.lost ? "#fbbf24" : "#818cf8", weight: 3, opacity: 0.6, dashArray: "5 9" }).addTo(layer);
    }
    markers[device.id] = L.marker(at, { icon: pin(device.lost ? "lost" : device.status), title: device.name })
      .bindPopup(() => devicePopup(device), { autoPan: false }).addTo(layer);
    points.push(at);
  });

  // An open SOS is always shown, whichever list is selected.
  state.sos.filter((event) => event.latitude !== null).forEach((event) => {
    const at = [event.latitude, event.longitude];
    markers[`sos-${event.sos_id}`] = L.marker(at, { icon: pin("sos"), zIndexOffset: 1000, title: `SOS: ${event.name}` })
      .bindPopup(() => sosPopup(event), { autoPan: false }).addTo(layer);
    points.push(at);
  });

  if (reopen) markers[reopen]?.openPopup();
  if (!framed && points.length && !showSosFromLink()) {
    const { left, top, bottom } = covered();
    map.fitBounds(points, { paddingTopLeft: [left + 50, top + 50], paddingBottomRight: [50, bottom + 50], maxZoom: 15 });
  }
  if (points.length) framed = true;
}

function showSosFromLink() {
  const id = location.hash.slice(1);
  if (!id.startsWith("sos-") || !markers[id]) return false;
  framed = true;
  goTo(markers[id].getLatLng(), 16, false);
  markers[id].openPopup();
  return true;
}

function render() {
  renderCards(); // first, because the map measures the list
  renderMap();
}

document.querySelectorAll(".tabs button").forEach((button) => {
  button.onclick = () => {
    view = button.dataset.view;
    framed = false;
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    render();
  };
});
window.addEventListener("hashchange", showSosFromLink);
document.getElementById("sos-banners").addEventListener("click", (event) => {
  if (event.target.matches("a")) setTimeout(showSosFromLink); // works for the same link twice
});
new ResizeObserver(() => map.invalidateSize()).observe(document.getElementById("map"));
stateListeners.push(render);
