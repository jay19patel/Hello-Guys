import React from "react";
import { Audio, Sequence, interpolate, staticFile, useVideoConfig } from "remotion";

type Timed = { frames: number; audio: string };
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

// Music bed (quieter under the voiceover, faded in and out), a whoosh on every cut, and clicks where the cursor clicks.
export const SoundLayer: React.FC<{ scenes: Timed[]; music?: string; sfx?: boolean; clicks?: number[] }> = ({ scenes, music, sfx, clicks = [] }) => {
  const { durationInFrames } = useVideoConfig();
  const starts: number[] = [];
  let t = 0;
  for (const s of scenes) {
    starts.push(t);
    t += s.frames;
  }
  const voiced = (f: number) => {
    const i = starts.findIndex((st, k) => f >= st && f < st + scenes[k].frames);
    return i >= 0 && Boolean(scenes[i].audio);
  };
  return (
    <>
      {music ? (
        <Audio
          src={staticFile(music)}
          loop
          volume={(f) => {
            const fade = Math.min(interpolate(f, [0, 20], [0, 1], clamp), interpolate(f, [durationInFrames - 45, durationInFrames], [1, 0], clamp));
            return (voiced(f) ? 0.12 : 0.38) * fade;
          }}
        />
      ) : null}
      {sfx
        ? starts.slice(1).map((st, i) => (
            <Sequence key={`w${i}`} from={Math.max(0, st - 6)} durationInFrames={20}>
              <Audio src={staticFile("whoosh.mp3")} volume={0.6} />
            </Sequence>
          ))
        : null}
      {sfx
        ? clicks.map((f, i) => (
            <Sequence key={`c${i}`} from={f} durationInFrames={8}>
              <Audio src={staticFile("click.mp3")} volume={0.7} />
            </Sequence>
          ))
        : null}
    </>
  );
};
