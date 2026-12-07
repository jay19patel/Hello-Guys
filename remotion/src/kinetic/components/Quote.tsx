import {useCurrentFrame} from 'remotion';
import {Paper} from '../design/Paper';
import {ease} from '../motion';
import {useRel, useScene} from '../SceneContext';
import {BODY, colorOf, DISPLAY, THEME, useUnits} from '../theme';
import type {QuoteProps} from '../types.gen';

/** HIGHLIGHT_QUOTE: a clipped document on paper; each marked piece gets the highlighter swept across it as it is said.
 * The marker is a background grown left to right (box-decoration-break), so a piece that wraps is marked on every line. */
export const Quote: React.FC<{props: QuoteProps; at: number}> = ({props, at}) => {
	const frame = useCurrentFrame();
	const {d} = useUnits();
	const {rel} = useRel();
	const {visual, palette} = useScene();
	const w = Math.min(visual.w, visual.h * 1.3) * 0.92;
	const fs = w * 0.05;
	const marker = colorOf(THEME.editorial.accent, palette);
	return (
		<div style={{position: 'absolute', left: visual.x + (visual.w - w) / 2, top: visual.y, width: w, height: visual.h, display: 'flex', alignItems: 'center'}}>
			<Paper at={at} seed={`quote-${props.source}`} style={{width: '100%', padding: `${fs * 1.4}px ${fs * 1.6}px`}}>
				<div style={{fontFamily: DISPLAY, fontSize: fs * 3, lineHeight: 0.6, height: fs * 1.4, color: colorOf(THEME.editorial.text, palette)}}>“</div>
				<div style={{fontFamily: BODY, fontSize: fs, lineHeight: 1.45, color: colorOf('newsprint', palette)}}>
					{props.items.map((it, i) => {
						const p = it.highlight_at === null ? 0 : ease(frame, rel(it.highlight_at), d(12));
						return (
							<span
								key={i}
								style={{
									backgroundImage: `linear-gradient(${marker}, ${marker})`,
									backgroundRepeat: 'no-repeat',
									backgroundPosition: '0 85%',
									backgroundSize: `${p * 100}% 0.55em`,
									boxDecorationBreak: 'clone',
									WebkitBoxDecorationBreak: 'clone',
									fontWeight: it.highlight_at === null ? 400 : 600,
								}}
							>
								{it.label}{' '}
							</span>
						);
					})}
				</div>
				{props.source ? (
					<div style={{fontFamily: BODY, fontSize: fs * 0.62, marginTop: fs * 0.9, letterSpacing: '0.12em', fontVariant: 'small-caps', color: colorOf('slate', palette)}}>
						— {props.source}
					</div>
				) : null}
			</Paper>
		</div>
	);
};
