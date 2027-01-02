import type { HandleRow } from "@/ui/forms/handle-rows";

/** What the visitor typed into a suggestion form that failed, and why it did. */
export type TypedSuggestion = {
  message: string;
  name: string;
  handles: HandleRow[];
  source: string;
  person: { text: string; id: string };
  credits: string[];
};
