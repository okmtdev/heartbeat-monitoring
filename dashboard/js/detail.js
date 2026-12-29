import { monthlyMegabytes, timeoutSec } from "./timeline.js";
import { ago, clock, dayAndClock, duration, every, h } from "./util.js";
import { stateOf } from "./views.js";

const INTERVALS = [60, 300, 600, 1800, 3600, 10800, 21600, 43200, 86400];
const GRACES = [30, 60, 300, 900];
const HOUR = 3600e3;

const select = (name, options, current) => {
  const known = options.some(([value]) => String(value) === String(current ?? ""));
  const list = known ? options : [...options, [current, duration(current)]];
  return h("select", { name }, list.map(([value, text]) => h("option", { value, selected: String(value) === String(current ?? "") }, text)));
};

const field = (title, note, ...control) =>
  h("label", { class: "field" }, h("span", null, title), note && h("small", null, note), h("span", { class: "control" }, control));

// ---- 現在の状態

function readings(device) {
  const values = Object.entries(JSON.parse(device.last_payload || "{}"));
  return values.length ? values.map(([key, value]) => `${key} ${value}`).join("、") : null;
}

function facts(device, now) {
  const state = stateOf(device);
  const since = `${duration((now - device.status_since) / 1000)}前から`;
  const rows = [
    [
      "状態",
      {
        down: () => [h("span", { class: "badge" }, "応答なし"), ` ${since}`],
        warn: () => [h("span", { class: "text-warn" }, "値の警告"), ` ${device.warnings.join("、")}`],
        up: () => ["応答中"],
        paused: () => [device.paused_until ? `監視を停止中（${dayAndClock(device.paused_until, now)}に再開）` : "監視を停止中"],
        pending: () => ["まだ一度も接続していません"],
      }[state](),
    ],
    state === "down" && [
      "理由",
      device.down_reason === "disconnected" ? "MQTT接続が切れたまま戻っていません" : `heartbeatが${duration(device.timeout_sec)}以上届いていません`,
    ],
    device.last_seen && ["最終受信", `${ago((now - device.last_seen) / 1000)}（${dayAndClock(device.last_seen, now)}）`],
    readings(device) && ["届いた値", readings(device)],
    device.last_seen && device.active_interval_sec !== device.interval_sec && ["送信間隔", `次に接続したとき、${every(device.interval_sec)}に変わります`],
  ].filter(Boolean);
  return rows.flatMap(([term, value]) => [h("dt", null, term), h("dd", null, value)]);
}

// ---- 履歴と稼働率

const HISTORY = {
  first_seen: () => ["初めて接続しました"],
  down: (e) => [h("span", { class: "text-alarm" }, "応答がなくなりました"), e.reason === "disconnected" ? "MQTT接続が切れました" : null],
  still_down: () => ["まだ応答がないため、もう一度通知しました"],
  recovered: (e) => ["復旧しました", e.from && `${duration((e.at - e.from) / 1000)}停止`],
  missed: (e) => ["予定の時刻に届きませんでした", `${clock(e.from)}ごろの分`],
  paused: () => ["監視を停止しました"],
  resumed: () => ["監視を再開しました"],
  value_alert: (e) => [h("span", { class: "text-warn" }, "値がしきい値を外れました"), e.detail],
  value_ok: () => ["値が元に戻りました"],
};

function uptimeList(uptime) {
  const percent = (value) => (value == null ? "–" : `${value.toFixed(value === 100 ? 0 : 2)}%`);
  const periods = [["1", "24時間"], ["7", "7日"], ["30", "30日"]];
  return periods.map(([days, label]) => h("div", null, h("dt", null, `稼働率 ${label}`), h("dd", null, percent(uptime?.[days]))));
}

