import { useEffect, useRef, useState } from "react";
import { Activity, ChartNoAxesCombined } from "lucide-react";
import { type Bucket, shortTime } from "./api";

type Series = "logs" | "errors" | "anomalies";
const lines: { key: Series; name: string; color: string }[] = [
  { key: "logs", name: "Log volume", color: "#477c66" },
  { key: "errors", name: "Errors", color: "#bf654e" },
  { key: "anomalies", name: "Anomalies", color: "#726caa" },
];

export function SignalChart({ points, widthSeconds, openEvents }: {
  points: Bucket[]; widthSeconds: number; openEvents: (start: number, end: number) => void;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(640);
  const [series, setSeries] = useState<Series[]>(["logs", "errors", "anomalies"]);
  const [at, setAt] = useState<number | null>(null);
  const height = 234;
  const margin = { left: 36, right: 17, top: 17, bottom: 28 };
  const plot = Math.max(10, width - margin.left - margin.right);
  const firstMax = Math.max(4, ...points.flatMap(point => series.map(name => point[name])));
  const quantum = 10 ** Math.floor(Math.log10(firstMax / 4));
  const step = Math.ceil(firstMax / 4 / quantum) * quantum;
  const max = step * 4;
  const x = (index: number) => margin.left + plot * index / Math.max(1, points.length - 1);
  const y = (value: number) => height - margin.bottom - (height - margin.top - margin.bottom) * value / max;

  useEffect(() => {
    if (!viewport.current) return;
    const measure = new ResizeObserver(entries => setWidth(entries[0].contentRect.width));
    measure.observe(viewport.current);
    return () => measure.disconnect();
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
    for (let index = 0; index <= 4; index++) {
      const level = index * step;
      ctx.strokeStyle = "#e7e9e0";
      ctx.fillStyle = "#737e73";
      ctx.beginPath();
      ctx.moveTo(margin.left, y(level));
      ctx.lineTo(width - margin.right, y(level));
      ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(level.toLocaleString(), margin.left - 9, y(level));
    }
    if (points.length === 0) return;
    ctx.fillStyle = "#737e73";
    ctx.textAlign = "center";
    const labels = width < 380 ? [0, 10, 20, 29] : [0, 6, 12, 18, 24, 29];
    labels.filter(index => index < points.length)
      .forEach(index => ctx.fillText(shortTime(points[index].ts), x(index), height - 9));
    for (const line of lines.filter(item => series.includes(item.key))) {
      if (line.key === "logs") {
        ctx.beginPath();
        ctx.moveTo(x(0), y(0));
        points.forEach((point, index) => ctx.lineTo(x(index), y(point.logs)));
        ctx.lineTo(x(points.length - 1), y(0));
        ctx.closePath();
        ctx.fillStyle = "#e0ebe0";
        ctx.fill();
      }
      ctx.beginPath();
      points.forEach((point, index) => index === 0
        ? ctx.moveTo(x(index), y(point[line.key])) : ctx.lineTo(x(index), y(point[line.key])));
      ctx.lineWidth = line.key === "logs" ? 2.4 : 1.7;
      ctx.lineJoin = "round";
      ctx.strokeStyle = line.color;
      ctx.stroke();
    }
    if (at !== null && points[at]) {
      ctx.strokeStyle = "#708075";
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(x(at), margin.top);
      ctx.lineTo(x(at), y(0));
      ctx.stroke();
      ctx.setLineDash([]);
      for (const line of lines.filter(item => series.includes(item.key))) {
        ctx.beginPath();
        ctx.arc(x(at), y(points[at][line.key]), 3.6, 0, 2 * Math.PI);
        ctx.fillStyle = line.color;
        ctx.fill();
      }
    }
  }, [at, points, series, width, max, step]);

  const active = at === null ? null : points[at];
  return <section className="panel signal-panel">
    <div className="panel-head">
      <div><h2><Activity size={18} /> Signal activity</h2><p>Events per {widthSeconds >= 60 ? widthSeconds / 60 + " min" : widthSeconds + " sec"}</p></div>
      <div className="chart-legend">
        {lines.map(line => <button key={line.key} aria-pressed={series.includes(line.key)}
          onClick={() => setSeries(value => value.includes(line.key) ? value.filter(key => key !== line.key) : [...value, line.key])}>
          <span style={{ background: line.color }} />{line.name}</button>)}
      </div>
    </div>
    <div className="chart" ref={viewport}>
      <canvas ref={canvas} style={{ height }} tabIndex={0} role="img"
        aria-label="Timeline of log volume, errors and anomalies. Use arrow keys to inspect a time bin and Enter to open its logs."
        onPointerMove={event => {
          const offset = event.clientX - event.currentTarget.getBoundingClientRect().left;
          setAt(Math.max(0, Math.min(points.length - 1, Math.round((offset - margin.left) / plot * (points.length - 1)))));
        }}
        onPointerLeave={() => setAt(null)} onBlur={() => setAt(null)}
        onClick={() => { if (active) openEvents(active.ts, active.ts + widthSeconds); }}
        onKeyDown={event => {
          if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            setAt(value => Math.max(0, Math.min(points.length - 1, (value ?? 0) + (event.key === "ArrowRight" ? 1 : -1))));
          } else if (event.key === "Enter" && active) {
            openEvents(active.ts, active.ts + widthSeconds);
          }
        }} />
      {!points.some(point => point.logs) && <div className="chart-empty"><ChartNoAxesCombined size={20} /><span>No events in this window</span></div>}
      {active && at !== null && <div className="chart-tooltip" aria-live="polite" style={{ left: Math.max(0, Math.min(x(at) + 12, width - 155)) }}>
        <strong>{shortTime(active.ts)}</strong>
        <span>{active.logs} logs · {active.errors} errors</span>
        <span>{active.anomalies} anomalies</span>
      </div>}
    </div>
  </section>;
}
