# The house style: "a regular person edited this in CapCut"

The goal is an edit a viewer reads as human and native to TikTok/Reels: talking head,
hard cuts, auto-captions, a couple of meme sound hits, a screenshot popping on.
Anything that looks *designed* (motion graphics, animated text, swooshes, color grades)
reads as an ad or as AI and kills watch time. The numbers below are the ones used in the
reference edit (Anseris "Day 1", 25.6 s, 4K60) and are baked into `STYLE` in `ugc.py`.

## Cuts
- Hard cuts only. No transitions, no zoom/punch animation, no speed ramps.
- Start ~0.10 s before the first syllable, end ~0.15 s after the last one.
- Pauses inside a clip: keep up to ~0.4–0.6 s (a natural beat). Anything longer becomes a
  jump cut that leaves ~0.4 s. Exception: a deadpan beat right after a punchline can stay
  ~0.5 s — it is the joke.
- Flubs/retakes: keep the **last clean take** of a line; cut everything before it.
- Never cut inside a word. Check the energy map, not just Whisper's timestamps
  (Whisper word *starts* are often 0.1–0.3 s early, especially the first word of a clip).
- "Seamless" = every cut lands in silence + 12–18 ms audio micro-fades (automatic).
- Typical result: 25–40 s for a 4-clip story.

## Captions (TikTok auto-caption look)
- Font: TikTok Sans, bold weight (generated from the bundled variable font).
- White fill, thin black outline (7 px at 4K), no shadow, no box, no per-word highlight,
  no pop/bounce. Words change by hard switch.
- **all lowercase**, commas/periods removed, keep `?`, `$200`, `30`, apostrophes.
- **1–2 words per caption** (≤ 18 characters, one line); 2 is the norm, 1 for a punch word
  ("cooked", "parlay") or where pairing would split a phrase badly. Break at pauses,
  punctuation and cuts. Don't end a caption on a dangling "a"/"the"/"my" when avoidable —
  write `caption_chunks` by hand if the auto-chunking reads awkwardly (it often does at 2 words).
- Position: horizontally centred, bottom edge of text at 72 % of frame height — the lower
  half, but above TikTok's caption/UI zone. Font 134 px at 2160 wide (scales with width).
- Each caption stays up until the next one starts (if the gap < 0.6 s), else +0.2 s.
- Brand names spelled right (use `replacements`).

## Images
- Placed directly above the captions: bottom edge = caption top − 70 px, centred.
- Width: 1560 px for wide images (logos, App Store cards), 1460 px for tall screenshots
  (at 2160 wide); capped so the image never rises above 12 % of frame height.
- Hard on at the word, hard off (default: at the next cut). No fade, border, shadow or
  rounded-corner animation. Use the user's file as-is.
- Typical cues: first mention of "AI" → AI logos; the app name → app/App Store card;
  the app's verdict → the screenshot of that verdict.

## Live counter (optional, e.g. "net worth: -$10,281")
- Same font, size and outline as the captions, top-centred, top edge at ~10.5 % of frame height.
- Hard switch to the new value on the word where the money is said (amount word, +0.1 s).
  No count-up animation, no colour change.
- Starts when the first value is said; disappears (hard off) where the user says, e.g. when
  the topic changes. Raise `img_top_frac` to ~0.17 so tall images don't collide with it.

## Sound
- No music unless the user supplies it (they often add a trending sound in the app later).
- SFX (vine boom): start of the file on the beat — usually the reveal word. 2–3 per video
  max. −5 dB relative to a −12 LUFS boom file, trimmed to 2.4 s with a fade from 1.6 s.
- Voice chain: per-segment gain to −16 LUFS → 70 Hz high-pass → gentle compressor
  (2.5:1 at −22 dB) → re-measure and re-level every segment (spread target < 1.5 dB).
- Master: −14 LUFS integrated (TikTok/Reels), true peak ≤ −1 dBFS via limiter.

## Picture / delivery
- Keep source resolution and frame rate (iPhone: 2160×3840 @ 60).
- iPhone HDR (HLG / Dolby Vision) → tone-map to SDR BT.709. HDR uploads look blown out on
  TikTok/IG and SDR overlays/captions would not match. Tell the user this was done.
- H.264 High, CRF 13, preset slow, yuv420p, BT.709 tags, AAC 320 kbps 48 kHz, +faststart.
  ≈ 115–120 Mbps at 4K60 — well above what TikTok re-encodes to, so no visible loss.

## What NOT to do (signs of AI/motion-design editing)
Transitions, whooshes, glitch, shake, animated zooms, keyframed motion, kinetic or bouncing
text, emoji pop-ins, progress bars, arrows/circles drawn on screen, color grading, stock or
AI b-roll, logo stings, end cards, captions in a box, multi-colour word highlights.
