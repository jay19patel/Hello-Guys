---
name: content-pack
description: One script, three matching outputs - a 1.5-3 min long video (16:9), a 45-60 s short (9:16) and an Instagram carousel (4:5) - drawn with clean UI mock-ups (terminal, checklist, flow, grid, laptop, comment card). Use for explainers, system-design lessons and SaaS launches.
---
# Content pack (long video + short + carousel)

The script is a list of **beats**. Each beat is one scene: the narrator says `say`, the screen shows `title` plus one
`visual` that SHOWS what is said. The long video uses every beat; the short uses the beats marked `short`; the
carousel makes a cover, one slide per beat that has a visual ("STEP 01"…), and the last beat as the closing slide.
So write each beat to stand on its own.

## Structure (9-14 beats, 220-380 spoken words)
1. **Hook** (beat 1, short): the pain in one picture ("Charged twice?") or a bold question ("What if one file could make videos like mine?"). Never open with the brand name.
2. **Problem / why** (1-2 beats): what goes wrong and why. A flow with a failure, or notifications that hurt.
3. **Proof / demo** (1-2 beats): a terminal run, a grid of results, a big number - only real numbers from the brief.
4. **Fix / product** (2-4 beats): how it works, step by step. Checklist, table, status steps, laptop with the app, screen wall.
5. **Recap** (1 beat): compare before/after, or a checklist of the rules.
6. **Call to action** (last beat, short, visual `comment`): one action ("Comment SKILL and I'll DM it to you").

Mark 5-7 beats `short: true` - always the first and the last - together at most 140 words (45-60 s).
`mood`: `dark` (black + glowing horizon) for at most one dramatic line ("No way."), `sky` (blue sky + clouds) for at
most two big reveal beats (the product, the result), otherwise `base`.

## Writing
- `say`: 1-3 short sentences, 5-14 words each, in the brief's language (Hindi in Devanagari reads best for Hindi voices). Spoken words only: no emojis, no markdown.
- `title`: max 7 words on screen, not a copy of `say`. Star ONE word: `Not a bug. A *design* flaw`. Tech words stay in English.
- Concrete beats clever: tool names, real screens, real numbers. Never invent prices, client names, stats or quotes.

## Visuals (write each as lines)
- `terminal`: `# ~/project`, then `$ python demo.py` (typed), then output lines.
- `question`: the question; optional 2nd line label `Interview · question 1`.
- `checklist`: `# title` optional; items `✓ good`, `✕ bad`, `- neutral`.
- `status`: `Claude is designing…`, steps, `= Deployed · live`.
- `compare`: `Without key | With key`, then `left point | right point` rows.
- `flow`: one box per line (`Client`, `Server`), `! reply lost` for a failure.
- `number`: `70%` (or `!213` = bad, red) then a label. `grid`: `1000 | 213` then a label.
- `table`: `key | value` rows, `*` in front highlights one.
- `messages`: `title | sub | BADGE`, `!` in front = alert.
- `words`: 3-5 short lines that rotate (`Not a studio.` / `Not an editor.` / `Not a team.`).
- `file`: `SKILL.md` then a few content lines. `menu`: `title | sub | new`, `*` = picked.
- `screens`: labels (`Portfolios`, `Stores`, `Landing pages`) - shows uploaded screenshots.
- `device`: app title, rows, `> I dropped it` pills - shows an uploaded screenshot.
- `brand`: name, then tagline (last word in italic). `comment`: the keyword.
- `none`: headline only (good for the hook in `sky`, or a dramatic `dark` line).

## Example (Hindi narration, English screens)
```json
{"topic": "Idempotency", "beats": [
 {"say": "पेमेंट हो गया, लेकिन ऐप पर एरर आ गया। आपने दोबारा ट्राई किया, और पैसे दो बार कट गए।", "title": "Charged *twice*?", "short": true,
  "visual": {"type": "messages", "lines": ["₹499 debited | Coffee Co. · 21:04:11", "! ₹499 debited | Coffee Co. · 21:04:19 | DUPLICATE"]}},
 {"say": "ये बग नहीं है, ये सिस्टम डिज़ाइन की गलती है। पेमेंट सर्वर पर हो चुका था, बस जवाब रास्ते में खो गया।", "title": "Not a bug. A *design* flaw", "short": true,
  "visual": {"type": "flow", "lines": ["Client", "Server", "! reply lost on the way"]}},
 {"say": "चलो, एक डेमो चलाते हैं।", "title": "One *demo*", "visual": {"type": "terminal", "lines": ["# ~/idempotency", "$ python demo.py", "SIMULATION: 1,000 payments"]}},
 {"say": "एक हज़ार पेमेंट, और हर पाँच में से एक रिप्लाई गिर जाता है। क्लाइंट रिट्राई करता है, और सर्वर हर बार नया चार्ज बना देता है।", "title": "Every retry = *new charge*", "short": true,
  "visual": {"type": "grid", "lines": ["1000 | 213", "charged more than once"]}},
 {"say": "फिक्स सिंपल है, हर पेमेंट के साथ एक यूनीक आइडेम्पोटेंसी की भेजो।", "title": "Idempotency *key*", "short": true,
  "visual": {"type": "terminal", "lines": ["# request", "POST /payments", "Idempotency-Key: pay_7f3a91"]}},
 {"say": "पूरा कोड चाहिए? कमेंट में आइडेम्पोटेंसी लिखो।", "title": "Want the *code*?", "short": true, "visual": {"type": "comment", "lines": ["idempotency"]}}
], "caption": "…", "hashtags": ["#systemdesign", "#backend"]}
```

## Caption
First line repeats the hook; 1-2 lines of value; then the call to action. 3-6 specific hashtags.
