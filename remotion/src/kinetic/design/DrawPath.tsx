import {useCurrentFrame} from 'remotion';
import {ease} from '../motion';
import {useUnits} from '../theme';

/** DRAW-ON: an SVG stroke that draws itself from start to end (an underline, a circle, an arrow, a chart line).
 * `pathLength=1` normalises any path, so the dash maths is the same for every shape. */
export const DrawPath: React.FC<{d: string; at: number; frames?: number; color: string; width: number; opacity?: number}> = ({
	d,
	at,
	frames = 14,
	color,
	width,
	opacity = 1,
}) => {
	const frame = useCurrentFrame();
	const {d: dur} = useUnits();
	const p = ease(frame, at, dur(frames));
	return (
		<path
			d={d}
			pathLength={1}
			fill="none"
			stroke={color}
			strokeWidth={width}
			strokeLinecap="round"
			strokeLinejoin="round"
			strokeDasharray="1 1"
			strokeDashoffset={1 - p}
			opacity={p > 0 ? opacity : 0}
		/>
	);
};
