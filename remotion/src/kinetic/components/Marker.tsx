import {useCurrentFrame} from 'remotion';
import {ease} from '../motion';
import {THEME, useUnits} from '../theme';

const M = THEME.motion.marker;

/** MARKER: a soft highlighter stroke sweeps under the lower half of the word, a beat after it lands. */
export const Marker: React.FC<{at: number; color: string}> = ({at, color}) => {
	const frame = useCurrentFrame();
	const {d} = useUnits();
	const p = ease(frame, at + d(M.delay), d(M.frames));
	return (
		<span
			style={{
				position: 'absolute',
				zIndex: -1,
				left: '-0.06em',
				right: '-0.06em',
				top: '74%',
				height: '0.2em',
				background: color,
				opacity: M.opacity,
				borderRadius: '0.08em',
				transform: `scaleX(${p})`,
				transformOrigin: 'left center',
			}}
		/>
	);
};
