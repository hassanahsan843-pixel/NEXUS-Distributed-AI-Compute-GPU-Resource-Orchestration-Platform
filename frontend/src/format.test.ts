import { expect, test } from "vitest";
import { ago, bytes, bytesOf, count, duration, percent, words } from "./format";

const GiB = 2 ** 30;

test("a missing value is never zero", () => {
  expect([percent(undefined), bytes(undefined), bytesOf(undefined, GiB)]).toEqual(
    Array(3).fill("Not available"),
  );
  expect([percent(0), bytes(0), bytesOf(0, 24 * GiB)]).toEqual(["0%", "0 B", "0 / 24 GiB"]);
});

test("percentages do not round to the ends", () => {
  expect([0.2, 1.4, 50.5, 99.7, 100].map(percent)).toEqual(["1%", "1%", "51%", "99%", "100%"]);
});

test("sizes", () => {
  expect([1023, 1024, 1.5 * GiB, 120.4 * GiB].map(bytes)).toEqual(["1023 B", "1 KiB", "1.5 GiB", "120 GiB"]);
  expect(bytesOf(512 * 2 ** 20, 24 * GiB)).toBe("0.5 / 24 GiB");
  expect(bytesOf(0, 0)).toBe("0 / 0 B");
});

test("times and words", () => {
  expect([-3, 59, 60, 3_599, 7_200, 200_000].map(duration)).toEqual([
    "0 s",
    "59 s",
    "1 min",
    "59 min",
    "2 h",
    "2 d",
  ]);
  expect(ago("2026-01-01T00:00:00Z", Date.parse("2026-01-01T00:05:00Z"))).toBe("5 min ago");
  expect(words("DISTRIBUTED_TRAINING")).toBe("Distributed training");
  expect([count(1, "job"), count(1200, "job")]).toEqual(["1 job", "1,200 jobs"]);
});
