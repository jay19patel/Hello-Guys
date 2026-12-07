// Poster slides: chosen frames of the Kinetic composition as PNG stills, from one bundle (one frame per slide).
//   node stills.mjs <props.json> <public-dir> <out-dir> <frame> [<frame> ...]   ->  out-dir/slide-01.png, ...
// Called by backend/creative_studio/render.py.
import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {bundle} from '@remotion/bundler';
import {renderStill, selectComposition} from '@remotion/renderer';

const [propsFile, publicDir, outDir, ...frames] = process.argv.slice(2);
const inputProps = JSON.parse(await readFile(propsFile, 'utf8'));
const serveUrl = await bundle({entryPoint: path.resolve('src/index.ts'), publicDir});
const composition = await selectComposition({serveUrl, id: 'Kinetic', inputProps, timeoutInMilliseconds: 120000});
for (const [i, frame] of frames.entries()) {
	const output = path.join(outDir, `slide-${String(i + 1).padStart(2, '0')}.png`);
	await renderStill({composition, serveUrl, inputProps, frame: Number(frame), output, imageFormat: 'png', timeoutInMilliseconds: 120000});
}
