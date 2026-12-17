import { useEffect, useRef, useState } from "react";
import { fetchProof } from "./api";
import type { ProofTable, Unit } from "./types";

interface ProofPanelProps {
  chatId: string;
  answerId: string;
  onClose: () => void;
}

type ProofState =
  | { status: "loading" }
  | { status: "error" }
  | { status: "success"; tables: ProofTable[] };

function alignmentClass(unit: Unit | undefined): string {
  return unit === "money" || unit === "percent" || unit === "count"
    ? "align-right"
    : "align-left";
}

function totalLine(table: ProofTable): string {
  const rowsPart = `${table.total_rows} rows`;
  if (table.total === "") {
    return rowsPart;
  }
  const totalPart =
    table.total_column === ""
      ? `Total: ${table.total}`
      : `Total (${table.total_column}): ${table.total}`;
  return `${totalPart} · ${rowsPart}`;
}

export default function ProofPanel({
  chatId,
  answerId,
  onClose,
}: ProofPanelProps) {
  const [state, setState] = useState<ProofState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    let cancelled = false;
    setState({ status: "loading" });

    fetchProof(chatId, answerId)
      .then((proof) => {
        if (!cancelled) {
          setState({ status: "success", tables: proof.tables });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setState({ status: "error" });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [chatId, answerId, attempt]);

  useEffect(() => {
    const previouslyFocused = document.activeElement;
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab") {
        return;
      }
      const panel = panelRef.current;
      if (!panel) {
        return;
      }
      const focusable = panel.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) {
        event.preventDefault();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!first || !last) {
        return;
      }
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      if (
        previouslyFocused instanceof HTMLElement &&
        previouslyFocused !== document.body &&
        document.contains(previouslyFocused)
      ) {
        previouslyFocused.focus();
      }
    };
  }, []);

  return (
    <>
      <button
        type="button"
        className="proof-backdrop"
        aria-label="Close proof"
        onClick={onClose}
      />
      <aside
        className="proof-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Proof"
        ref={panelRef}
      >
        <div className="proof-header">
          <h2 className="proof-title">Proof</h2>
          <p className="proof-subtitle">
            Rows from the workbook behind this answer.
          </p>
          <button
            type="button"
            className="secondary-button proof-close-button"
            ref={closeButtonRef}
            onClick={onClose}
          >
            Close
          </button>
        </div>

        <div className="proof-body">
          {state.status === "loading" ? (
            <p className="proof-status" role="status">
              Loading proof...
            </p>
          ) : null}

          {state.status === "error" ? (
            <div className="proof-error" role="alert">
              <p>The proof could not be loaded. Please try again.</p>
              <button
                type="button"
                className="secondary-button"
                onClick={() => setAttempt((value) => value + 1)}
              >
                Try again
              </button>
            </div>
          ) : null}

          {state.status === "success" && state.tables.length === 0 ? (
            <p className="proof-status">No proof rows for this answer.</p>
          ) : null}

          {state.status === "success"
            ? state.tables.map((table, tableIndex) => (
                <section className="proof-table-section" key={tableIndex}>
                  <h3 className="proof-sheet-name">
                    {table.sheet.trim() !== "" ? table.sheet : "Sheet"}
                  </h3>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead>
                        <tr>
                          {table.columns.map((column, index) => (
                            <th
                              key={index}
                              scope="col"
                              className={alignmentClass(table.units[index])}
                            >
                              {column}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {table.rows.map((row, rowIndex) => (
                          <tr key={rowIndex}>
                            {row.map((cell, cellIndex) => (
                              <td
                                key={cellIndex}
                                className={alignmentClass(
                                  table.units[cellIndex],
                                )}
                              >
                                {cell}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <p className="proof-total-line">{totalLine(table)}</p>
                </section>
              ))
            : null}
        </div>
      </aside>
    </>
  );
}
