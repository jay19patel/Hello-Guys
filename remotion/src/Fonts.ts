import { continueRender, delayRender, staticFile } from "remotion";

// The Studio's bundled OFL fonts (public/fonts): the same files Pillow and fpdf2 use for posters and PDFs.
const FACES: [string, string, number][] = [
  ["Jakarta", "PlusJakartaSans-ExtraBold.ttf", 800],
  ["Jakarta", "PlusJakartaSans-SemiBold.ttf", 600],
  ["Inter", "Inter-Regular.ttf", 400],
  ["Inter", "Inter-SemiBold.ttf", 600],
  ["NotoDeva", "NotoSansDevanagari-Regular.ttf", 400],
  ["NotoDeva", "NotoSansDevanagari-Bold.ttf", 700],
  ["NotoGuj", "NotoSansGujarati-Regular.ttf", 400],
  ["NotoGuj", "NotoSansGujarati-Bold.ttf", 700],
];

export const DISPLAY = "Jakarta, NotoDeva, NotoGuj, system-ui, sans-serif";
export const BODY = "Inter, NotoDeva, NotoGuj, system-ui, sans-serif";

let started = false;
export const loadFonts = () => {
  if (started || typeof document === "undefined") return;
  started = true;
  const handle = delayRender("Loading fonts");
  Promise.all(
    FACES.map(([family, file, weight]) =>
      new FontFace(family, `url(${staticFile(`fonts/${file}`)})`, { weight: String(weight) }).load().then((face) => document.fonts.add(face)),
    ),
  )
    .catch((err) => console.warn("Font load failed, using fallbacks", err)) // never block a render on a font
    .finally(() => continueRender(handle));
};

// "AI replies in *seconds*" → [{ word: "AI", mark: false }, …, { word: "seconds", mark: true }]
export const markedWords = (text: string) => {
  const out: { word: string; mark: boolean }[] = [];
  let on = false;
  for (const part of text.split(/(\*)/)) {
    if (part === "*") {
      on = !on;
      continue;
    }
    for (const word of part.split(/\s+/).filter(Boolean)) {
      // "*midnight*?" → the "?" belongs to "midnight", not a word of its own (no stray space before it)
      if (/^[^\p{L}\p{N}]+$/u.test(word) && out.length && !/\s$/.test(part.slice(0, part.indexOf(word)) || "")) {
        out[out.length - 1].word += word;
        continue;
      }
      out.push({ word, mark: on });
    }
  }
  return out;
};
