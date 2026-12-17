import { useEffect, useState } from "react";
import { BeforeAfter, Figures, Graph } from "./Blocks";
import { downloadFile, fetchSpeech, type FileKind } from "./api";
import type { Answer, Check, Part, Unit } from "./types";

const FILES: [FileKind, string][] = [
  ["pdf", "PDF"],
  ["xlsx", "Excel"],
  ["docx", "Word"],
];

interface AnswerViewProps {
  answer: Answer;
  chatId: string;
  retryDisabled: boolean;
  onRetry: (question: string, answerId: string) => void;
  onShowProof: (answerId: string) => void;
}

function alignmentClass(unit: Unit | undefined): string {
  return unit === "money" || unit === "percent" || unit === "count"
    ? "align-right"
    : "align-left";
}

function CheckIcon({ status }: { status: Check["status"] }) {
  if (status === "passed") {
    return (
      <svg
        className="checked-icon checked-passed"
        viewBox="0 0 16 16"
        aria-hidden="true"
        focusable="false"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M3 8.5 6.5 12 13 4" />
      </svg>
    );
  }
  if (status === "failed") {
    return (
      <svg
        className="checked-icon checked-failed"
        viewBox="0 0 16 16"
        aria-hidden="true"
        focusable="false"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M8 2 14.5 13.5h-13Z" />
        <path d="M8 6.5v3.5" />
        <path d="M8 11.8v.2" />
      </svg>
    );
  }
  return (
    <svg
      className="checked-icon checked-none"
      viewBox="0 0 16 16"
      aria-hidden="true"
      focusable="false"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
    >
      <path d="M3.5 8h9" />
    </svg>
  );
}

function checkedText(check: Check): string {
  if (check.text.trim() !== "") {
    return check.text;
  }
  if (check.status === "passed") {
    return "All checks passed.";
  }
  if (check.status === "failed") {
    return "A check failed.";
  }
  return "No check was run for this part.";
}

type Words = Record<string, string>;

function CheckedAndSource({ part, words }: { part: Part; words: Words }) {
  return (
    <>
      <p className="checked-line">
        <CheckIcon status={part.check.status} />
        <span>{`${words["Checked"] ?? "Checked"}: ${checkedText(part.check)}`}</span>
      </p>
      <p className="source-line">
        {`${words["Source"] ?? "Source"}: ${part.source.trim() !== "" ? part.source : "Not specified."}`}
      </p>
    </>
  );
}

