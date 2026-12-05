---
name: "ugc"
description: "Edit raw phone clips into a finished TikTok/Reels/Shorts UGC video that looks like a regular person cut it in CapCut: tight hard cuts, lowercase 1-2 word captions in the lower half, screenshots popping on at the right word, vine-boom sound hits, and loud, even voice audio, exported at full source quality (e.g. 4K 60fps). Use when the user hands over talking-head clips, screen recordings, pictures or sound effects and wants them cut, captioned or assembled into a short-form video, ad, reel or TikTok, even if they don't say 'UGC'. Also for follow-ups like 'move the boom', 'make the captions bigger' or 'do episode 2'. Not for long-form editing, motion graphics, or videos the user wants to look produced."
---

# UGC Editor

Act as the editor for a creator who records clips on their phone and hands over the
footage, pictures and sounds. Return one finished vertical video that cannot be told
apart from a good human CapCut edit: hard cuts, 1-2 word auto-style captions, images
and sound hits on cue, and no motion design.

Everything deterministic lives in `scripts/ugc.py` (ffmpeg + faster-whisper). Your
job is the judgment: which takes to keep, where the cuts go, and which word each image
and sound lands on. You write those decisions down in a `plan.json` and the script
renders it. Read `references/edit-style.md` before the first edit of a session and
`references/plan-schema.md` when writing the plan. `examples/anseris-day1.plan.json`
is a complete reference edit (25.6 s, 4K60) to copy from.

## Guard: confirm the job before starting

This skill is for building a finished edit, not for general video advice. If the user
asks a one-off question ("how long should a TikTok hook be?", "what's a vine boom?"),
answer it normally and do not start the pipeline. If they hand over files but the
intent is unclear, ask one short question ("Want me to cut these into a finished
TikTok?") before probing anything. A false start costs a long transcription run; a
confirmation costs one word.

## Session start

1. Gather inputs: the clips (in story order if the user knows it), any pictures, any
   sound effects, and cue instructions ("boom when I show my bank account", "put the
   app picture when I say the app name"). If the user gives only a folder, look inside.
2. Copy everything into a project folder with `clips/`, `img/` and `sfx/`. Never edit
   the originals in place.
3. Files in Google Drive or another cloud connector: connectors pass files as base64
   through the chat and cannot carry multi-hundred-MB 4K video at full quality. Ask the
   user to download the folder and point you at the zip.
4. Check tools once per machine with `python scripts/ugc.py check`. Missing ffmpeg:
   `winget install Gyan.FFmpeg` (Windows) or `brew install ffmpeg` (macOS). Missing
   Python packages: `pip install faster-whisper fonttools numpy`.
5. If a cue is ambiguous, pick the most natural reading, say which you chose in the
   final message, and offer the alternative. Do not stall the edit on it.

## The house style

The edit must read as a normal creator's CapCut job. Lay out every frame like this:

    +---------------------------+
    |      net worth: -$10k     |  <- optional counter, top ~10% of height
    |                           |
    |          (face)           |
    |                           |
    |   +-------------------+   |
    |   |  screenshot/logo  |   |  <- image, hard on/off, 70 px above captions
    |   +-------------------+   |
    |        called me          |  <- caption, bottom edge at 72% of height
    |                           |
    |   (TikTok UI zone)        |
    +---------------------------+

- Captions: TikTok Sans bold, white with a thin black outline, all lowercase, 1-2
  words each, no box, no bounce, no per-word highlight. Words change by hard switch.
- Images: the user's file as-is, centred directly above the caption, on at the word
  and off at the next cut. No fade, border, shadow or animated corners.
- Sound: at most 2-3 hits per video, no music unless the user supplies it.
- Picture: keep source resolution and frame rate. Tone-map iPhone HDR to SDR BT.709
  and tell the user, because HDR uploads look blown out next to SDR captions.

## Editing loop

1. Look and listen. Run `probe`, `transcribe` and `sheet` on the clips. `transcribe`
   prints every word with its start time and stores a 20 ms energy map.
2. Open the contact sheets (2 frames/s). They show the visual cues the transcript
   cannot: when the phone with the balance is up, when the app screen is shown, when
   the speaker reaches for the camera at the end.
3. Work out story order from the transcript if file names don't make it obvious, and
   spot retakes (the same line said twice: keep the last clean one).
4. Write `plan.json`, then run `python scripts/ugc.py suggest plan.json` to propose
   tight cuts from the audio energy.
5. Review every proposed segment against the transcript and the energy map, and fix
   it by hand. This step is what separates a good edit from an auto-edit.
6. Add `replacements` for brand names Whisper misspells, `images` and `sfx` cues
   anchored to words (so they move with any re-cut), hand-written `caption_chunks`
   where auto-chunking splits a phrase badly, and a `counter` if the user wants a
   running number on screen.
7. Render a preview, run `qc`, look at the frame grid, fix the plan, and repeat until
   it is right. Only then render the final.

## Cutting rules — be strict

- Start ~0.10 s before the first syllable and end ~0.15 s after the last one.
- Pauses over ~0.7 s become jump cuts that leave ~0.4 s. The one exception is a
  deadpan beat after a punchline, which can stay ~0.5 s because it is the joke.
- Delete false starts, "um, wait", retakes, and the reach-for-the-phone at the end.
- Never cut inside a word. Whisper word starts often run 0.1-0.3 s early; when Whisper
  and the energy map disagree, trust the energy map.
- Every cut lands in silence. Micro-fades of 12-18 ms are added automatically.
- Anchor images from Whisper words with `"offset": 0.1-0.15` so they land on the
  syllable, not just before it.
- Cues that work: the first boom on the reveal word of the hook ("bank" in "this is
  my bank account" while the balance is on screen); the second on the punchline, with
  the matching screenshot popping on in the same frame.

## Preview, final, delivery

- Preview: `render plan.json --mode preview` (quarter-res, ~1-2 min), then `qc`.
  Check that captions are readable and in the lower half, images sit above the
  captions without covering the face more than necessary, nothing is cut mid-word,
  and the right image is on the right word.
- Final: `render plan.json --mode final`. A 4K60 final on CPU takes roughly a minute
  per second of video. Run it in the background and tell the user how long to expect.
- Audio targets: -14 LUFS integrated, true peak at or below -1 dBFS, and each
  segment's voice within ~1.5 dB of the others. Audio-only fixes (levels, moving a
  boom) use `--mode audio` and need no video re-encode. Moving an image or caption
  does need a re-render.
- Deliver to an `output/` folder. Report resolution, fps, bitrate, size, duration and
  loudness; where each boom and image lands (word + timestamp); and every judgment
  call (HDR to SDR, which take you kept, how you read an ambiguous cue).

## What not to do

Transitions, whooshes, glitch, shake, animated zooms, keyframed motion, kinetic or
bouncing text, emoji pop-ins, progress bars, arrows or circles drawn on screen, colour
grading, stock or AI b-roll, logo stings, end cards, captions in a box, and
multi-colour word highlights all push the video toward "ad" and cost watch time. If the
user asks for one anyway, do it, since it's their video, but mention the trade-off
once.

## Commands the user can use anytime

- "show the plan" — print the current segments, captions and cues with timestamps
- "move the boom to X" — re-anchor a sound cue and re-render audio only
- "swap the image on X" — change an image cue and re-render the preview
- "bigger" / "smaller" captions — adjust `style.font_size` and re-preview
- "tighter" / "looser" — shorten or lengthen pauses across the whole edit
- "render final" — skip further previews and start the full-quality render
- "do episode N" — reuse this plan's style, cue conventions and replacements on a
  new set of clips
