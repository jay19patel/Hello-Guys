import {useCurrentFrame, useVideoConfig} from 'remotion';
import {DrawPath} from '../design/DrawPath';
import {cardSpring} from '../motion';
import {useItemAt, useScene} from '../SceneContext';
import {BODY, colorOf, DISPLAY, THEME} from '../theme';
import type {CompareProps, Item} from '../types.gen';

/** SPLIT_COMPARE: two columns and a hand-drawn divider that draws down between them; each side's points rise in on
 * their words. The left side is the muted one (the old way, the myth), the right side the accent. */
export const Compare: React.FC<{props: CompareProps; at: number}> = ({props, at}) => {
	const {visual, palette} = useScene();
	const fs = Math.min(visual.w * 0.034, visual.h * 0.05);
	const mid = visual.w / 2;
	return (
		<div style={{position: 'absolute', left: visual.x, top: visual.y, width: visual.w, height: visual.h}}>
			<svg width={visual.w} height={visual.h} style={{position: 'absolute', overflow: 'visible'}}>
				<DrawPath d={`M${mid},${visual.h * 0.08} C${mid - 6},${visual.h * 0.4} ${mid + 6},${visual.h * 0.6} ${mid},${visual.h * 0.92}`} at={at} frames={16} color={colorOf('newsprint', palette)} width={3} opacity={0.7} />
			</svg>
			<Side title={props.left} items={props.left_items} at={at} x={0} w={mid} fs={fs} color={colorOf('slate', palette)} />
			<Side title={props.right} items={props.right_items} at={at + 6} x={mid} w={mid} fs={fs} color={colorOf(THEME.editorial.text, palette)} />
		</div>
	);
};

const Side: React.FC<{title: string; items: Item[]; at: number; x: number; w: number; fs: number; color: string}> = ({title, items, at, x, w, fs, color}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {visual, palette} = useScene();
	const itemAt = useItemAt(at + 8);
	const s = cardSpring(frame, at, fps);
	return (
		<div style={{position: 'absolute', left: x + w * 0.1, width: w * 0.8, top: visual.h * 0.1, opacity: Math.min(1, s * 2)}}>
			<div style={{fontFamily: DISPLAY, fontSize: fs * 2.4, lineHeight: 1, color, transform: `translateY(${(1 - s) * 20}px)`}}>{title}</div>
			<div style={{height: fs * 0.25, width: `${s * 40}%`, background: color, margin: `${fs * 0.5}px 0 ${fs * 0.9}px`}} />
			{items.map((it, i) => {
				const p = cardSpring(frame, itemAt(it, i), fps);
				return (
					<div key={i} style={{fontFamily: BODY, fontSize: fs * 1.15, lineHeight: 1.3, color: colorOf('newsprint', palette), marginBottom: fs * 0.6, opacity: Math.min(1, p * 2), transform: `translateY(${(1 - p) * 24}px)`}}>
						{it.label}
						{it.sub ? <div style={{fontSize: '0.75em', opacity: 0.7}}>{it.sub}</div> : null}
					</div>
				);
			})}
		</div>
	);
};