function PartView({
  part,
  inReport,
  lead,
  words,
}: {
  part: Part;
  inReport: boolean;
  lead: string;
  words: Words;
}) {
  const drawn =
    inReport && Boolean(part.charts?.length || part.what_if);
  // In a report the graph shows the numbers, so its table waits behind a click.
  const folded = inReport && (part.charts?.length ?? 0) > 0;
  if (part.status === "check_failed") {
    return (
      <div className="warning-box" role="alert">
        {part.headline.trim() !== "" ? (
          <h3 className="warning-headline">{part.headline}</h3>
        ) : null}
        <CheckedAndSource part={part} words={words} />
      </div>
    );
  }

  return (
    <div className="answer-part">
      {part.headline.trim() !== "" && part.headline !== lead && !drawn ? (
        <h3 className="answer-headline">{part.headline}</h3>
      ) : null}

      {part.figures?.length ? <Figures items={part.figures} /> : null}
      {part.what_if ? (
        <BeforeAfter whatIf={part.what_if} note={words["what_if"]} />
      ) : null}
      {part.charts?.map((chart) => (
        <Graph chart={chart} key={chart.title} />
      ))}
      {drawn && part.headline !== lead ? (
        <p className="report-sentence">{part.headline}</p>
      ) : null}

      {part.rows.length > 0 ? (
        <details className="table-details" open={!folded}>
        <summary hidden={!folded}>
          {words["Show the table"] ?? "Show the table"}
        </summary>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                {part.columns.map((column, index) => (
                  <th
                    key={index}
                    scope="col"
                    className={alignmentClass(part.units[index])}
                  >
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {part.rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td
                      key={cellIndex}
                      className={alignmentClass(part.units[cellIndex])}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            {part.total.length > 0 ? (
              <tfoot>
                <tr className="total-row">
                  {part.total.map((cell, cellIndex) => (
                    <td
                      key={cellIndex}
                      className={alignmentClass(part.units[cellIndex])}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              </tfoot>
            ) : null}
          </table>
        </div>
      {part.total_rows > part.rows.length ? (
        <p className="showing-line">
          {`Showing ${part.rows.length} of ${part.total_rows}. Ask to show all, or open the Excel file.`}
        </p>
      ) : null}
        </details>
      ) : null}

      {part.actions.length > 0 ? (
        <div className="what-to-do">
          <h4 className="what-to-do-title">{words["What to do"] ?? "What to do"}</h4>
          <ul className="action-list">
            {part.actions.map((action, index) => (
              <li key={index}>{action}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {part.notes.map((note, index) => (
        <p className="note" key={index}>
          {note}
        </p>
      ))}

      <CheckedAndSource part={part} words={words} />

      {part.sql.trim() !== "" ? (
        <details className="sql-details">
          <summary>How it was calculated</summary>
          <pre className="sql-code">
            <code>{part.sql}</code>
          </pre>
        </details>
      ) : null}
    </div>
  );
}

export default function AnswerView({
  answer,
  chatId,
  retryDisabled,
  onRetry,
  onShowProof,
}: AnswerViewProps) {
  const [downloading, setDownloading] = useState<FileKind | null>(null);
  const [downloadFailed, setDownloadFailed] = useState(false);

  const showActions =
    answer.status === "answer" &&
    answer.parts.some((part) => part.status === "ok");

  const isReport = Boolean(answer.report && answer.lead);
  const words = answer.words ?? {};
  const language = answer.language ?? "en";
  const [speech, setSpeech] = useState("");
  const [voice, setVoice] = useState<"idle" | "loading" | "failed">("idle");

  useEffect(() => () => URL.revokeObjectURL(speech), [speech]);

  const handleListen = async () => {
    setVoice("loading");
    try {
      setSpeech(await fetchSpeech(chatId, answer.id, language));
      setVoice("idle");
    } catch {
      setVoice("failed");
    }
  };

  const handleDownload = async (kind: FileKind) => {
    if (downloading) {
      return;
    }
    setDownloading(kind);
    setDownloadFailed(false);
    try {
      await downloadFile(chatId, answer.id, kind);
    } catch {
      setDownloadFailed(true);
    } finally {
      setDownloading(null);
    }
  };

  return (
    <section className="answer" lang={language.slice(0, 2)}>
      {answer.message.trim() !== "" ? (
        <p className="answer-message-text">{answer.message}</p>
      ) : null}

      {isReport ? (
        <div className="report-top">
          <h2 className="report-title">{answer.title}</h2>
          <p className="report-lead">{answer.lead}</p>
          {answer.figures?.length ? <Figures items={answer.figures} /> : null}
          {answer.actions?.length ? (
            <div className="what-to-do">
              <h3 className="block-title">
                {words["What to do, in this order"] ?? "What to do, in this order"}
              </h3>
              <ol className="step-list">
                {answer.actions.map((action) => (
                  <li key={action}>{action}</li>
                ))}
              </ol>
            </div>
          ) : null}
        </div>
      ) : null}

      {answer.parts.map((part, index) => (
        <PartView key={index} part={part} inReport={isReport} lead={isReport ? (answer.lead ?? "") : ""} words={words} />
      ))}

      {answer.combined.map((sentence, index) => (
        <p className="combined" key={index}>
          {sentence}
        </p>
      ))}

      {answer.assumptions.length > 0 ? (
        <p className="assumptions">
          {`${words["I assumed"] ?? "I assumed"}: ${answer.assumptions.join("; ")}`}
        </p>
      ) : null}

      {answer.status === "error" ? (
        <button
          type="button"
          className="secondary-button"
          disabled={retryDisabled}
          onClick={() => onRetry(answer.question, answer.id)}
        >
          Try again
        </button>
      ) : null}

      {showActions ? (
        <div className="answer-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={() => onShowProof(answer.id)}
          >
            Show proof
          </button>
          <button
            type="button"
            className="secondary-button"
            disabled={voice === "loading" || speech !== ""}
            onClick={() => void handleListen()}
          >
            {voice === "loading" ? "Getting the voice..." : "Listen"}
          </button>
          {FILES.map(([kind, name]) => (
            <button
              key={kind}
              type="button"
              className="secondary-button"
              disabled={downloading !== null}
              onClick={() => void handleDownload(kind)}
            >
              {downloading === kind ? "Downloading..." : `Download ${name}`}
            </button>
          ))}
        </div>
      ) : null}

      {speech ? (
        <audio className="speech" controls autoPlay src={speech} />
      ) : null}
      {voice === "failed" ? (
        <p className="download-error" role="alert">
          The voice is not available right now. The answer above is complete.
        </p>
      ) : null}

      {downloadFailed ? (
        <p className="download-error" role="alert">
          The download failed. Please try again.
        </p>
      ) : null}
    </section>
  );
}
