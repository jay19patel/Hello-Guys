import React from "react";
import { AbsoluteFill, Audio, Img, Series, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { BODY, DISPLAY, markedWords } from "./Fonts";
import { SoundLayer } from "./Sound";

export type Scene = { text: string; frames: number; audio: string; caption?: string; image?: string };
export type ShortProps = {
  width: number;
  height: number;
  fps: number;
  brand: { name: string; primary: string; secondary: string };
  scenes: Scene[];
  music?: string;
  sfx?: boolean;
};

const HIGHLIGHT = "#fde047"; // warm yellow reads on any blue/indigo brand gradient
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

const Background: React.FC<{ brand: ShortProps["brand"]; index: number }> = ({ brand, index }) => {
  const frame = useCurrentFrame();
  const a = interpolate(frame, [0, 300], [0, 1], clamp);
  const x1 = 20 + Math.sin(index + a * 2) * 15;
  const x2 = 80 - Math.cos(index + a * 2) * 15;
  return (
    <AbsoluteFill style={{ background: `linear-gradient(${150 + index * 20}deg, ${brand.primary}, #0b1020 70%)` }}>
      <AbsoluteFill style={{ background: `radial-gradient(circle at ${x1}% 25%, ${brand.secondary}aa, transparent 45%), radial-gradient(circle at ${x2}% 80%, ${brand.primary}cc, transparent 50%)` }} />
      <AbsoluteFill
        style={{
          backgroundImage: "linear-gradient(rgba(255,255,255,0.05) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.05) 1px, transparent 1px)",
          backgroundSize: "70px 70px",
          maskImage: "radial-gradient(circle at 50% 45%, black, transparent 70%)",
        }}
      />
      <AbsoluteFill style={{ background: "radial-gradient(circle at 50% 50%, transparent 55%, rgba(0,0,0,0.45))" }} />
    </AbsoluteFill>
  );
};

// Karaoke captions: the voiceover in 5-word chunks, the spoken word lit up.
const Captions: React.FC<{ text: string; frames: number; size: number }> = ({ text, frames, size }) => {
  const frame = useCurrentFrame();
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  const speaking = Math.max(1, frames - 15); // the last ~0.5 s is the pause between scenes
  const index = Math.min(words.length - 1, Math.floor((frame / speaking) * words.length));
  const start = Math.floor(index / 5) * 5;
  const chunk = words.slice(start, start + 5);
  const appear = interpolate(frame, [0, 6], [0, 1], clamp);
  return (
    <div style={{ position: "absolute", left: "8%", right: "8%", bottom: "17%", display: "flex", justifyContent: "center", opacity: appear }}>
      <div style={{ padding: `${size * 0.35}px ${size * 0.6}px`, borderRadius: size * 0.5, background: "rgba(11,16,32,0.62)", backdropFilter: "blur(8px)",
        fontFamily: BODY, fontWeight: 600, fontSize: size, lineHeight: 1.3, color: "rgba(255,255,255,0.75)", textAlign: "center" }}>
        {chunk.map((w, i) => (
          <span key={start + i} style={{ color: start + i === index ? HIGHLIGHT : undefined, marginRight: "0.28em" }}>{w}</span>
        ))}
      </div>
    </div>
  );
};

const SceneView: React.FC<{ scene: Scene; index: number; total: number; brand: ShortProps["brand"] }> = ({ scene, index, total, brand }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const u = Math.min(width, height) / 100;
  const exit = interpolate(frame, [scene.frames - 8, scene.frames], [1, 0], clamp);
  const drift = interpolate(frame, [0, scene.frames], [0, -u * 4]);
  const words = markedWords(scene.text);

  return (
    <AbsoluteFill>
      <Background brand={brand} index={index} />
      {scene.image ? (
        <AbsoluteFill style={{ opacity: 0.35 }}>
          <Img src={staticFile(scene.image)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        </AbsoluteFill>
      ) : null}
      <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", padding: u * 8, opacity: exit }}>
        <div style={{ fontFamily: DISPLAY, fontSize: u * 9.5, fontWeight: 800, lineHeight: 1.12, letterSpacing: -1, color: "white",
          textAlign: "center", textShadow: "0 8px 40px rgba(0,0,0,0.35)", transform: `translateY(${drift}px)` }}>
          {words.map(({ word, mark }, i) => {
            const show = spring({ frame: frame - i * 3, fps, config: { damping: 14, stiffness: 160 } });
            const sweep = interpolate(frame, [i * 3 + 8, i * 3 + 20], [0, 100], clamp);
            return (
              <span key={i} style={{ position: "relative", display: "inline-block", marginRight: "0.24em", color: mark ? HIGHLIGHT : "white",
                opacity: Math.min(1, show * 1.4), transform: `translateY(${(1 - show) * u * 5}px) scale(${0.7 + show * 0.3})` }}>
                {word}
                {mark ? <span style={{ position: "absolute", left: 0, bottom: "-0.06em", height: "0.12em", width: `${sweep}%`, borderRadius: 99, background: HIGHLIGHT }} /> : null}
              </span>
            );
          })}
        </div>
      </AbsoluteFill>
      {scene.caption ? <Captions text={scene.caption} frames={scene.frames} size={u * 3.6} /> : null}
      <div style={{ position: "absolute", left: "8%", right: "8%", bottom: "8%", height: u * 0.9, borderRadius: 99, background: "rgba(255,255,255,0.22)" }}>
        <div style={{ width: `${((index + frame / scene.frames) / total) * 100}%`, height: "100%", borderRadius: 99, background: "white" }} />
      </div>
      <div style={{ position: "absolute", top: "6%", width: "100%", textAlign: "center", color: "rgba(255,255,255,0.9)", fontFamily: DISPLAY,
        fontWeight: 600, fontSize: u * 3.2, letterSpacing: u * 0.3, textTransform: "uppercase" }}>
        {brand.name}
      </div>
      {scene.audio ? <Audio src={staticFile(scene.audio)} /> : null}
    </AbsoluteFill>
  );
};

export const Short: React.FC<ShortProps> = ({ scenes, brand, music, sfx }) => (
  <AbsoluteFill>
    <SoundLayer scenes={scenes} music={music} sfx={sfx} />
    <Series>
      {scenes.map((scene, i) => (
        <Series.Sequence key={i} durationInFrames={scene.frames}>
          <SceneView scene={scene} index={i} total={scenes.length} brand={brand} />
        </Series.Sequence>
      ))}
    </Series>
  </AbsoluteFill>
);
