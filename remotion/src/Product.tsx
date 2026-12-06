import React from "react";
import { AbsoluteFill, Audio, Img, Series, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { BODY, DISPLAY, markedWords } from "./Fonts";
import { SoundLayer } from "./Sound";

// SaaS / enterprise product explainer: hook → problem → features (with an app mockup) → stat → quote → CTA.
export type ProductScene = {
  type: "hook" | "problem" | "feature" | "stat" | "quote" | "cta";
  text: string;
  sub: string[];
  value?: string;
  frames: number;
  audio: string;
  shot?: string; // a real screenshot for feature scenes (else a generic dashboard)
};
export type ProductProps = {
  width: number;
  height: number;
  fps: number;
  brand: { name: string; primary: string; secondary: string; contact?: string };
  product: string;
  scenes: ProductScene[];
  logo?: string;
  music?: string;
  sfx?: boolean;
};

export const CLICK_AT = 34; // frame inside a feature scene where the cursor clicks (also the click sound)

const FONT = BODY;
const INK = "#f8fafc";
const MUTED = "rgba(226,232,240,0.72)";

const useEnter = (delay = 0) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return spring({ frame: frame - delay, fps, config: { damping: 200 } });
};

const Background: React.FC<{ primary: string; secondary: string }> = ({ primary, secondary }) => {
  const frame = useCurrentFrame();
  const x = interpolate(frame, [0, 400], [25, 75], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ background: `radial-gradient(circle at ${x}% 15%, ${primary}66, transparent 55%), radial-gradient(circle at 85% 95%, ${secondary}4d, transparent 50%), #0b1020` }}>
      <AbsoluteFill
        style={{
          backgroundImage: "linear-gradient(rgba(255,255,255,0.045) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.045) 1px, transparent 1px)",
          backgroundSize: "64px 64px",
          maskImage: "radial-gradient(circle at 50% 40%, black, transparent 75%)",
        }}
      />
    </AbsoluteFill>
  );
};

const Eyebrow: React.FC<{ label: string; color: string; size: number }> = ({ label, color, size }) => {
  const t = useEnter();
  return (
    <div style={{ display: "inline-flex", alignItems: "center", gap: size * 0.4, padding: `${size * 0.35}px ${size * 0.8}px`, borderRadius: 999,
      border: `1px solid ${color}80`, background: `${color}26`, color: INK, fontFamily: FONT, fontSize: size, fontWeight: 600, letterSpacing: 1, opacity: t }}>
      <span style={{ width: size * 0.45, height: size * 0.45, borderRadius: 99, background: color, boxShadow: `0 0 ${size}px ${color}` }} />
      {label}
    </div>
  );
};

const Words: React.FC<{ text: string; size: number; delay?: number; align?: "left" | "center"; accent?: string }> = ({ text, size, delay = 0, align = "center", accent = "#38bdf8" }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <div style={{ fontFamily: DISPLAY, fontSize: size, fontWeight: 800, lineHeight: 1.12, color: INK, textAlign: align, letterSpacing: -0.5 }}>
      {markedWords(text).map(({ word, mark }, i) => {
        const t = spring({ frame: frame - delay - i * 2.5, fps, config: { damping: 200 } });
        return (
          <span key={i} style={{ display: "inline-block", marginRight: "0.26em", opacity: t, transform: `translateY(${(1 - t) * size * 0.4}px)`,
            ...(mark ? { background: `linear-gradient(135deg, ${accent}, #a78bfa)`, WebkitBackgroundClip: "text", color: "transparent" } : {}) }}>
            {word}
          </span>
        );
      })}
    </div>
  );
};

