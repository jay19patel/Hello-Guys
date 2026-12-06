import React from "react";
import { Composition } from "remotion";
import { loadFonts } from "./Fonts";
import { Product, ProductProps } from "./Product";
import { Short, ShortProps } from "./Short";

loadFonts(); // the bundled fonts (public/fonts, or the render job's copy): without this, text falls back to system fonts

// Python (creative_studio/render.py) passes the real props with --props; these only drive `npm run studio` previews.
const sample: ShortProps = {
  width: 1080,
  height: 1920,
  fps: 30,
  brand: { name: "Hello Guys", primary: "#4f46e5", secondary: "#0ea5e9" },
  scenes: [
    { text: "Your website, but *smarter*", frames: 90, audio: "", caption: "What if your website answered every lead for you?" },
    { text: "AI answers every lead in *seconds*", frames: 90, audio: "", caption: "Our AI replies on WhatsApp and your site, day and night." },
    { text: "Book a *free* call today", frames: 90, audio: "", caption: "Book a free call and see it on your own leads." },
  ],
};

const productSample: ProductProps = {
  width: 1080,
  height: 1920,
  fps: 30,
  brand: { name: "Hello Guys", primary: "#4f46e5", secondary: "#0ea5e9", contact: "hello@example.com" },
  product: "LeadPilot",
  scenes: [
    { type: "hook", text: "Your sales team is *drowning* in leads", sub: ["There is a better way"], frames: 90, audio: "" },
    { type: "problem", text: "Sound familiar?", sub: ["Leads wait hours for a reply", "Follow-ups slip through", "No idea what works"], frames: 105, audio: "" },
    { type: "feature", text: "Replies in seconds, 24/7", sub: ["AI answers on WhatsApp and web", "Books meetings itself"], frames: 105, audio: "" },
    { type: "stat", text: "faster first response", sub: ["across 40 teams"], value: "12x", frames: 75, audio: "" },
    { type: "quote", text: "We closed 30% more deals in the first month.", sub: ["Priya, Head of Sales"], frames: 90, audio: "" },
    { type: "cta", text: "See it on your own leads", sub: ["Book a free demo"], frames: 90, audio: "" },
  ],
};

const fromScenes = ({ props }: { props: { width: number; height: number; fps: number; scenes: { frames: number }[] } }) => ({
  width: props.width,
  height: props.height,
  fps: props.fps,
  durationInFrames: Math.max(1, props.scenes.reduce((sum, s) => sum + s.frames, 0)),
});

export const Root: React.FC = () => (
  <>
  <Composition
    id="Short"
    component={Short}
    defaultProps={sample}
    width={sample.width}
    height={sample.height}
    fps={sample.fps}
    durationInFrames={1}
    calculateMetadata={fromScenes}
  />
  <Composition
    id="Product"
    component={Product}
    defaultProps={productSample}
    width={productSample.width}
    height={productSample.height}
    fps={productSample.fps}
    durationInFrames={1}
    calculateMetadata={fromScenes}
  />
  </>
);
