import {useCurrentFrame, useVideoConfig} from 'remotion';
import {cardSpring} from '../motion';
import {useScene} from '../SceneContext';
import {BODY, colorOf, THEME, useUnits} from '../theme';
import type {SourceProps} from '../types.gen';

/** SOURCE_CAPTION: a small-caps citation tab that slides in at the top left, a marker strip along its edge. */
export const Source: React.FC<{props: SourceProps; at: number}> = ({props, at}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {u, width, height} = useUnits();
	const {palette} = useScene();
	const s = cardSpring(frame, at, fps);
	const fs = u * 0.022;
	return (
		<div
			style={{
				position: 'absolute',
				left: width * THEME.layout.safe,
				top: height * THEME.layout.safe,
				display: 'flex',
				alignItems: 'stretch',
				background: 'rgba(251,248,242,0.94)',
				boxShadow: THEME.editorial.shadow,
				opacity: Math.min(1, s * 2),
				transform: `translateX(${(s - 1) * 60}px)`,
				fontFamily: BODY,
				fontSize: fs,
			}}
		>
			<div style={{width: fs * 0.35, background: colorOf(THEME.editorial.accent, palette)}} />
			<div style={{padding: `${fs * 0.5}px ${fs * 0.9}px`}}>
				<span style={{letterSpacing: '0.14em', fontVariant: 'all-small-caps', fontWeight: 700, color: colorOf(THEME.editorial.text, palette)}}>{props.label}</span>
				<span style={{marginLeft: fs * 0.6, color: colorOf('newsprint', palette)}}>{props.text}</span>
			</div>
		</div>
	);
};
