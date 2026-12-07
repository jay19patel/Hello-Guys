import {useCurrentFrame, useVideoConfig} from 'remotion';
import {Counter} from '../design/Counter';
import {DrawPath} from '../design/DrawPath';
import {Paper} from '../design/Paper';
import {cardSpring, ease} from '../motion';
import {useItemAt, useScene} from '../SceneContext';
import {BODY, colorOf, DISPLAY, THEME, useUnits} from '../theme';
import type {ChartProps} from '../types.gen';

/** DATA_CHART on paper: bars that spring out, a line that draws through its points, or one big number counting up.
 * Every bar, point or number lands on its own spoken word (`at`), else they follow each other. */
export const Chart: React.FC<{props: ChartProps; at: number}> = ({props, at}) => {
	const {visual, palette} = useScene();
	const w = Math.min(visual.w, visual.h * 1.45) * 0.94;
	const fs = w * 0.04;
	// bars size the card to their rows; a line or a number gets a fixed frame to draw in
	const h = props.kind === 'bar' ? null : Math.min(visual.h * 0.92, w / (props.kind === 'number' ? 1.6 : 1.3));
	const inner = {w: w - fs * 3, h: (h ?? 0) - fs * 3 - (props.title ? fs * 2.3 : 0)};
	const body =
		props.kind === 'bar' ? <Bars props={props} at={at} fs={fs} /> : props.kind === 'line' ? <Line props={props} at={at} w={inner.w} h={inner.h} fs={fs} /> : <Big props={props} at={at} fs={fs} />;
	return (
		<div style={{position: 'absolute', left: visual.x + (visual.w - w) / 2, top: visual.y, width: w, height: visual.h, display: 'flex', alignItems: 'center'}}>
			<Paper at={at} seed={`chart-${props.title}`} style={{width: '100%', height: h ?? undefined, padding: fs * 1.5, boxSizing: 'border-box'}}>
				{props.title ? <div style={{fontFamily: DISPLAY, fontSize: fs * 1.5, color: colorOf('newsprint', palette), marginBottom: fs * 0.8}}>{props.title}</div> : null}
				{body}
			</Paper>
		</div>
	);
};

const barColor = (c: string | null, palette: Record<string, string>) => colorOf(c ?? 'slate', palette);

const Bars: React.FC<{props: ChartProps; at: number; fs: number}> = ({props, at, fs}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {palette} = useScene();
	const itemAt = useItemAt(at + 6);
	const max = Math.max(...props.items.map((it) => it.value ?? 0), 1e-9);
	return (
		<div style={{display: 'flex', flexDirection: 'column', gap: fs * 0.7, fontFamily: BODY, fontSize: fs, color: colorOf('newsprint', palette)}}>
			{props.items.map((it, i) => {
				const t = itemAt(it, i);
				const s = cardSpring(frame, t, fps);
				return (
					<div key={i} style={{display: 'grid', gridTemplateColumns: '30% 1fr', alignItems: 'center', gap: fs * 0.6, opacity: Math.min(1, s * 3)}}>
						<div style={{textAlign: 'right', lineHeight: 1.1}}>{it.label}</div>
						<div style={{display: 'flex', alignItems: 'center', gap: fs * 0.4}}>
							<div style={{height: fs * 1.25, width: `${((it.value ?? 0) / max) * 78 * s}%`, background: barColor(it.color, palette), borderRadius: 2}} />
							<span style={{fontWeight: 600}}>
								<Counter value={it.value ?? 0} at={t} prefix={props.prefix} suffix={props.unit} />
							</span>
						</div>
					</div>
				);
			})}
		</div>
	);
};

const Line: React.FC<{props: ChartProps; at: number; w: number; h: number; fs: number}> = ({props, at, w, h, fs}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {d} = useUnits();
	const {palette} = useScene();
	const itemAt = useItemAt(at + 6);
	const vals = props.items.map((it) => it.value ?? 0);
	const lo = Math.min(...vals, 0);
	const hi = Math.max(...vals);
	// room above the points for the last value, below them for the labels, and at the right for the last value's width
	const plot = {x: fs * 1.2, w: w - fs * 2.4, top: fs * 2.6, h: h - fs * 4.4};
	const pts = vals.map((v, i) => [plot.x + (i / Math.max(1, vals.length - 1)) * plot.w, plot.top + plot.h - ((v - lo) / Math.max(1e-9, hi - lo)) * plot.h] as const);
	const times = props.items.map((it, i) => itemAt(it, i));
	const path = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
	const ink = colorOf('newsprint', palette);
	const accent = colorOf(THEME.editorial.text, palette);
	return (
		<svg width={w} height={h} style={{overflow: 'visible', display: 'block'}}>
			<line x1={0} y1={plot.top + plot.h} x2={w} y2={plot.top + plot.h} stroke={ink} strokeOpacity={0.25} strokeWidth={2} />
			{/* the line reaches each point as that point is said: DrawPath's frames are 30-fps units */}
			<DrawPath d={path} at={times[0]} frames={Math.max(14, Math.round(((times[times.length - 1] - times[0]) * 30) / fps) + 10)} color={accent} width={fs * 0.22} />
			{pts.map(([x, y], i) => {
				const p = ease(frame, times[i], d(8));
				const last = i === pts.length - 1;
				return (
					<g key={i} opacity={p}>
						<circle cx={x} cy={y} r={fs * 0.3 * (last ? 1.4 : 1) * p} fill={last ? accent : ink} />
						<text x={x} y={plot.top + plot.h + fs * 1.4} textAnchor="middle" fontFamily={BODY} fontSize={fs * 0.8} fill={ink}>
							{props.items[i].label}
						</text>
						{last ? (
							<foreignObject x={x - fs * 6.4} y={y - fs * 2.5} width={fs * 6.8} height={fs * 2.2}>
								<div style={{fontFamily: DISPLAY, fontSize: fs * 1.6, color: accent, textAlign: 'right'}}>
									<Counter value={vals[i]} at={times[i]} prefix={props.prefix} suffix={props.unit} />
								</div>
							</foreignObject>
						) : null}
					</g>
				);
			})}
		</svg>
	);
};

const Big: React.FC<{props: ChartProps; at: number; fs: number}> = ({props, at, fs}) => {
	const {palette} = useScene();
	const itemAt = useItemAt(at + 6);
	const it = props.items[0];
	const t = itemAt(it, 0);
	const size = fs * 5;
	return (
		<div style={{display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '70%'}}>
			<div style={{fontFamily: DISPLAY, fontSize: size, lineHeight: 1, color: colorOf('newsprint', palette)}}>
				<Counter value={it.value ?? 0} at={t} frames={30} prefix={props.prefix} suffix={props.unit} />
			</div>
			<svg width={size * 3} height={fs} style={{overflow: 'visible'}}>
				<DrawPath d={`M0,${fs * 0.5} C${size},${fs * 0.1} ${size * 2},${fs * 0.9} ${size * 3},${fs * 0.4}`} at={t + 20} color={colorOf(THEME.editorial.accent, palette)} width={fs * 0.45} />
			</svg>
			<div style={{fontFamily: BODY, fontSize: fs * 1.1, marginTop: fs * 0.6, color: colorOf('slate', palette), textAlign: 'center'}}>{it.label}</div>
		</div>
	);
};
