# Edit plan (`plan.json`) reference

The plan is the single source of truth for an edit. `ugc.py render` reads it; you write it.
Paths are relative to the plan file unless absolute.

```jsonc
{
  "clips": ["clips/IMG_0106.MOV", "clips/IMG_0108.MOV"],   // every source clip, any order
  "work_dir": ".ugc_work",          // transcript, wavs, captions, intermediate audio (default)

  // Kept pieces of footage, in playback order. Hard cuts between them.
  // A clip can appear several times (that's how you cut a pause or a flub out of the middle).
  "segments": [
    {"clip": "IMG_0106.MOV", "in": 0.24, "out": 4.16},
    {"clip": "IMG_0112.MOV", "in": 0.00, "out": 3.95},
    {"clip": "IMG_0112.MOV", "in": 4.72, "out": 5.70}
  ],

  // Fix transcription of names/brands. Keys are lowercase words as Whisper wrote them.
  "replacements": {"inceres": "anseris", "anseres": "anseris"},

  // Optional: force caption grouping (one string per on-screen caption, in order).
  // The word count of each string is what matters; text is re-derived from the transcript.
  // Omit to auto-chunk (1–2 words, breaks at pauses/punctuation/cuts). At 1–2 words, writing
  // these by hand is usually worth it. The word count must match the kept words exactly.
  "caption_chunks": ["this is my bank account", "just two days after"],

  // Pictures that pop on above the captions. Hard on / hard off, no animation.
  "images": [
    {"file": "img/logos.jpg", "at": {"word": "ai", "occurrence": 1}, "until": "segment_end"},
    {"file": "img/app.png",   "at": {"word": "anseris", "offset": 0.12}, "until": {"word": "planner"}},
    {"file": "img/chat.png",  "at": {"word": "broke", "offset": 0.12}, "until": {"segments": 1}}
  ],

  // Sound effects (vine boom etc.). Hit point = start of the file.
  "sfx": [
    {"file": "sfx/vine-boom.mp3", "at": {"phrase": "bank account"}},
    {"file": "sfx/vine-boom.mp3", "at": {"word": "broke", "offset": 0.12}, "gain_db": -5}
  ],

  // Optional live counter at the top (same font as captions). Each value holds until the next;
  // the last until `until` (anchor's start edge if "edge": "start", or "end").
  "counter": {
    "prefix": "net worth: ",
    "values": [
      {"text": "-$10,281", "at": {"word": "negative", "offset": 0.1}},
      {"text": "-$10,293", "at": {"word": "twelve", "offset": 0.1}}
    ],
    "until": {"word": "then", "edge": "start"}
  },

  // Optional overrides
  "resolution": [2160, 3840],   // default: first clip's size (rotation-corrected)
  "fps": 60,                    // default: 60 if source > 50 fps else 30
  "crf": 13, "x264_preset": "slow",
  "style": {"font_size": 134, "max_words": 2, "img_top_frac": 0.17}   // any key of STYLE in ugc.py
}
```

## Anchors (`at`, `until`)

Times are always resolved against the **edited timeline**, so they survive re-cutting.

| Form | Meaning |
|---|---|
| `{"word": "ai", "occurrence": 1}` | start of the Nth kept occurrence of that word |
| `{"phrase": "called me broke"}` | start of the phrase (`"edge": "end"` → end of its last word) |
| `{"word": "x", "offset": 0.12}` | shift in seconds (+ later). Whisper word starts often run ~0.1 s early |
| `{"t": 12.5}` | absolute output time |
| `{"clip": "IMG_0109.MOV", "src": 2.3}` | a moment in a source clip (must be inside a kept segment) |

`until` also accepts: `"segment_end"` (default — until the next cut), `"end"`,
`{"seconds": 1.8}`, `{"segments": 1}` (hold through the next N segments), or any anchor
(its **end** edge is used by default).

Word matching uses the normalised transcript (lowercase, punctuation stripped,
`replacements` applied), only over words that survive the cut.

## Files `ugc.py` writes to `work_dir`

- `words.json` – per clip: word timestamps + 20 ms energy map (dBFS)
- `wav/*.wav` – 16 kHz mono for transcription
- `captions.ass`, `fonts/` – caption track and the generated caption font
- `voice.wav`, `mix.wav` – levelled voice, final mix
- `*_fc.txt` – the exact ffmpeg filtergraphs (useful for debugging)
- `qc/qc_sheet.jpg` – frame grid from `ugc.py qc`
