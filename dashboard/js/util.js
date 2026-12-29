// 画面の部品を作る。文字はすべてテキストとして入れるので、デバイス名や受信した値に
// HTML が混ざっていても実行されない。
const SVG = "http://www.w3.org/2000/svg";

function build(element, attributes, children) {
  for (const [key, value] of Object.entries(attributes ?? {})) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else if (key === "value") element.value = value;
    else element.setAttribute(key, value === true ? "" : value);
  }
  element.append(...children.flat().filter((child) => child != null && child !== false));
  return element;
}

export const h = (tag, attributes, ...children) => build(document.createElement(tag), attributes, children);
export const svg = (tag, attributes, ...children) => build(document.createElementNS(SVG, tag), attributes, children);

export function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}秒`;
  if (s < 3600) return `${Math.floor(s / 60)}分`;
  if (s < 86400) return `${Math.floor(s / 3600)}時間${Math.floor((s % 3600) / 60) ? `${Math.floor((s % 3600) / 60)}分` : ""}`;
  return `${Math.floor(s / 86400)}日${Math.floor((s % 86400) / 3600) ? `${Math.floor((s % 86400) / 3600)}時間` : ""}`;
}

export const ago = (seconds) => (seconds < 5 ? "たった今" : `${duration(seconds)}前`);

export const every = (seconds) => `${duration(seconds)}ごと`;

export function clock(ms) {
  const date = new Date(ms);
  return `${date.getHours()}:${String(date.getMinutes()).padStart(2, "0")}`;
}

export function dayAndClock(ms, now) {
  const start = new Date(now);
  start.setHours(0, 0, 0, 0);
  const days = Math.ceil((start - ms) / 86400e3);
  if (days <= 0 && ms < +start + 86400e3) return `今日 ${clock(ms)}`;
  if (days === 1) return `昨日 ${clock(ms)}`;
  const date = new Date(ms);
  return `${date.getMonth() + 1}/${date.getDate()} ${clock(ms)}`;
}

export const fullName = (device) => [device.place, device.name].filter(Boolean).join(" ");
