import { createAuth } from "./auth.js";
import { openDetail } from "./detail.js";
import { clock, h } from "./util.js";
import { recordView, stateOf, tilesView } from "./views.js";

const POLL_MS = 30_000;
const $ = (id) => document.getElementById(id);

let auth;
let state = null;
let skew = 0; // サーバーと手元の時計のずれ
let view = localStorage.getItem("heartbeat.view") === "record" ? "record" : "tiles";
let detail = null;
let pressing = false; // 押している途中で描き直すと、クリックが届かなくなる

const now = () => Date.now() + skew;

async function api(path, options = {}, retried = false) {
  const token = await auth.token({ force: retried });
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
  });
  if (response.status === 401 && auth.enabled && !retried) return api(path, options, true);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.message ?? `サーバーがエラーを返しました（${response.status}）`);
  return body;
}

function notice(text) {
  $("notice").hidden = !text;
  $("notice").textContent = text ?? "";
}

function showCounts(devices) {
  const count = Object.groupBy(devices, stateOf);
  const items = [
    ["down", "応答なし", "alarm"],
    ["warn", "値の警告", "warn"],
    ["up", "応答中", ""],
    ["paused", "停止中", ""],
    ["pending", "未接続", ""],
  ].filter(([key]) => count[key] || key === "up" || key === "down");
  $("counts").replaceChildren(...items.map(([key, label, look]) => h("li", { class: count[key] && look }, h("b", null, count[key]?.length ?? 0), label)));
  const down = count.down?.length;
  document.title = down ? `${down}台が応答なし` : "heartbeat-monitoring";
}

function matching(devices) {
  const words = $("filter").value.trim().toLowerCase().split(/\s+/);
  return devices.filter((d) => words.every((word) => `${d.name} ${d.device_id} ${d.place}`.toLowerCase().includes(word)));
}

function render() {
  if (!state || pressing) return;
  const { devices, events } = state;
  showCounts(devices);
  $("tools").hidden = !devices.length;
  for (const button of document.querySelectorAll("[data-view]")) button.setAttribute("aria-pressed", button.dataset.view === view);

  const main = $("main");
  const focused = main.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  const shown = matching(devices);
  if (!devices.length) {
    main.replaceChildren(h("p", { class: "empty" }, "デバイスがまだありません。次のコマンドで1台目を登録してください。", h("br"), h("code", null, "./scripts/device.sh add my-device-01 --interval 3600")));
  } else if (!shown.length) {
    main.replaceChildren(h("p", { class: "empty" }, "当てはまるデバイスがありません。別の言葉で絞り込んでください。"));
  } else if (view === "record") {
    const record = recordView({ devices: shown, events, now: now() }, open);
    main.replaceChildren(record.view);
    record.draw();
  } else {
    main.replaceChildren(...tilesView({ devices: shown, events, now: now() }, open));
  }
  if (focused) main.querySelector(`[data-id="${CSS.escape(focused)}"]`)?.focus();
}

function open(id) {
  const device = state.devices.find((d) => d.device_id === id);
  const update = openDetail($("detail"), device, now(), {
    load: (deviceId) => api(`/devices/${encodeURIComponent(deviceId)}/events`),
    async save(deviceId, body) {
      const reply = await api(`/devices/${encodeURIComponent(deviceId)}`, { method: "PATCH", body: JSON.stringify(body) });
      state.devices = state.devices.map((d) => (d.device_id === deviceId ? reply.device : d));
      render();
      return { ...reply, now: now() };
    },
    closed() {
      detail = null;
      document.querySelector(`main [data-id="${CSS.escape(id)}"]`)?.focus();
    },
  });
  detail = { id, update };
}

async function poll() {
  try {
    const next = await api("/state");
    skew = next.now - Date.now();
    state = next;
    notice(null);
  } catch (error) {
    // 監視画面では、古い表示を最新と思わせないことが大切なので、更新できていないことを必ず出す。
    notice(state ? `最新の状態を取得できません。表示は${clock(state.now)}のものです。自動で再接続します。（${error.message}）` : `状態を取得できません。自動で再接続します。（${error.message}）`);
  }
  render();
  const current = detail && state?.devices.find((d) => d.device_id === detail.id);
  if (current) detail.update(current, now());
}

async function start() {
  const config = await (await fetch("config.json", { cache: "no-store" })).json();
  auth = createAuth(config.auth);
  if (auth.enabled) {
    await auth.start();
    $("logout").hidden = false;
    $("logout").onclick = auth.logout;
  }
  for (const button of document.querySelectorAll("[data-view]")) {
    button.onclick = () => {
      view = button.dataset.view;
      localStorage.setItem("heartbeat.view", view);
      render();
    };
  }
  $("filter").oninput = render;
  addEventListener("pointerdown", () => (pressing = true));
  for (const type of ["pointerup", "pointercancel"]) addEventListener(type, () => (pressing = false));
  addEventListener("resize", () => view === "record" && render());
  await poll();
  setInterval(() => document.hidden || poll(), POLL_MS);
  setInterval(() => document.hidden || render(), 5000);
  document.addEventListener("visibilitychange", () => document.hidden || poll());
}

start().catch((error) => {
  $("main").replaceChildren();
  notice(`画面を開始できませんでした。ページを再読み込みしてください。（${error.message}）`);
});
