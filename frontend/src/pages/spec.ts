import { isMap, parseDocument, stringify, type Document } from "yaml";
import type { Schemas } from "../api/queries";

/**
 * A specification while it is written. The YAML text is the only place where it is kept: the form reads from
 * it and changes single fields in it. So both views always show the same, and what the form does not know,
 * also a comment, stays.
 */
const SECTIONS = ["resources", "execution", "distributed", "scheduling", "recovery", "data", "training"];
const OUT = { lineWidth: 0, flowCollectionPadding: false };

export type Path = readonly string[];

export const START = `name: ""
type: TRAINING
resources:
  # for each node
  cpu: 4
  memory: 16Gi
  gpu: 1
execution:
  framework: pytorch
  image: ""
  command: [python, train.py]
`;

export const textOfSpec = (spec: Schemas["JobSpec"]) => stringify(spec, OUT);

/** The text as fields, or null if the form cannot show it, for example in the middle of a correction. */
export function fieldsOf(text: string): Document | null {
  const document = parseDocument(text);
  if (document.errors.length > 0 || !isMap(document.contents)) return null;
  const { contents } = document;
  const readable = SECTIONS.every((name) => {
    const section: unknown = contents.get(name, true);
    return section === undefined || isMap(section);
  });
  return readable ? document : null;
}

/** The value of a field as a text for an input. */
export function read(document: Document, path: Path): string {
  const value: unknown = document.getIn(path);
  return typeof value === "string" || typeof value === "number" || typeof value === "boolean"
    ? String(value)
    : "";
}

export function readList(document: Document, path: Path): string[] {
  const value: unknown = (document.toJS() as Record<string, Record<string, unknown> | undefined>)[
    path[0] ?? ""
  ]?.[path[1] ?? ""];
  return Array.isArray(value) ? value.map(String) : [];
}

/** Changes one field. Without a value the field goes away, and so does a section that becomes empty. */
export function write(text: string, path: Path, value: unknown): string {
  const document = fieldsOf(text);
  if (!document) return text;
  if (value !== undefined) document.setIn(path, value);
  else if (document.hasIn(path)) {
    document.deleteIn(path);
    const parent = path.slice(0, -1);
    const rest = parent.length > 0 ? document.getIn(parent) : null;
    if (isMap(rest) && rest.items.length === 0) document.deleteIn(parent);
  }
  return document.toString(OUT);
}

/** What a person typed for a number. Something else stays as it is, and the server says what is wrong. */
export function numberOf(typed: string): number | string | undefined {
  const text = typed.trim();
  if (!text) return undefined;
  return /^-?\d+(\.\d+)?$/.test(text) ? Number(text) : text;
}
