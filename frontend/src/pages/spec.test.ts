import { expect, test } from "vitest";
import { parse } from "yaml";
import { fieldsOf, numberOf, read, readList, START, write } from "./spec";

const value = (text: string) => parse(text) as Record<string, unknown>;

test("a change of one field keeps everything else, also comments and fields the form does not know", () => {
  const text = `# nightly\nname: a\ndata: { mount_path: /in } # by hand\nresources:\n  cpu: 1\n`;
  const changed = write(text, ["resources", "gpu"], 2);
  expect(changed).toContain("# nightly");
  expect(changed).toContain("# by hand");
  expect(value(changed)).toEqual({ name: "a", data: { mount_path: "/in" }, resources: { cpu: 1, gpu: 2 } });
});

test("a field without a value goes away, and an empty section with it", () => {
  const once = write(START, ["distributed", "nodes"], 4);
  expect(value(once).distributed).toEqual({ nodes: 4 });
  expect(value(write(once, ["distributed", "nodes"], undefined))).toEqual(value(START));
  expect(write(START, ["scheduling", "priority"], undefined)).toBe(START);
});

test.each(["true", "null", "1.10", "123", "no", "a: b # c", "- x", " spaces ", '"quoted"', "zwei\nZeilen"])(
  "the text %j stays a text",
  (name) => {
    expect(value(write(START, ["name"], name)).name).toBe(name);
    const command = ["python", name, "--lr=1e-3", "0.1"];
    const changed = write(START, ["execution", "command"], command);
    expect((value(changed).execution as { command: string[] }).command).toEqual(command);
  },
);

test("long values stay in one line", () => {
  const long = "word ".repeat(60).trim();
  expect(write(START, ["name"], long).split("\n")[0]).toContain(long);
});

test.each(["name: [", "- a list", "just text", "", "a: 1\na: 2", "resources: 4", "execution:"])(
  "what the form cannot show is not changed by it: %j",
  (text) => {
    expect(fieldsOf(text)).toBeNull();
    expect(write(text, ["name"], "x")).toBe(text);
  },
);

test("fields are read as texts", () => {
  const document = fieldsOf("name: 5\nresources: { gpu_type: [A100, T4] }\nqueue: [x]\n");
  if (!document) throw new Error("not readable");
  expect([read(document, ["name"]), read(document, ["queue"]), read(document, ["resources", "cpu"])]).toEqual(
    ["5", "", ""],
  );
  expect(readList(document, ["resources", "gpu_type"])).toEqual(["A100", "T4"]);
  expect(readList(document, ["execution", "command"])).toEqual([]);
});

test("a number is a number, and something else is left for the server to refuse", () => {
  expect(["4", " 0.5 ", "-1", "", "many", "1e9", "0x10", "1,5"].map(numberOf)).toEqual([
    4,
    0.5,
    -1,
    undefined,
    "many",
    "1e9",
    "0x10",
    "1,5",
  ]);
});
