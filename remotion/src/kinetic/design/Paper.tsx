import {Img, random, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {cardSpring} from '../motion';
import {THEME} from '../theme';

/** A CUT-OUT: an off-white sheet with a soft desk shadow and a small seeded lean, dropping into place on a spring.
 * `seed` keeps the lean the same on every render; `at` is the scene-relative frame it lands on. */
export const Paper: React.FC<{at: number; seed: string; style?: React.CSSProperties; children: React.ReactNode}> = ({at, seed, style, children}) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const s = cardSpring(frame, at, fps);
	const tilt = (random(seed) * 2 - 1) * THEME.editorial.tilt;
	return (
		<div
			style={{
				position: 'relative',
				background: '#FBF8F2',
				boxShadow: THEME.editorial.shadow,
				borderRadius: 3,
				overflow: 'hidden',
				opacity: Math.min(1, s * 2),
				transform: `translateY(${(1 - s) * 40}px) rotate(${tilt * s + (1 - s) * tilt * 3}deg) scale(${0.94 + 0.06 * s})`,
				...style,
			}}
		>
			<Img src={staticFile('textures/paper.jpg')} style={{position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', mixBlendMode: 'multiply', opacity: 0.5}} />
			<div style={{position: 'relative'}}>{children}</div>
		</div>
	);
};
