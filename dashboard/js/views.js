import { beatTimes, gapsOf, hourCells, intervalOf } from "./timeline.js";
import { ago, clock, duration, every, fullName, h, svg } from "./util.js";

const DAY = 86400e3;

/** 画面で使う状態。down / warn / up / paused / pending。 */
export function stateOf(device) {
  if (device.paused) return "paused";
  if (device.status === "up" && device.warnings?.length) return "warn";
  return device.status;
}

const ORDER = { down: 0, warn: 1, up: 2, paused: 3, pending: 4 };
const byState = (a, b) => ORDER[stateOf(a)] - ORDER[stateOf(b)] || fullName(a).localeCompare(fullName(b), "ja", { numeric: true });
const agoOf = (device, now) => (now - device.last_seen) / 1000;

// ---- タイル

function tile(device, events, now, open) {
  const state = stateOf(device);
  const main = {
    down: () => [duration(agoOf(device, now)), h("small", null, "応答なし")],
    warn: () => [ago(agoOf(device, now)), h("small", null, device.warnings.join("、"))],
    up: () => [ago(agoOf(device, now)), h("small", null, every(intervalOf(device)))],
    paused: () => ["監視を停止中"],
    pending: () => ["未接続"],
  }[state]();
  const look = { down: "down", warn: "warn", paused: "off", pending: "off" }[state] ?? "";
  const cells = hourCells(gapsOf(device, events, now), now);
  return h(
    "button",
    { class: `tile ${look}`, "data-id": device.device_id, onclick: () => open(device.device_id) },
    h("span", { class: "name" }, device.name),
    h("span", { class: "dot" }),
    h("span", { class: "big" }, main),
    h("span", { class: "hours", role: "img", "aria-label": hoursLabel(cells) }, cells.map((cell) => h("i", { class: cell }))),
  );
}

function hoursLabel(cells) {
  const missed = cells.filter((cell) => cell === "miss" || cell === "part").length;
  return missed ? `24時間のうち${missed}時間で届かない時間がありました` : "24時間の記録に停止はありません";
}

export function tilesView({ devices, events, now }, open) {
  const places = Map.groupBy(devices, (device) => device.place);
  const groups = [...places].map(([place, list]) => ({ place, list: list.sort(byState), down: list.filter((d) => stateOf(d) === "down").length }));
  // 応答なしのある場所を先に、場所のないものを最後に置く。
  groups.sort((a, b) => !!b.down - !!a.down || !a.place - !b.place || a.place.localeCompare(b.place, "ja"));
  return groups.map(({ place, list, down }) =>
    h(
      "section",
      { class: "place" },
      h("h2", null, place || (groups.length > 1 ? "場所の設定なし" : "すべてのデバイス"), h("span", null, `${list.length}台${down ? `、うち${down}台が応答なし` : ""}`)),
      h("div", { class: "tiles" }, list.map((device) => tile(device, events, now, open))),
    ),
  );
}

// ---- 記録

const WORDS = {
  down: (device, now) => [h("span", { class: "text-alarm" }, "応答なし"), h("small", null, `${duration((now - device.status_since) / 1000)}前から`)],
  warn: (device) => [h("span", { class: "text-warn" }, "値の警告"), h("small", null, device.warnings.join("、"))],
  up: () => ["応答中"],
  paused: () => [h("span", { class: "muted" }, "監視を停止中")],
  pending: () => [h("span", { class: "muted" }, "未接続")],
};

function hourTicks(now) {
  const ticks = [];
  for (let at = Math.floor(now / 3600e3) * 3600e3; at > now - DAY; at -= 3600e3) {
    ticks.push({ at, major: new Date(at).getHours() % 3 === 0 });
  }
  return ticks;
}

function drawTrace(target, device, events, now, ticks) {
  const { width, height } = target.getBoundingClientRect();
  if (!width) return;
  const x = (at) => Math.max(0, width * (1 - (now - at) / DAY));
  const base = height * 0.62;
  const gaps = gapsOf(device, events, now);
  const parts = ticks.map(({ at, major }) => svg("path", { class: `grid ${major ? "major" : ""}`, d: `M${Math.round(x(at)) + 0.5} 0V${height}` }));

  const scale = Math.min(1, width / 24 / 27);
  let path = `M0 ${base}`;
  for (const at of beatTimes(device, gaps, now)) {
    for (const [dx, dy] of [[-4, 0], [-2, 2], [1, -20], [4, 6], [6, 0]]) path += `L${(x(at) + dx * scale).toFixed(1)} ${(base + dy).toFixed(1)}`;
  }
  parts.push(svg("path", { class: "beat", d: `${path}L${width} ${base}` }));
  for (const gap of gaps) {
    if (gap.to < now - DAY) continue;
    const [from, to] = [x(gap.from), Math.max(x(gap.to), x(gap.from) + 3)];
    parts.push(svg("path", { class: "erase", d: `M${from} ${base}H${to}` }));
    parts.push(svg("path", { class: gap.kind === "miss" ? "gap" : "unwatched", d: `M${from} ${base}H${to}` }));
  }
  target.replaceChildren(...parts);
}

export function recordView({ devices, events, now }, open) {
  const ticks = hourTicks(now);
  const labels = ticks
    .filter(({ at, major }) => major && now - at > 2 * 3600e3 && now - at < DAY - 1200e3)
    .map(({ at }) => {
      const label = h("span", null, clock(at));
      label.style.left = `${100 * (1 - (now - at) / DAY)}%`;
      return label;
    });
  const rows = devices.toSorted(byState).map((device) => {
    const canvas = svg("svg", { "aria-hidden": "true" });
    const row = h(
      "button",
      { class: "row", "data-id": device.device_id, onclick: () => open(device.device_id) },
      h("span", null, h("span", { class: "name" }, fullName(device)), h("small", null, `${device.device_id}、${every(intervalOf(device))}`)),
      h("span", null, WORDS[stateOf(device)](device, now)),
      h("span", { class: "seen" }, device.last_seen ? ago(agoOf(device, now)) : "まだありません"),
      h("span", { class: "trace" }, canvas),
    );
    return { row, draw: () => drawTrace(canvas, device, events, now, ticks) };
  });
  const view = h(
    "div",
    { class: "record" },
    h("div", { class: "head", "aria-hidden": "true" }, h("span", null, "デバイス"), h("span", null, "状態"), h("span", null, "最終受信"), h("span", { class: "axis" }, labels, h("span", { class: "now" }, "現在"))),
    rows.map(({ row }) => row),
  );
  return { view, draw: () => rows.forEach(({ draw }) => draw()) };
}
