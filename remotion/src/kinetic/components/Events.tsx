import {useCurrentFrame, useVideoConfig} from 'remotion';
import {DrawPath} from '../design/DrawPath';
import {Paper} from '../design/Paper';
import {cardSpring, ease} from '../motion';
import {useItemAt, useScene} from '../SceneContext';
import {BODY, colorOf, DISPLAY, THEME, useUnits} from '../theme';
import type {EventsProps} from '../types.gen';

/** TIMELINE: dated events on a horizontal rule. Each event drops in on its word and the camera glides to centre it,
 * so a long history pans across instead of shrinking to fit. */
export const Events: React.FC<{props: EventsProps; at: number}> = ({props, at}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {d} = useUnits();
	const {visual, palette} = useScene();
	const itemAt = useItemAt(at + 6);
	const times = props.items.map((it, i) => itemAt(it, i));
	const gap = Math.max(visual.w * 0.36, Math.min(visual.w, visual.h) * 0.5);
	const fs = gap * 0.075;
	const total = gap * (props.items.length - 1);
	// how far along the rule the camera is: +1 for every event that has landed (eased, so the pan glides)
	const reached = times.slice(1).reduce((n, t) => n + ease(frame, t, d(18)), 0);
	const pan = reached * gap; // the newest event sits at the centre; older ones slide left and fade at the edge
	const y = visual.h * 0.4;
	const ink = colorOf('newsprint', palette);
	const accent = colorOf(THEME.editorial.text, palette);
	return (
		<div
			style={{
				position: 'absolute',
				left: visual.x,
				top: visual.y,
				width: visual.w,
				height: visual.h,
				overflow: 'hidden',
				// events leaving or entering the frame fade at its edges instead of being cut
				maskImage: 'linear-gradient(to right, transparent, black 14%, black 86%, transparent)',
				WebkitMaskImage: 'linear-gradient(to right, transparent, black 14%, black 86%, transparent)',
			}}
		>
			<div style={{position: 'absolute', left: visual.w / 2 - pan, top: 0, width: total + gap, height: visual.h}}>
				<svg width={total + gap} height={visual.h} style={{position: 'absolute', overflow: 'visible'}}>
					<DrawPath d={`M${-gap},${y} L${total + gap * 0.5},${y}`} at={at} frames={Math.max(20, Math.round(((times[times.length - 1] - at) * 30) / fps))} color={ink} width={3} opacity={0.6} />
				</svg>
				{props.items.map((it, i) => {
					const s = cardSpring(frame, times[i], fps);
					const last = i === props.items.length - 1;
					return (
						<div key={i} style={{position: 'absolute', left: i * gap, top: y, opacity: Math.min(1, s * 3)}}>
							<div style={{position: 'absolute', left: -fs * 0.45, top: -fs * 0.45, width: fs * 0.9, height: fs * 0.9, borderRadius: 99, background: last ? accent : ink, transform: `scale(${s})`}} />
							<div style={{position: 'absolute', left: -gap * 0.4, top: i % 2 ? fs * 1.4 : -fs * 7.6, width: gap * 0.8}}>
								<Paper at={times[i]} seed={`event-${it.label}`} style={{padding: `${fs * 0.6}px ${fs * 0.8}px`}}>
									<div style={{fontFamily: DISPLAY, fontSize: fs * 2, lineHeight: 1, color: last ? accent : ink}}>{it.label}</div>
									{it.sub ? <div style={{fontFamily: BODY, fontSize: fs, lineHeight: 1.25, color: ink, marginTop: fs * 0.3}}>{it.sub}</div> : null}
								</Paper>
							</div>
						</div>
					);
				})}
			</div>
		</div>
	);
};
