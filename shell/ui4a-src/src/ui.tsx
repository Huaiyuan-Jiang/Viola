import React, { useId, useState } from 'react';
import katex from 'katex';
import * as Charts from 'recharts';

type Children = { children?: React.ReactNode };

export function Button({ className, type = 'button', ...props }: React.ComponentProps<'button'>) {
  return <button type={type} {...props} className={'u-button ' + (className || '')} />;
}

export function Field({ label, children, id: inputId, ...props }: React.ComponentProps<'input'> & Children & { label: string }) {
  const generatedId = useId();
  const id = inputId || generatedId;
  return <label className="u-field" htmlFor={children ? undefined : id}>
    <span>{label}</span>{children ?? <input {...props} id={id} />}
  </label>;
}

export function Card({ title, children }: Children & { title?: string }) {
  return <section className="u-card">{title && <h2>{title}</h2>}{children}</section>;
}

export function Badge({ children, tone = 'neutral' }: Children & { tone?: 'neutral' | 'success' | 'warn' | 'danger' }) {
  return <span className={'u-badge u-' + tone}>{children}</span>;
}

export function Tabs({ items, label = '选项' }: { items: { label: string, content: React.ReactNode }[], label?: string }) {
  const [selected, select] = useState(0);
  const id = useId();
  const active = Math.min(selected, items.length - 1);
  if (active < 0) return null;
  return <>
    <div className="u-tabs" role="tablist" aria-label={label}>
      {items.map((item, i) => <button type="button" role="tab" key={i} id={id + '-tab-' + i}
        aria-controls={id + '-panel-' + i} aria-selected={i === active} tabIndex={i === active ? 0 : -1}
        onClick={() => select(i)} onKeyDown={event => {
          const next = { ArrowLeft: (i + items.length - 1) % items.length, ArrowRight: (i + 1) % items.length, Home: 0, End: items.length - 1 }[event.key];
          if (next === undefined) return;
          event.preventDefault();
          select(next);
          document.getElementById(id + '-tab-' + next)?.focus();
        }}>{item.label}</button>)}
    </div>
    {items.map((item, i) => <div key={i} role="tabpanel" id={id + '-panel-' + i}
      aria-labelledby={id + '-tab-' + i} tabIndex={0} hidden={i !== active}>{item.content}</div>)}
  </>;
}

export function Disclosure({ summary, children }: Children & { summary: string }) {
  return <details className="u-disclosure"><summary>{summary}</summary>{children}</details>;
}

function Formula({ value, displayMode }: { value: string, displayMode: boolean }) {
  const html = katex.renderToString(value, { displayMode, throwOnError: false, trust: false });
  return <span className={displayMode ? 'u-math-block' : undefined} dangerouslySetInnerHTML={{ __html: html }} />;
}
export const LaTeX = ({ value }: { value: string }) => <Formula value={value} displayMode={false} />;
export const MathBlock = ({ value }: { value: string }) => <Formula value={value} displayMode />;

export function ChartContainer({ children, height = 240 }: { children: React.ReactElement, height?: number }) {
  return <div className="u-chart" style={{ height }}>
    <Charts.ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 320, height }}>{children}</Charts.ResponsiveContainer>
  </div>;
}

// Recharts resolves configuration via the series type; preserve its display name.
function steady<C extends React.ElementType>(Series: C) {
  const Component = (props: React.ComponentProps<C>) => React.createElement(Series, { isAnimationActive: false, ...props });
  Component.displayName = (Series as { displayName?: string }).displayName;
  return Component;
}
export const chartModules = {
  ChartContainer,
  LineChart: Charts.LineChart, AreaChart: Charts.AreaChart, BarChart: Charts.BarChart,
  ComposedChart: Charts.ComposedChart, PieChart: Charts.PieChart, Line: steady(Charts.Line),
  Area: steady(Charts.Area), Bar: steady(Charts.Bar), Pie: steady(Charts.Pie),
  XAxis: Charts.XAxis, YAxis: Charts.YAxis, CartesianGrid: Charts.CartesianGrid,
  Tooltip: steady(Charts.Tooltip), Legend: Charts.Legend, ReferenceLine: Charts.ReferenceLine,
  ReferenceDot: Charts.ReferenceDot, Cell: Charts.Cell,
};
