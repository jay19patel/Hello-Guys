import {type CalculateMetadataFunction, Composition} from 'remotion';
import {z} from 'zod';
import demo from './kinetic/demo.json';
import {TimelineSchema} from './kinetic/schema.gen';
import type {Timeline} from './kinetic/types.gen';
import {KineticVideo} from './kinetic/Video';

type Props = {timeline: Timeline};
// Remotion checks --props against this before the first frame, so a malformed timeline fails with the field's path
const schema = z.object({timeline: TimelineSchema});

// Size, fps and length come from the timeline that backend/creative_studio/render.py passes with --props.
const fromTimeline: CalculateMetadataFunction<Props> = ({props}) => ({
	width: props.timeline.video.width,
	height: props.timeline.video.height,
	fps: props.timeline.video.fps,
	durationInFrames: props.timeline.video.duration_frames,
});

export const Root: React.FC = () => (
	<Composition id="Kinetic" component={KineticVideo} schema={schema} defaultProps={{timeline: demo as unknown as Timeline}} calculateMetadata={fromTimeline} width={1080} height={1920} fps={30} durationInFrames={1} />
);