function history(events, now) {
  const items = events.map((event) => {
    const [title, note] = HISTORY[event.type]?.(event) ?? [event.type];
    return h("li", null, h("time", null, dayAndClock(event.at, now)), h("span", null, title, note && [h("br"), h("span", { class: "muted" }, note)]));
  });
  return [
    h("h3", null, "履歴"),
    items.length ? h("ul", { class: "history" }, items) : h("p", { class: "muted" }, "この30日間の記録はまだありません"),
  ];
}

// ---- 設定

function ruleRow(rule, remove) {
  const row = h(
    "div",
    { class: "rule" },
    h("input", { name: "key", value: rule?.key ?? "", placeholder: "battery", maxlength: 40, required: true, "aria-label": "項目名" }),
    h("select", { name: "op", "aria-label": "条件" }, h("option", { value: "<", selected: rule?.op !== ">" }, "より小さい"), h("option", { value: ">", selected: rule?.op === ">" }, "より大きい")),
    h("input", { name: "limit", type: "number", step: "any", value: rule?.value ?? "", placeholder: "20", required: true, "aria-label": "しきい値" }),
    h("button", { type: "button", class: "link", onclick: () => (row.remove(), remove()) }, "削除"),
  );
  return row;
}

function settings(device, save) {
  const interval = select("interval", INTERVALS.map((s) => [s, duration(s)]), device.interval_sec);
  const misses = select("misses", [1, 2, 3, 5].map((n) => [n, n === 1 ? "1回届かない" : `${n}回続けて届かない`]), device.miss_count);
  const known = [...misses.options].at(-1);
  if (![1, 2, 3, 5].includes(device.miss_count)) known.textContent = `${device.miss_count}回続けて届かない`;
  const grace = select("grace", [["", "無視する"], ...GRACES.map((s) => [s, `${duration(s)}戻らなければ異常`])], device.disconnect_grace_sec);
  const name = h("input", { value: device.name, maxlength: 80 });
  const place = h("input", { value: device.place, maxlength: 40, placeholder: "農場、本店など" });
  const rules = h("div");
  const add = h("button", { type: "button", class: "secondary", onclick: () => (rules.append(ruleRow(null, limit)), limit(), rules.lastChild.querySelector("input").focus()) }, "条件を追加");
  const limit = () => (add.hidden = rules.children.length >= 5);
  rules.append(...device.rules.map((rule) => ruleRow(rule, limit)));
  limit();

  const estimate = h("dl", { class: "estimate" });
  const showEstimate = () => {
    const seconds = Number(interval.value);
    const { low, high, persistent } = monthlyMegabytes(seconds);
    const mb = (value) => (value < 1 ? value.toFixed(1) : Math.round(value));
    estimate.replaceChildren(
      h("dt", null, "異常に気づくまで"),
      h("dd", null, `最長 約${duration(timeoutSec(seconds, Number(misses.value)) + 60)}`),
      h("dt", null, `携帯回線の通信量（${persistent ? "接続を維持する場合" : "送信時だけ接続する場合"}）`),
      h("dd", null, `月 約${mb(low) === mb(high) ? mb(low) : `${mb(low)}〜${mb(high)}`}MB`),
    );
  };
  interval.onchange = misses.onchange = showEstimate;
  showEstimate();

  const button = h("button", { class: "primary" }, "設定を保存");
  const result = h("p", { class: "result", role: "status" });
  const form = h(
    "form",
    {
      async onsubmit(event) {
        event.preventDefault();
        button.disabled = true;
        result.textContent = "";
        try {
          const reply = await save({
            name: name.value,
            place: place.value,
            interval_sec: Number(interval.value),
            miss_count: Number(misses.value),
            disconnect_grace_sec: grace.value ? Number(grace.value) : null,
            rules: [...rules.children].map((row) => ({
              key: row.querySelector("[name=key]").value,
              op: row.querySelector("[name=op]").value,
              value: Number(row.querySelector("[name=limit]").value),
            })),
          });
          result.textContent = reply.interval_delivered ? "設定を保存しました" : "設定を保存しましたが、送信間隔をデバイスに伝えられませんでした。少し待ってから、もう一度間隔を変更してください";
        } catch (error) {
          result.textContent = error.message;
        }
        button.disabled = false;
      },
    },
    h("h3", null, "監視の設定"),
    field("表示名", null, name),
    field("場所", "同じ場所のデバイスをまとめて表示します", place),
    field("送信間隔", "次に接続したときにデバイスへ伝わります", interval),
    field("異常とみなす条件", "1回の抜けは電波状況でも起きるため、2回以上が目安です", misses),
    field("MQTT接続が切れたとき", "送信時だけ接続する機器では「無視する」を選びます", grace),
    h("div", { class: "rules" }, h("span", null, "値の警告"), h("br"), h("small", { class: "muted" }, "heartbeatに添えられた値が条件に当てはまると通知します"), rules, h("p", null, add)),
    estimate,
    button,
    result,
  );
  return form;
}

