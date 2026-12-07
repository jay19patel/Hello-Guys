import {useEffect, useState} from 'react';
import {AbsoluteFill, cancelRender, continueRender, delayRender, random, staticFile, useCurrentFrame} from 'remotion';
import {THEME} from '../theme';

const TILE = 512;
const SRC = staticFile('textures/grain.png');

/** FILM GRAIN over the whole video: one noise tile, jumped to a seeded offset every frame, in overlay mode.
 * A CSS background is not awaited by Remotion, so the tile is loaded under delayRender first. */
export const Grain: React.FC = () => {
	const frame = useCurrentFrame();
	const [handle] = useState(() => delayRender('grain tile'));
	useEffect(() => {
		const img = new Image();
		img.onload = () => continueRender(handle);
		img.onerror = () => cancelRender(new Error(`grain texture missing: ${SRC}`));
		img.src = SRC;
	}, [handle]);
	const x = Math.floor(random(`grain-x-${frame}`) * TILE);
	const y = Math.floor(random(`grain-y-${frame}`) * TILE);
	return (
		<AbsoluteFill
			style={{
				backgroundImage: `url(${SRC})`,
				backgroundSize: `${TILE}px ${TILE}px`,
				backgroundPosition: `${x}px ${y}px`,
				mixBlendMode: 'overlay',
				opacity: THEME.editorial.grain,
				pointerEvents: 'none',
			}}
		/>
	);
};
