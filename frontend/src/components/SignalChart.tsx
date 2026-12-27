import { useEffect, useRef, useState } from "react";
import { type Bucket, shortTime } from "../api";

type Series = "logs" | "errors" | "anomalies";
// Each series is a recorder "pen"; colours come from the theme's CSS variables so the chart follows light and dark.
const seriesDefinitions: { key: Series; name: string; color: string }[] = [
  { key: "logs", name: "Log volume", color: "var(--pen-blue)" },
  { key: "errors", name: "Errors", color: "var(--pen-red)" },
  { key: "anomalies", name: "Anomalies", color: "var(--pen-violet)" },
];

function themeColors() {
  const style = getComputedStyle(document.documentElement);
  const read = (name: string) => style.getPropertyValue(name).trim();
  return {
    rule: read("--rule"), grid: read("--grid"), label: read("--graphite"), hover: read("--hover"), font: read("--font-ui"),
    logs: read("--pen-blue"), errors: read("--pen-red"), anomalies: read("--pen-violet"),
  };
}

/** Changes whenever <html data-theme> changes, so canvas drawings can redraw in the new colours. */
function useThemeName() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme ?? "light");
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(document.documentElement.dataset.theme ?? "light"));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);
  return theme;
}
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
  const theme = useThemeName();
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
    const colors = themeColors();
    ctx.font = `11px ${colors.font || "sans-serif"}`;
    ctx.textBaseline = "middle";
    ctx.lineWidth = 1;
    const y = (value: number) => bottom - (bottom - margin.top) * value / (4 * step);
    // Chart-paper grid: a faint vertical rule at every labelled time, so bins read like recorder paper.
    const interval = width < 420 ? 10 : 6;
    ctx.strokeStyle = colors.grid;
    for (let index = 0; index < points.length; index += interval) {
      const gridX = Math.round(margin.left + index * bin) + 0.5;
      ctx.beginPath();
      ctx.moveTo(gridX, margin.top);
      ctx.lineTo(gridX, bottom);
      ctx.stroke();
    }
    for (let index = 0; index <= 4; index++) {
      const level = index * step;
      const gridY = Math.round(y(level)) + 0.5;
      ctx.strokeStyle = index === 0 ? colors.rule : colors.grid;
      ctx.fillStyle = colors.label;
      ctx.beginPath();
      ctx.moveTo(margin.left, gridY);
      ctx.lineTo(width - margin.right, gridY);
      ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(level.toLocaleString(), margin.left - 9, gridY);
    }
    if (!points.length) return;
    if (at !== null && points[at]) {
      ctx.fillStyle = colors.hover;
      ctx.fillRect(x(at) - bin / 2, margin.top, bin, bottom - margin.top);
    }
    // Log volume is the pen trace: a stepped line over a light wash, one step per bin.
    if (series.includes("logs")) {
      ctx.beginPath();
      ctx.moveTo(margin.left, bottom);
      points.forEach((point, index) => {
        const level = Math.round(y(point.logs)) + 0.5;
        ctx.lineTo(margin.left + index * bin, level);
        ctx.lineTo(margin.left + (index + 1) * bin, level);
      });
      ctx.lineTo(margin.left + points.length * bin, bottom);
      ctx.closePath();
      ctx.globalAlpha = 0.12;
      ctx.fillStyle = colors.logs;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.beginPath();
      points.forEach((point, index) => {
        const level = Math.round(y(point.logs)) + 0.5;
        if (index === 0) ctx.moveTo(margin.left, level);
        else ctx.lineTo(margin.left + index * bin, level);
        ctx.lineTo(margin.left + (index + 1) * bin, level);
      });
      ctx.strokeStyle = colors.logs;
      ctx.lineWidth = 1.75;
      ctx.stroke();
      ctx.lineWidth = 1;
    }
    // Errors and anomalies are discrete marks, drawn as narrow bars on top of the trace.
    const columns = seriesDefinitions.filter(line => line.key !== "logs" && series.includes(line.key));
    const barWidth = Math.max(2, Math.min(7, bin * 0.5 / Math.max(columns.length, 1)));
    for (const [index, point] of points.entries()) {
      for (const [offset, column] of columns.entries()) {
        if (!point[column.key]) continue;
        ctx.fillStyle = colors[column.key];
        const left = x(index) + (offset - columns.length / 2) * barWidth;
        ctx.fillRect(left, y(point[column.key]), Math.max(1, barWidth - 1), bottom - y(point[column.key]));
      }
    }
    ctx.fillStyle = colors.label;
    ctx.textAlign = "center";
    points.forEach((point, index) => {
      if (index % interval === 0 || index === points.length - 1) {
        ctx.fillText(shortTime(point.ts), x(index), bottom + 16);
      }
    });
    // `x` is derived from `bin` and `margin` on every render; listing it would redraw on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [at, bin, bottom, points, series, step, width, theme]);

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
