export type Unit = "money" | "percent" | "count" | "text" | "date";

export interface Check {
  status: "passed" | "failed" | "none";
  text: string;
}

export interface Figure {
  label: string;
  text: string;
  hint: string;
}

export interface Chart {
  title: string;
  subtitle: string;
  kind: "bars" | "columns";
  bars: { label: string; text: string; share: number; hot: boolean }[];
}

export interface WhatIf {
  title: string;
  steps: Figure[];
}

// Fields with "?" are missing in chats saved by an older version of the page.
export interface Part {
  tool: string;
  status: "ok" | "no_rows" | "check_failed";
  headline: string;
  columns: string[];
  units: Unit[];
  rows: string[][];
  total: string[];
  total_rows: number;
  actions: string[];
  notes: string[];
  figures?: Figure[];
  charts?: Chart[];
  what_if?: WhatIf | null;
  check: Check;
  source: string;
  sql: string;
}

export interface Answer {
  id: string;
  status: "answer" | "clarify" | "refuse" | "error";
  question: string;
  title: string;
  assumptions: string[];
  message: string;
  parts: Part[];
  combined: string[];
  show_all: boolean;
  format: string;
  report?: string;
  lead?: string;
  figures?: Figure[];
  actions?: string[];
  language?: string;
  words?: Record<string, string>;
}

export interface ProofTable {
  sheet: string;
  columns: string[];
  units: Unit[];
  rows: string[][];
  total_column: string;
  total: string;
  total_rows: number;
}

export interface ProofResponse {
  tables: ProofTable[];
}

export type ChatMessage =
  | { kind: "user"; id: string; text: string }
  | { kind: "answer"; answer: Answer };

export interface Chat {
  id: string;
  title: string;
  messages: ChatMessage[];
  updatedAt: number;
}
