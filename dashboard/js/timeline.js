// 直近 24 時間の記録を組み立てる。DOM には触らない。
const HOUR = 3600e3;
const SPARSE = 1800; // これより長い間隔の機器は、予定の回ごとに数える

export const intervalOf = (device) => device.active_interval_sec ?? device.interval_sec;

/** 停止していた時間帯。kind は miss（届かなかった）か none（監視していなかった）。 */
export function gapsOf(device, events, now) {
  const gaps = [];
  for (const event of events) {
    if (event.device_id !== device.device_id || !event.from) continue;
    const gap = { from: event.from, to: event.at, interval: event.interval_sec };
    if (event.type === "recovered" || event.type === "missed") gaps.push({ ...gap, kind: "miss" });
    if (event.type === "resumed") gaps.push({ ...gap, kind: "none" });
  }
  if (device.paused) gaps.push({ kind: "none", from: device.paused_at ?? now, to: now });
  else if (device.gap_from) gaps.push({ kind: "miss", from: device.gap_from, to: now, interval: intervalOf(device), open: true });
  if (device.first_seen_at) gaps.push({ kind: "none", from: 0, to: device.first_seen_at });
  else gaps.push({ kind: "none", from: 0, to: now });
  return gaps.filter((gap) => gap.to > gap.from || gap.kind === "miss");
}

const marginSec = (interval) => Math.min(600, Math.max(30, Math.floor(interval / 5)));

/** 長い間隔の機器は、最後に届かなかった予定時刻までを停止とみなす。 */
function missedUntil(gap) {
  if (!(gap.interval >= SPARSE)) return gap.to;
  const step = gap.interval * 1000;
  const passed = gap.open
    ? Math.floor((gap.to - gap.from - marginSec(gap.interval) * 1000) / step) // 余裕を過ぎても届かない回まで
    : Math.ceil((gap.to - gap.from) / step - 0.5) - 1; // 復旧したときに届いた回は含めない
  return gap.from + Math.max(0, passed) * step + 1;
}

/** 時計の 1 時間ごとに、ok / part / miss / none のどれかを古い順に 24 個返す。 */
export function hourCells(gaps, now) {
  const current = Math.floor(now / HOUR) * HOUR;
  return Array.from({ length: 24 }, (_, index) => {
    const start = current - (23 - index) * HOUR;
    const end = Math.min(start + HOUR, now);
    let missed = 0;
    let unwatched = 0;
    let slot = false;
    for (const gap of gaps) {
      const to = gap.kind === "miss" ? missedUntil(gap) : gap.to;
      const overlap = Math.min(to, end) - Math.max(gap.from, start);
      if (overlap <= 0) continue;
      if (gap.kind === "none") unwatched += overlap;
      else if (gap.interval >= SPARSE) slot = true;
      else missed += overlap;
    }
    if (slot || missed >= 600e3) return "miss";
    if (missed > 0) return "part";
    return unwatched >= (end - start) * 0.999 ? "none" : "ok";
  });
}

/** 記録の表示で波を描く時刻。長い間隔の機器は送信の間隔どおり、短い機器は 1 時間に 1 つ。 */
export function beatTimes(device, gaps, now) {
  if (!device.last_seen) return [];
  const interval = intervalOf(device);
  const step = Math.max(interval >= SPARSE ? interval * 1000 : HOUR, HOUR / 2);
  const first = interval >= SPARSE ? device.last_seen : Math.floor(now / HOUR) * HOUR - HOUR / 2;
  const times = [];
  for (let at = first; at > now - 24 * HOUR; at -= step) {
    const clear = gaps.every((gap) => at < gap.from - 720e3 * (gap.interval < SPARSE) || at >= gap.to + 720e3 * (gap.interval < SPARSE));
    if (clear) times.push(at);
  }
  return times.reverse();
}

/** 携帯回線の通信量の目安（MB/月）。README の実測値から計算する。 */
export function monthlyMegabytes(intervalSec) {
  if (intervalSec < 1200) {
    const persistent = ((261 * 86400) / intervalSec + 10_000) * 30;
    return { low: persistent / 1e6, high: persistent / 1e6, persistent: true };
  }
  const count = (30 * 86400) / intervalSec;
  return { low: (7200 * count) / 1e6, high: (11_300 * count) / 1e6, persistent: false };
}

export function timeoutSec(interval, misses) {
  return interval * misses + marginSec(interval);
}