function pauseControls(device, now, save) {
  const result = h("p", { class: "result", role: "status" });
  const run = (body) => async () => {
    try {
      await save(body);
    } catch (error) {
      result.textContent = error.message;
    }
  };
  const button = (text, body) => h("button", { class: "secondary", type: "button", onclick: run(body) }, text);
  return [
    h("h3", null, "監視の停止"),
    device.paused
      ? h("div", { class: "pause" }, button("監視を再開", { paused: false }))
      : [
          h("p", { class: "muted" }, "メンテナンス中など、通知を止めたいときに使います"),
          h(
            "div",
            { class: "pause" },
            button("1時間", { paused: true, paused_until: now + HOUR }),
            button("6時間", { paused: true, paused_until: now + 6 * HOUR }),
            button("24時間", { paused: true, paused_until: now + 24 * HOUR }),
            button("再開するまで", { paused: true }),
          ),
        ],
    result,
  ];
}

/** 詳細の画面を開き、状態が変わったときに呼ぶ関数を返す。入力中の設定は書き換えない。 */
export function openDetail(dialog, device, now, { load, save, closed }) {
  const factsList = h("dl", { class: "facts" });
  const pause = h("div");
  const past = h("div", null, h("p", { class: "muted" }, "履歴を読み込んでいます"));
  const uptime = h("dl", { class: "uptime" }, uptimeList());
  const heading = h("h2", { id: "detail-name" }, device.name);

  const refreshPast = async () => {
    try {
      const loaded = await load(device.device_id);
      uptime.replaceChildren(...uptimeList(loaded.uptime));
      past.replaceChildren(...history(loaded.events, Date.now()));
    } catch (error) {
      past.replaceChildren(h("p", { role: "alert" }, `履歴を読み込めませんでした。${error.message}`));
    }
  };
  let shown = "";
  const update = (current, at) => {
    device = current;
    heading.textContent = current.name;
    factsList.replaceChildren(...facts(current, at));
    const key = JSON.stringify([current.status, current.paused, current.paused_until, current.warnings]);
    if (key === shown) return;
    shown = key;
    pause.replaceChildren(...pauseControls(current, at, change).flat());
    refreshPast();
  };
  const change = async (body) => {
    const reply = await save(device.device_id, body);
    update(reply.device, reply.now);
    return reply;
  };

  dialog.replaceChildren(
    h("div", { class: "detail-top" }, h("div", null, heading, h("span", { class: "muted" }, device.device_id)), h("button", { class: "link", type: "button", onclick: () => dialog.close() }, "閉じる")),
    factsList,
    uptime,
    settings(device, change),
    pause,
    past,
  );
  update(device, now);
  dialog.onclose = closed;
  dialog.onclick = (event) => {
    if (event.target === dialog && event.offsetX < 0) dialog.close(); // 画面の外側を押したら閉じる
  };
  dialog.showModal();
  dialog.scrollTop = 0;
  return update;
}
