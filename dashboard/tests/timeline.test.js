import assert from "node:assert/strict";
import { test } from "node:test";
import { beatTimes, gapsOf, hourCells, monthlyMegabytes, timeoutSec } from "../js/timeline.js";

const HOUR = 3600e3;
const MIN = 60e3;
const NOW = 500_000 * HOUR + 20 * MIN; // ちょうどの時刻から 20 分後
const at = (hoursAgo, minute) => Math.floor(NOW / HOUR) * HOUR - hoursAgo * HOUR + minute * MIN;
const hourly = { device_id: "d", interval_sec: 3600, last_seen: at(0, 5), first_seen_at: NOW - 100 * HOUR };
const cells = (device, events = []) => hourCells(gapsOf(device, events, NOW), NOW);
const recovered = (from, to, interval = 3600) => ({ device_id: "d", type: "recovered", from, at: to, interval_sec: interval });

test("止まっていなければ、すべて ok", () => {
  assert.deepEqual(cells(hourly), Array(24).fill("ok"));
});

test("1 時間ごとの機器は、抜けた回数と同じ数だけ miss になる", () => {
  for (const minute of [1, 5, 30, 50, 59]) {
    const result = cells(hourly, [recovered(at(8, minute), at(6, minute))]);
    assert.deepEqual(result.flatMap((c, i) => (c === "miss" ? [i] : [])), [15, 16], `毎時${minute}分`);
  }
});

test("いま止まっている機器は、現在の時間まで miss になる", () => {
  const result = cells({ ...hourly, last_seen: at(2, 5), gap_from: at(1, 5) });
  assert.deepEqual(result.slice(-3), ["ok", "miss", "miss"]);
});

test("短い間隔の機器では、短い停止も part として残る", () => {
  const minutely = { ...hourly, interval_sec: 60 };
  const result = cells(minutely, [recovered(at(5, 57), at(3, 4), 60)]);
  assert.deepEqual(result.slice(17, 22), ["ok", "part", "miss", "part", "ok"]);
});

test("監視を始める前と停止中は none", () => {
  assert.equal(cells({ ...hourly, first_seen_at: at(3, 5) }).filter((c) => c === "none").length, 20);
  assert.deepEqual(cells({ ...hourly, first_seen_at: null }), Array(24).fill("none"));
  assert.deepEqual(cells({ ...hourly, paused: true, paused_at: at(2, 0) }).slice(-4), ["ok", "none", "none", "none"]);
});

test("他のデバイスの停止は混ざらない", () => {
  assert.ok(!cells(hourly, [{ ...recovered(at(8, 5), at(6, 5)), device_id: "other" }]).includes("miss"));
});

test("波は停止中に描かない", () => {
  const event = recovered(at(8, 5), at(6, 5));
  const beats = beatTimes(hourly, gapsOf(hourly, [event], NOW), NOW);
  assert.ok(beats.includes(at(6, 5)), "復旧した回は描く");
  assert.ok(!beats.some((t) => t >= event.from && t < event.at));
  assert.equal(beats.length, 22);
});

test("通信量と判定時間の目安", () => {
  const { low, high } = monthlyMegabytes(3600);
  assert.deepEqual([low.toFixed(1), high.toFixed(1)], ["5.2", "8.1"]);
  assert.equal(monthlyMegabytes(60).low.toFixed(1), "11.6");
  assert.equal(timeoutSec(3600, 2), 7800);
});
