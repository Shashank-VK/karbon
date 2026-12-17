import type { Chart, Figure, WhatIf } from "./types";

export function Figures({ items }: { items: Figure[] }) {
  return (
    <dl className="figures">
      {items.map((item) => (
        <div className="figure-box" key={item.label}>
          <dt>{item.label}</dt>
          <dd className="figure-value">{item.text}</dd>
          {item.hint ? <dd className="figure-hint">{item.hint}</dd> : null}
        </div>
      ))}
    </dl>
  );
}

export function BeforeAfter({
  whatIf,
  note,
}: {
  whatIf: WhatIf;
  note?: string;
}) {
  const signs = ["−", "="];
  return (
    <div className="what-if">
      <h4 className="block-title">{whatIf.title}</h4>
      <p className="block-subtitle">
        {note ?? "This is a what-if. Nothing has been paid."}
      </p>
      <div className="what-if-steps">
        {whatIf.steps.map((step, index) => (
          <div className="what-if-step" key={step.label}>
            <div className="figure-box">
              <span className="what-if-label">{step.label}</span>
              <span className="figure-value">{step.text}</span>
            </div>
            {signs[index] && index < whatIf.steps.length - 1 ? (
              <span className="what-if-sign">{signs[index]}</span>
            ) : null}
          </div>
        ))}
      </div>
    </div>
  );
}

/** The server sends each bar's length, so nothing is calculated here. */
export function Graph({ chart }: { chart: Chart }) {
  const columns = chart.kind === "columns";
  return (
    <figure className="graph">
      <figcaption>
        <span className="block-title">{chart.title}</span>
        <span className="block-subtitle">{chart.subtitle}</span>
      </figcaption>
      <ul className={columns ? "graph-columns" : "graph-bars"}>
        {chart.bars.map((bar) => (
          <li key={bar.label} className={bar.hot ? "bar bar-hot" : "bar"}>
            <span className="bar-label">{bar.label}</span>
            <span className="bar-track">
              <span
                className="bar-fill"
                style={
                  columns
                    ? { height: `${bar.share}%` }
                    : { width: `${bar.share}%` }
                }
              />
              <span className="bar-value">{bar.text}</span>
            </span>
          </li>
        ))}
      </ul>
    </figure>
  );
}
