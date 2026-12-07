"""The look of every video: palette, type scale and motion presets. This is the one source; `python -m pipeline gen`
writes it to renderer/src/theme.gen.ts so the Remotion components use the same numbers."""

PALETTE: dict[str, str] = {
    "black": "#030003",
    "orange": "#DF5C1D",
    "blue": "#2533F8",
    "beige": "#E9E5DC",
    "crimson": "#DA2C32",
    "charcoal": "#1B181D",
    "yellow": "#F5C842",
    "green": "#34C759",
    "gold": "#C9A227",
    "darkred": "#B3161D",
    "white": "#FFFFFF",
    "ink": "#111111",
    "gray": "#6B6B6B",
    # editorial: paper, newsprint ink, muted tones for charts and panels, one strong accent (the highlighter)
    "paper": "#F2EDE3",
    "newsprint": "#1E1C1A",
    "slate": "#4A5361",
    "sage": "#7D8C79",
    "sand": "#C2AD8A",
    "clay": "#A9604A",
    "marker": "#F7D046",
}
# Inline emoji in on-screen text become these Fluent 3D stickers (assets/stickers/<name>.png). Any other emoji is
# dropped, so the system (Apple) emoji font is never used.
EMOJI: dict[str, str] = {
    "⏱": "stopwatch", "🔑": "key", "📦": "package", "📁": "folder", "🌐": "globe", "❌": "cross", "💻": "laptop",
    "⚙": "gear", "🛠": "hammer", "🪄": "wand", "✨": "sparkles", "👀": "eyes", "🧠": "brain", "🎨": "palette",
    "🎬": "clapper", "🎥": "camera", "🎞": "film", "✂": "scissors", "👍": "thumbs_up", "👎": "thumbs_down",
    "💯": "hundred", "📈": "chart_up", "🔒": "lock", "👆": "pointer", "❓": "question", "🔥": "fire", "❤": "heart",
    "🤔": "thinking", "🙏": "pray", "✅": "check",
}  # fmt: skip

THEME: dict[str, object] = {
    "palette": PALETTE,
    "emoji": EMOJI,
    "fonts": {
        "sans": "Inter Tight",
        "serif": "Playfair Display",
        "display": "Bebas Neue",
        "devanagari": "Noto Sans Devanagari",  # Hindi scripts: the Latin fonts have no Devanagari letters
        "body": "Source Serif 4",  # editorial body text
    },
    # sizes are fractions of min(width, height), so 16:9 and 9:16 get the same type size
    "type": {
        "lead": {"size": 0.034, "weight": 400, "tracking": "-0.03em"},
        "hero": {"size": 0.088, "weight": 800, "tracking": "-0.045em"},
        "sub": {"size": 0.034, "weight": 400, "tracking": "-0.03em"},
        "caption": {"size": 0.03, "weight": 600, "tracking": "-0.02em"},
        "card": {"size": 0.06, "weight": 800, "tracking": "-0.04em"},
        "boldWeight": 800,
        "serifScale": 1.1,
        "serifWeight": 500,  # a text-weight italic next to the sans reads editorial; 900 reads as a poster
        "lineHeight": 1.06,
        "lineHeightDevanagari": 1.4,  # vowel signs above and below the line need room
        "bgWord": 0.55,
        "bgWordOpacity": 0.15,
        "watermark": 0.026,
        "pill": 0.026,
        "verticalBoost": 1.3,  # 9:16 has twice the height: text can be bigger (fit still caps it)
    },
    # bgImageTint: how much of the scene colour lies over a background picture, so text on it stays readable
    "layout": {"safe": 0.05, "gap": 0.018, "stickerSize": 0.15, "bgImageTint": 0.55, "bgImageZoom": 0.08},
    # durations in frames at 30 fps (the renderer rescales for other rates)
    "motion": {
        "wordIn": {"frames": 8, "blur": 10, "y": 8, "lead": 3},  # starts `lead` frames before the word is said, so a strong focus-pull is sharp on the beat instead of lagging
        "ghost": {"frames": 6, "opacity": 0, "blur": 0},  # off: a blurred gray preview of the next word looks smeared
        "accent": {"frames": 6},
        "highlight": {"frames": 5, "pop": 1.08},
        "strike": {"delay": 3, "frames": 6},
        "serif": {"frames": 10, "scaleFrom": 0.96, "blur": 10},
        "marker": {"delay": 3, "frames": 8, "opacity": 0.9},  # highlighter stroke under a *bold* word
        "cardSpring": {"damping": 14, "stiffness": 180, "mass": 1},
        "stickerSpring": {"damping": 9, "stiffness": 170, "mass": 0.9},
        "float": {"amplitude": 4, "period": 60},
        "bob": {"amplitude": 6, "period": 90},
        "talk": 4,  # frames per mouth open / closed while the presenter speaks
        "faceSwap": {"frames": 8, "squash": 0.94},  # a new expression lands with a small squash
        "window": {"frames": 10, "scaleFrom": 0.95},
        "stagger": 8,
        "typingCps": 25,
        "exit": 6,
        "camera": 0.035,  # each scene pushes in this much over its length, so the frame is never still
        "glow": {"opacity": 0.16, "period": 240, "vignette": 0.3},  # a soft light drifting over flat colour
        "crossfade": 5,
        "wipe": 12,
    },
    # the editorial style: paper on a desk. Sizes are fractions of the text unit, like `type`.
    "editorial": {
        "hero": {"size": 0.1, "weight": 400, "tracking": "0.005em", "font": "display"},  # condensed headline
        "lead": {"size": 0.036, "weight": 500, "tracking": "-0.005em", "font": "body"},
        "sub": {"size": 0.036, "weight": 400, "tracking": "-0.005em", "font": "body"},
        "caption": {"size": 0.03, "weight": 600, "tracking": "0.01em", "font": "body"},
        "card": {"size": 0.05, "weight": 400, "tracking": "0.005em", "font": "display"},
        "lineHeight": 1.12,
        "accent": "marker",  # strokes: the highlighter, underlines, chart highlights
        "text": "clay",  # coloured words on light paper (yellow text would not read)
        "grain": 0.16,  # overlay strength of the film grain
        "paper": 0.7,  # how strongly the paper texture shows
        "tilt": 1.6,  # max degrees a cut-out leans
        "shadow": "0 2px 3px rgba(40,30,20,.18), 0 14px 28px rgba(40,30,20,.22)",
    },
    "shadow": {"window": "0 30px 60px rgba(0,0,0,.25)", "card": "0 18px 40px rgba(0,0,0,.22)", "radius": 12},
}