const Hook: React.FC<{ s: ProductScene; p: ProductProps; u: number }> = ({ s, p, u }) => {
  const subT = useEnter(12);
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", padding: u * 8, gap: u * 4, flexDirection: "column" }}>
      {p.logo ? <Img src={staticFile(p.logo)} style={{ height: u * 9, maxWidth: u * 40, objectFit: "contain", opacity: subT }} /> : null}
      <Eyebrow label={p.product} color={p.brand.primary} size={u * 2.6} />
      <Words text={s.text} size={u * 8.5} />
      {s.sub[0] ? <div style={{ fontFamily: FONT, color: MUTED, fontSize: u * 3.6, textAlign: "center", opacity: subT }}>{s.sub[0]}</div> : null}
    </AbsoluteFill>
  );
};

const Problem: React.FC<{ s: ProductScene; p: ProductProps; u: number }> = ({ s, u }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <AbsoluteFill style={{ justifyContent: "center", padding: u * 8, gap: u * 4, flexDirection: "column" }}>
      <Words text={s.text} size={u * 6.8} align="left" />
      <div style={{ display: "flex", flexDirection: "column", gap: u * 2.2 }}>
        {s.sub.map((line, i) => {
          const t = spring({ frame: frame - 10 - i * 8, fps, config: { damping: 200 } });
          const strike = interpolate(frame, [26 + i * 8, 40 + i * 8], [0, 100], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
          return (
            <div key={i} style={{ display: "flex", alignItems: "center", gap: u * 2, opacity: t, transform: `translateX(${(1 - t) * -u * 6}px)` }}>
              <span style={{ width: u * 4.4, height: u * 4.4, borderRadius: u, background: "rgba(248,113,113,0.16)", color: "#f87171", display: "grid", placeItems: "center", fontSize: u * 2.8, fontWeight: 800, flexShrink: 0 }}>✕</span>
              <span style={{ position: "relative", fontFamily: FONT, color: MUTED, fontSize: u * 3.6 }}>
                {line}
                <span style={{ position: "absolute", left: 0, top: "52%", height: Math.max(2, u * 0.35), width: `${strike}%`, background: "#f87171", borderRadius: 4 }} />
              </span>
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

// A generic dashboard so any product's feature has something credible on screen.
const AppMock: React.FC<{ p: ProductProps; w: number; label: string }> = ({ p, w, label }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = spring({ frame: frame - 6, fps, config: { damping: 200 } });
  const toast = spring({ frame: frame - CLICK_AT - 2, fps, config: { damping: 14, stiffness: 120 } });
  const k = w / 100;
  const bars = [42, 66, 51, 80, 63, 92, 74];
  const count = (to: number) => Math.round(interpolate(frame, [10, 50], [0, to], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }));
  const skel = (width: string, h = k * 1.6) => <div style={{ width, height: h, borderRadius: k, background: "rgba(255,255,255,0.12)" }} />;
  return (
    <div style={{ position: "relative", width: w, opacity: t, transform: `translateY(${(1 - t) * k * 10}px) scale(${0.96 + t * 0.04})` }}>
      <div style={{ borderRadius: k * 3, overflow: "hidden", background: "#111a33", border: "1px solid rgba(255,255,255,0.12)", boxShadow: `0 ${k * 6}px ${k * 18}px rgba(0,0,0,0.45), 0 0 ${k * 20}px ${p.brand.primary}33` }}>
        <div style={{ height: k * 6, display: "flex", alignItems: "center", gap: k * 1.4, padding: `0 ${k * 3}px`, background: "rgba(255,255,255,0.05)" }}>
          {["#f87171", "#fbbf24", "#34d399"].map((c) => <span key={c} style={{ width: k * 1.8, height: k * 1.8, borderRadius: 99, background: c }} />)}
          <span style={{ marginLeft: k * 3, fontFamily: FONT, fontSize: k * 2.4, color: MUTED }}>{p.product}</span>
        </div>
        <div style={{ display: "flex", height: w * 0.58 }}>
          <div style={{ width: "22%", padding: k * 3, display: "flex", flexDirection: "column", gap: k * 2.2, borderRight: "1px solid rgba(255,255,255,0.08)" }}>
            <div style={{ height: k * 3, width: "70%", borderRadius: k, background: p.brand.primary }} />
            {skel("90%")}{skel("75%")}{skel("85%")}{skel("60%")}
          </div>
          <div style={{ flex: 1, padding: k * 3.4, display: "flex", flexDirection: "column", gap: k * 3 }}>
            <div style={{ display: "flex", gap: k * 2.4 }}>
              {[["Leads", count(1284)], ["Saved hrs", count(312)], ["Uptime %", count(99)]].map(([name, v]) => (
                <div key={name as string} style={{ flex: 1, padding: k * 2.4, borderRadius: k * 2, background: "rgba(255,255,255,0.06)" }}>
                  <div style={{ fontFamily: FONT, fontSize: k * 2, color: MUTED }}>{name}</div>
                  <div style={{ fontFamily: FONT, fontSize: k * 4.2, fontWeight: 800, color: INK }}>{(v as number).toLocaleString("en-IN")}</div>
                </div>
              ))}
            </div>
            <div style={{ flex: 1, display: "flex", alignItems: "flex-end", gap: k * 2, padding: k * 2, borderRadius: k * 2, background: "rgba(255,255,255,0.04)" }}>
              {bars.map((b, i) => {
                const g = spring({ frame: frame - 14 - i * 3, fps, config: { damping: 200 } });
                return <div key={i} style={{ flex: 1, height: `${b * g}%`, borderRadius: k, background: i === 5 ? p.brand.primary : `${p.brand.secondary}99` }} />;
              })}
            </div>
          </div>
        </div>
      </div>
      <div style={{ position: "absolute", right: -k * 3, bottom: -k * 4, maxWidth: w * 0.7, display: "flex", alignItems: "center", gap: k * 1.8,
        padding: `${k * 2.2}px ${k * 3}px`, borderRadius: k * 2.4, background: INK, color: "#0b1020", fontFamily: FONT, fontSize: k * 2.8, fontWeight: 700,
        boxShadow: "0 12px 40px rgba(0,0,0,0.35)", opacity: toast, transform: `translateY(${(1 - toast) * k * 8}px)` }}>
        <span style={{ width: k * 3.6, height: k * 3.6, borderRadius: 99, background: "#22c55e", color: "white", display: "grid", placeItems: "center", fontSize: k * 2.2, flexShrink: 0 }}>✓</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}</span>
      </div>
      <Cursor k={k} x={74} y={62} color={p.brand.secondary} />
    </div>
  );
};

// A pointer that glides to the target and clicks, with a ripple: the "someone is using it" moment of SaaS demos.
const Cursor: React.FC<{ k: number; x: number; y: number; color: string }> = ({ k, x, y, color }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const move = spring({ frame: frame - 8, fps, config: { damping: 18, stiffness: 70 } });
  const left = interpolate(move, [0, 1], [92, x]);
  const top = interpolate(move, [0, 1], [96, y]);
  const press = frame >= CLICK_AT && frame < CLICK_AT + 5 ? 0.82 : 1;
  const ripple = interpolate(frame, [CLICK_AT, CLICK_AT + 16], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <div style={{ position: "absolute", left: `${left}%`, top: `${top}%`, pointerEvents: "none", opacity: interpolate(frame, [4, 10], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) }}>
      {frame >= CLICK_AT ? (
        <div style={{ position: "absolute", left: -k * 6 * ripple, top: -k * 6 * ripple, width: k * 12 * ripple, height: k * 12 * ripple, borderRadius: 999,
          border: `${Math.max(2, k * 0.5)}px solid ${color}`, opacity: 1 - ripple }} />
      ) : null}
      <svg width={k * 5} height={k * 5} viewBox="0 0 24 24" style={{ transform: `scale(${press})`, transformOrigin: "0 0", filter: "drop-shadow(0 4px 8px rgba(0,0,0,0.45))" }}>
        <path d="M3 2l7.5 19 2.6-7.9L21 10.5z" fill="white" stroke="#0b1020" strokeWidth="1.4" strokeLinejoin="round" />
      </svg>
    </div>
  );
};

const Screen: React.FC<{ p: ProductProps; w: number; src: string; label: string; frames: number }> = ({ p, w, src, label, frames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const t = spring({ frame: frame - 4, fps, config: { damping: 22, stiffness: 80 } });
  const toast = spring({ frame: frame - CLICK_AT - 2, fps, config: { damping: 14, stiffness: 120 } });
  const zoom = interpolate(frame, [0, frames], [1, 1.07]);
  const k = w / 100;
  return (
    <div style={{ position: "relative", width: w, perspective: k * 260 }}>
      <div style={{ transform: `rotateX(${interpolate(t, [0, 1], [18, 5])}deg) rotateY(${interpolate(t, [0, 1], [-8, 0])}deg) scale(${0.9 + t * 0.1})`,
        opacity: t, transformOrigin: "50% 100%", borderRadius: k * 2.4, overflow: "hidden", background: "#111a33", border: "1px solid rgba(255,255,255,0.14)",
        boxShadow: `0 ${k * 8}px ${k * 22}px rgba(0,0,0,0.5), 0 0 ${k * 22}px ${p.brand.primary}40` }}>
        <div style={{ height: k * 5.5, display: "flex", alignItems: "center", gap: k * 1.3, padding: `0 ${k * 2.6}px`, background: "rgba(255,255,255,0.06)" }}>
          {["#f87171", "#fbbf24", "#34d399"].map((c) => <span key={c} style={{ width: k * 1.6, height: k * 1.6, borderRadius: 99, background: c }} />)}
          <span style={{ marginLeft: k * 3, padding: `${k * 0.6}px ${k * 3}px`, borderRadius: 99, background: "rgba(255,255,255,0.08)", fontFamily: FONT, fontSize: k * 2.1, color: MUTED }}>
            {p.product.toLowerCase().replace(/\s+/g, "")}.app
          </span>
        </div>
        <div style={{ aspectRatio: "16 / 10", overflow: "hidden" }}>
          <Img src={staticFile(src)} style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "top", transform: `scale(${zoom})`, transformOrigin: "55% 40%" }} />
        </div>
      </div>
      <Cursor k={k} x={56} y={48} color={p.brand.secondary} />
      <div style={{ position: "absolute", right: -k * 2, bottom: -k * 4, maxWidth: w * 0.72, display: "flex", alignItems: "center", gap: k * 1.8,
        padding: `${k * 2.2}px ${k * 3}px`, borderRadius: k * 2.4, background: INK, color: "#0b1020", fontFamily: FONT, fontSize: k * 2.8, fontWeight: 700,
        boxShadow: "0 12px 40px rgba(0,0,0,0.35)", opacity: toast, transform: `translateY(${(1 - toast) * k * 8}px)` }}>
        <span style={{ width: k * 3.6, height: k * 3.6, borderRadius: 99, background: "#22c55e", color: "white", display: "grid", placeItems: "center", fontSize: k * 2.2, flexShrink: 0 }}>✓</span>
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}</span>
      </div>
    </div>
  );
};

const Feature: React.FC<{ s: ProductScene; p: ProductProps; u: number; index: number }> = ({ s, p, u, index }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const portrait = height >= width;
  const text = (
    <div style={{ display: "flex", flexDirection: "column", gap: u * 2.6, flex: portrait ? undefined : 1 }}>
      <div style={{ fontFamily: FONT, color: p.brand.secondary, fontSize: u * 2.4, fontWeight: 700, letterSpacing: 2, textTransform: "uppercase" }}>Feature {index}</div>
      <Words text={s.text} size={u * (portrait ? 6.4 : 5.2)} align="left" />
      {s.sub.map((line, i) => {
        const t = spring({ frame: frame - 12 - i * 6, fps, config: { damping: 200 } });
        return (
          <div key={i} style={{ display: "flex", gap: u * 1.6, alignItems: "flex-start", opacity: t }}>
            <span style={{ color: p.brand.secondary, fontSize: u * 3, fontWeight: 800 }}>✓</span>
            <span style={{ fontFamily: FONT, color: MUTED, fontSize: u * 3.2, lineHeight: 1.3 }}>{line}</span>
          </div>
        );
      })}
    </div>
  );
  return (
    <AbsoluteFill style={{ padding: u * 7, gap: u * 6, justifyContent: "center", alignItems: portrait ? "stretch" : "center", flexDirection: portrait ? "column" : "row" }}>
      {text}
      <div style={{ display: "flex", justifyContent: "center", flex: portrait ? undefined : 1.2 }}>
        {s.shot ? (
          <Screen p={p} w={portrait ? width - u * 14 : width * 0.5} src={s.shot} label={s.sub[0] || s.text} frames={s.frames} />
        ) : (
          <AppMock p={p} w={portrait ? width - u * 14 : width * 0.48} label={s.sub[0] || s.text} />
        )}
      </div>
    </AbsoluteFill>
  );
};

const Stat: React.FC<{ s: ProductScene; p: ProductProps; u: number }> = ({ s, p, u }) => {
  const frame = useCurrentFrame();
  const raw = s.value || "";
  const m = raw.match(/^([^\d]*)([\d][\d,.]*)(.*)$/);
  let shown = raw;
  if (m) {
    const target = parseFloat(m[2].replace(/,/g, ""));
    const decimals = (m[2].split(".")[1] || "").length;
    const now = interpolate(frame, [4, 40], [0, target], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
    shown = `${m[1]}${now.toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}${m[3]}`;
  }
  const t = useEnter();
  const subT = useEnter(18);
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", padding: u * 8, gap: u * 3, flexDirection: "column" }}>
      <div style={{ fontFamily: DISPLAY, fontSize: u * 22, fontWeight: 800, lineHeight: 1, letterSpacing: -2, transform: `scale(${0.85 + t * 0.15})`,
        background: `linear-gradient(135deg, ${INK}, ${p.brand.secondary})`, WebkitBackgroundClip: "text", color: "transparent" }}>{shown}</div>
      <Words text={s.text} size={u * 5} delay={8} />
      {s.sub[0] ? <div style={{ fontFamily: FONT, color: MUTED, fontSize: u * 2.8, opacity: subT }}>{s.sub[0]}</div> : null}
    </AbsoluteFill>
  );
};

const Quote: React.FC<{ s: ProductScene; p: ProductProps; u: number }> = ({ s, p, u }) => {
  const t = useEnter();
  const subT = useEnter(14);
  return (
    <AbsoluteFill style={{ justifyContent: "center", padding: u * 9, gap: u * 3, flexDirection: "column" }}>
      <div style={{ fontFamily: "Georgia, serif", fontSize: u * 20, lineHeight: 0.6, color: p.brand.primary, opacity: t }}>“</div>
      <div style={{ fontFamily: FONT, fontSize: u * 5.4, fontWeight: 600, lineHeight: 1.3, color: INK, fontStyle: "italic", opacity: t, transform: `translateY(${(1 - t) * u * 3}px)` }}>{s.text}</div>
      {s.sub[0] ? <div style={{ fontFamily: FONT, fontSize: u * 3, color: MUTED, opacity: subT }}>— {s.sub[0]}</div> : null}
    </AbsoluteFill>
  );
};

const Cta: React.FC<{ s: ProductScene; p: ProductProps; u: number }> = ({ s, p, u }) => {
  const frame = useCurrentFrame();
  const t = useEnter();
  const buttonT = useEnter(16);
  const contactT = useEnter(22);
  const pulse = 1 + Math.sin(frame / 6) * 0.025;
  return (
    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", padding: u * 8, gap: u * 4, flexDirection: "column" }}>
      {p.logo ? <Img src={staticFile(p.logo)} style={{ height: u * 12, maxWidth: u * 50, objectFit: "contain", opacity: t }} /> : null}
      <div style={{ fontFamily: DISPLAY, fontSize: u * 11, fontWeight: 800, letterSpacing: -1.5, opacity: t,
        background: `linear-gradient(135deg, ${INK} 30%, ${p.brand.secondary})`, WebkitBackgroundClip: "text", color: "transparent" }}>{p.product}</div>
      <Words text={s.text} size={u * 5.4} delay={6} />
      <div style={{ marginTop: u * 2, padding: `${u * 2.6}px ${u * 6}px`, borderRadius: 999, background: p.brand.primary, color: "white", fontFamily: FONT,
        fontSize: u * 3.8, fontWeight: 800, boxShadow: `0 0 ${u * 8}px ${p.brand.primary}aa`, transform: `scale(${pulse})`, opacity: buttonT }}>
        {s.sub[0] || "Book a demo"}
      </div>
      {p.brand.contact ? <div style={{ fontFamily: FONT, fontSize: u * 2.8, color: MUTED, opacity: contactT }}>{p.brand.contact}</div> : null}
    </AbsoluteFill>
  );
};

const SceneView: React.FC<{ s: ProductScene; p: ProductProps; index: number; featureNo: number }> = ({ s, p, index, featureNo }) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const u = Math.min(width, height) / 100; // 1 unit = 1% of the short side: one layout for 9:16, 1:1 and 16:9
  const exit = interpolate(frame, [s.frames - 8, s.frames], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const total = p.scenes.length;
  const body = {
    hook: <Hook s={s} p={p} u={u} />,
    problem: <Problem s={s} p={p} u={u} />,
    feature: <Feature s={s} p={p} u={u} index={featureNo} />,
    stat: <Stat s={s} p={p} u={u} />,
    quote: <Quote s={s} p={p} u={u} />,
    cta: <Cta s={s} p={p} u={u} />,
  }[s.type] ?? <Hook s={s} p={p} u={u} />;
  return (
    <AbsoluteFill>
      <Background primary={p.brand.primary} secondary={p.brand.secondary} />
      <AbsoluteFill style={{ opacity: exit }}>{body}</AbsoluteFill>
      <div style={{ position: "absolute", top: 0, left: 0, height: Math.max(4, u * 0.6), width: `${((index + frame / s.frames) / total) * 100}%`, background: `linear-gradient(90deg, ${p.brand.primary}, ${p.brand.secondary})` }} />
      <div style={{ position: "absolute", left: u * 5, bottom: u * 4, fontFamily: FONT, fontSize: u * 2.4, fontWeight: 700, letterSpacing: 2, color: "rgba(255,255,255,0.55)", textTransform: "uppercase" }}>{p.brand.name}</div>
      {s.audio ? <Audio src={staticFile(s.audio)} /> : null}
    </AbsoluteFill>
  );
};

export const Product: React.FC<ProductProps> = (props) => {
  let features = 0;
  const clicks: number[] = [];
  props.scenes.reduce((start, s) => {
    if (s.type === "feature") clicks.push(start + CLICK_AT);
    return start + s.frames;
  }, 0);
  return (
    <AbsoluteFill>
    <SoundLayer scenes={props.scenes} music={props.music} sfx={props.sfx} clicks={clicks} />
    <Series>
      {props.scenes.map((s, i) => {
        if (s.type === "feature") features += 1;
        return (
          <Series.Sequence key={i} durationInFrames={s.frames}>
            <SceneView s={s} p={props} index={i} featureNo={features} />
          </Series.Sequence>
        );
      })}
    </Series>
    </AbsoluteFill>
  );
};
