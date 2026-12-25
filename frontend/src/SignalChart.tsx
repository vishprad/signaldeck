import { useEffect, useRef, useState } from "react";
import { type Bucket, shortTime } from "./api";

type Series = "logs" | "errors" | "anomalies";
const seriesDefinitions: { key: Series; name: string; color: string }[] = [
  { key: "logs", name: "Log volume", color: "#218c83" },
  { key: "errors", name: "Errors", color: "#be6848" },
  { key: "anomalies", name: "Anomalies", color: "#7255ae" },
];
const height = 240;
const margin = { left: 41, right: 17, top: 16, bottom: 36 };

export function SignalChart({ points, widthSeconds, openEvents }: {
  points: Bucket[]; widthSeconds: number; openEvents: (start: number, end: number) => void;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(640);
  const [series, setSeries] = useState<Series[]>(["logs", "errors", "anomalies"]);
  const [at, setAt] = useState<number | null>(null);
  const selected = seriesDefinitions.filter(line => series.includes(line.key));
  const plot = Math.max(10, width - margin.left - margin.right);
  const bin = plot / Math.max(points.length, 1);
  const maximum = Math.max(4, ...points.flatMap(point => series.map(name => point[name])));
  const power = 10 ** Math.floor(Math.log10(maximum / 4));
  const step = Math.ceil(maximum / 4 / power) * power;
  const bottom = height - margin.bottom;
  const x = (index: number) => margin.left + (index + 0.5) * bin;

  useEffect(() => {
    if (!viewport.current) return;
    const observer = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    observer.observe(viewport.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const node = canvas.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const ratio = window.devicePixelRatio || 1;
    node.width = Math.max(1, width * ratio);
    node.height = height * ratio;
    ctx.scale(ratio, ratio);
    ctx.font = "11px Manrope Variable, sans-serif";
    ctx.textBaseline = "middle";
    const y = (value: number) => bottom - (bottom - margin.top) * value / (4 * step);
    for (let index = 0; index <= 4; index++) {
      const level = index * step;
      const gridY = Math.round(y(level)) + 0.5;
      ctx.strokeStyle = index === 0 ? "#c9d4de" : "#e5ebf0";
      ctx.fillStyle = "#657887";
      ctx.beginPath();
      ctx.moveTo(margin.left, gridY);
      ctx.lineTo(width - margin.right, gridY);
      ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(level.toLocaleString(), margin.left - 9, gridY);
    }
    if (!points.length) return;
    if (at !== null && points[at]) {
      ctx.fillStyle = "#eaf2f5";
      ctx.fillRect(x(at) - bin / 2, margin.top, bin, bottom - margin.top);
    }
    const columns = seriesDefinitions.filter(line => series.includes(line.key));
    const barWidth = Math.max(1, Math.min(11, bin * 0.7 / Math.max(columns.length, 1)));
    for (const [index, point] of points.entries()) {
      for (const [offset, column] of columns.entries()) {
        if (!point[column.key]) continue;
        ctx.fillStyle = column.color;
        const left = x(index) + (offset - columns.length / 2) * barWidth;
        ctx.fillRect(left, y(point[column.key]), Math.max(1, barWidth - 1), bottom - y(point[column.key]));
      }
    }
    ctx.fillStyle = "#657887";
    ctx.textAlign = "center";
    const interval = width < 420 ? 10 : 6;
    points.forEach((point, index) => {
      if (index % interval === 0 || index === points.length - 1) {
        ctx.fillText(shortTime(point.ts), x(index), bottom + 16);
      }
    });
    // `x` is derived from `bin` and `margin` on every render; listing it would redraw on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at, bin, bottom, points, series, step, width]);

  const active = at === null ? null : points[at];
  function indexAt(clientX: number, node: HTMLCanvasElement) {
    const offset = clientX - node.getBoundingClientRect().left;
    return Math.max(0, Math.min(points.length - 1, Math.floor((offset - margin.left) / bin)));
  }
  function openAt(index: number) {
    const point = points[index];
    if (point) openEvents(point.ts, point.ts + widthSeconds);
  }

  return <section className="panel signal-panel">
    <div className="panel-head">
      <div className="chart-heading"><h2>Signal activity</h2><span>Events per {widthSeconds >= 60 ? widthSeconds / 60 + " min" : widthSeconds + " sec"}</span></div>
      <div className="chart-legend">
        {seriesDefinitions.map(line => <button key={line.key} aria-pressed={series.includes(line.key)}
          onClick={() => setSeries(value => value.includes(line.key) ? value.filter(key => key !== line.key) : [...value, line.key])}>
          <span style={{ background: line.color }} />{line.name}</button>)}
      </div>
    </div>
    <div className="chart" ref={viewport}>
      <canvas ref={canvas} style={{ height }} tabIndex={0} role="button"
        aria-label="Signal timeline. Use arrow keys to select a time bin and Enter to open its logs."
        onPointerMove={event => {
          if (points.length) setAt(indexAt(event.clientX, event.currentTarget));
        }}
        onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}
        onClick={event => openAt(event.detail ? indexAt(event.clientX, event.currentTarget) : at ?? points.length - 1)}
        onKeyDown={event => {
          if (!points.length) return;
          if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            setAt(value => value === null ? points.length - 1 :
              Math.max(0, Math.min(points.length - 1, value + (event.key === "ArrowRight" ? 1 : -1))));
          } else if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            openAt(at ?? points.length - 1);
          }
        }} />
      {!points.some(point => point.logs) && <div className="chart-empty">No events in this window</div>}
      {active && at !== null && <div className="chart-tooltip" aria-live="polite" style={{ left: Math.max(0, Math.min(x(at) + 9, width - 148)) }}>
        <strong>{shortTime(active.ts)}</strong>
        {selected.map(item => <span key={item.key}>{item.name} <b>{active[item.key]}</b></span>)}
      </div>}
    </div>
  </section>;
}
