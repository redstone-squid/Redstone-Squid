import type { OneOffNameView } from "@/generated/types.gen";

type Name = Pick<OneOffNameView, "kind" | "name">;

/** What a row can choose besides a tag's key. */
export const DROP_NAME = "@drop";
export const APPROVE_NAME = "@approve";

const PREFIX = "change:";
/** The field holding what a name changes to. It carries the name, so a queue that moved doesn't matter. */
export const nameField = ({ kind, name }: Name) => `${PREFIX}${kind}:${name}`;

/** Read a field from `nameField` back, or return null for any other. */
export function readNameField(field: string): Name | null {
  const match = /^change:(restriction|pattern|showcase):(.+)$/su.exec(field);
  return match === null ? null : { kind: match[1] as Name["kind"], name: match[2] ?? "" };
}
