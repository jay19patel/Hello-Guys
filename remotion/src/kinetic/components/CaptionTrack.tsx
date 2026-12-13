import {useMemo} from 'react';
import {useCurrentFrame} from 'remotion';
import {useRel, useScene} from '../SceneContext';
import {BODY, colorOf, type Element, THEME, useUnits} from '../theme';
import type {Word} from '../types.gen';

const MAX = 6; // words per caption line
const HOLD = 18; // frames a line stays after its last word

/** Lines of at most MAX words, broken early after . ? ! , so a caption never runs across a sentence. */
export const captionLines = (words: Word[]): Word[][] => {
	const lines: Word[][] = [];
	for (const w of words) {
		const cur = lines[lines.length - 1];
		if (!cur || cur.length >= MAX || /[.?!,]$/.test(cur[cur.length - 1].text)) lines.push([w]);
		else cur.push(w);
	}
	return lines;
};

/** CAPTION_TRACK: the scene's spoken words as burned-in captions at the bottom, the word being said highlighted. */
export const CaptionTrack: React.FC<{elements: Element[]}> = ({elements}) => {
	const frame = useCurrentFrame();
	const {rel} = useRel();
	const {u, height} = useUnits();
	const {palette} = useScene();
	const lines = useMemo(() => {
		const words = elements.flatMap((e) => (e.type === 'text_line' || e.type === 'card' ? e.props.words : []));
		return captionLines([...words].sort((a, b) => a.start - b.start));
	}, [elements]);
	const line = [...lines].reverse().find((l) => rel(l[0].start) <= frame);
	if (!line || frame > rel(line[line.length - 1].end) + HOLD) return null;
	const fs = u * 0.034;
	const marker = colorOf(THEME.editorial.accent, palette);
	return (
		<div style={{position: 'absolute', left: 0, right: 0, bottom: height * 0.07, display: 'flex', justifyContent: 'center', pointerEvents: 'none'}}>
			<div style={{background: 'rgba(20,18,16,0.78)', padding: `${fs * 0.35}px ${fs * 0.7}px`, borderRadius: fs * 0.25, fontFamily: BODY, fontSize: fs, fontWeight: 600, color: '#FBF8F2', display: 'flex', gap: fs * 0.3}}>
				{line.map((w, i) => {
					const live = rel(w.start) <= frame && (i === line.length - 1 || rel(line[i + 1].start) > frame);
					return (
						<span key={i} style={{padding: `0 ${fs * 0.12}px`, borderRadius: fs * 0.12, background: live ? marker : 'transparent', color: live ? colorOf('newsprint', palette) : undefined}}>
							{w.text}
						</span>
					);
				})}
			</div>
		</div>
	);
};
