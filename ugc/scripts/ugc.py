#!/usr/bin/env python3
"""
ugc.py - "regular CapCut editor" UGC pipeline.

Subcommands
  check                      verify ffmpeg / faster-whisper / fonttools, build caption font
  probe   CLIP...            resolution, fps, HDR, duration, loudness of each clip
  sheet   CLIP... --out DIR  contact sheets (2 frames/s, tone-mapped) so you can SEE each clip
  transcribe CLIP... --work DIR      word-level transcript -> DIR/words.json (+ energy maps)
  suggest PLAN               fill in segment in/out points from speech energy (tight cuts)
  render  PLAN --mode preview|final|audio [--video FILE]
  qc      VIDEO PLAN         loudness overall + per segment, frame sheet at every overlay / caption

Everything is driven by a plan JSON (see references/plan-schema.md).
"""
import argparse, glob, json, math, os, re, shutil, subprocess, sys, wave

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
FONT_VF = os.path.join(SKILL, "assets", "fonts", "TikTokSans-VF.ttf")
CAPTION_FONT_NAME = "UGC Caption Bold"

# ---------------------------------------------------------------- house style
# All pixel values are for a 2160-wide frame and scale with output width.
STYLE = {
    "font_size": 134,          # TikTok-auto-caption size at 4K
    "outline": 7,              # thin black stroke, no shadow, no box
    "cap_bottom_frac": 0.71875,  # bottom edge of caption text (2760/3840): lower half, above TikTok UI
    "cap_margin_lr": 200,
    "img_gap": 70,             # gap between image bottom and caption top
    "img_w_wide": 1560,        # width for wide images (logos, app-store cards)
    "img_w_tall": 1460,        # width for tall screenshots
    "voice_target_lufs": -16.0,  # every segment levelled to this before the master stage
    "master_lufs": -14.0,      # TikTok / Reels loudness
    "limit_dbfs": -1.0,
    "sfx_gain_db": -5.0,       # vine boom relative level (file normalised ~ -12 LUFS)
    "sfx_len": 2.4, "sfx_fade_at": 1.6,
    "edge_fade": 0.012,        # micro audio fades at every cut -> no clicks, "seamless"
    "max_words": 2, "max_chars": 18, "pause_break": 0.45,   # 1-2 word captions (house style since vid 3)
    "target_chars": 11,        # ideal caption length the chunker aims for
    "img_top_frac": 0.12,      # images never rise above this fraction of frame height
    "counter_top_frac": 0.105, # top edge of the live counter text ("net worth: ...")
}

# ---------------------------------------------------------------- utilities
def find_ffmpeg():
    for name in ("ffmpeg", "ffmpeg.exe"):
        p = shutil.which(name)
        if p: return p
    env = os.environ.get("FFMPEG")
    if env and os.path.exists(env): return env
    pats = [os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg-*\bin\ffmpeg.exe"),
            r"C:\ffmpeg\bin\ffmpeg.exe", "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
    for p in pats:
        hits = sorted(glob.glob(p))
        if hits: return hits[-1]
    sys.exit("ffmpeg not found. Install it (Windows: winget install Gyan.FFmpeg | macOS: brew install ffmpeg | Linux: apt install ffmpeg) or set FFMPEG=path")

FF = None
def ff():
    global FF
    if FF is None: FF = find_ffmpeg()
    return FF
def ffprobe():
    p = ff(); d, b = os.path.split(p)
    return os.path.join(d, b.replace("ffmpeg", "ffprobe"))

def run(args, cwd=None, quiet=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-4000:]); sys.exit(f"command failed: {args[0]} ... (exit {r.returncode})")
    return r

def ff_major():
    out = run([ff(), "-version"]).stdout.split()[2]
    m = re.match(r"n?(\d+)", out)
    return int(m.group(1)) if m else 7

def fc_flag():
    # ffmpeg >= 7 reads a filtergraph from a file with "-/filter_complex"
    return "-/filter_complex" if ff_major() >= 7 else "-filter_complex_script"

def probe(path):
    r = run([ffprobe(), "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]).stdout
    j = json.loads(r); v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    info = {"duration": float(j["format"].get("duration", 0))}
    if v:
        num, den = v.get("r_frame_rate", "30/1").split("/")
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd: rot = int(sd["rotation"])
        w, h = int(v["width"]), int(v["height"])
        if abs(rot) in (90, 270): w, h = h, w
        info.update(width=w, height=h, fps=float(num) / float(den), pix_fmt=v.get("pix_fmt"),
                    transfer=v.get("color_transfer"), primaries=v.get("color_primaries"), rotation=rot)
        info["hdr"] = info["transfer"] in ("arib-std-b67", "smpte2084")
    info["has_audio"] = a is not None
    return info

def loudness(path, ss=None, to=None):
    args = [ff(), "-hide_banner", "-nostats"]
    if ss is not None: args += ["-ss", f"{ss:.3f}"]
    if to is not None: args += ["-to", f"{to:.3f}"]
    args += ["-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]
    err = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    i = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", err); p = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", err)
    f = lambda s: -70.0 if (not s or "inf" in s[-1]) else float(s[-1])
    return f(i), f(p)

def tonemap_chain(hdr):
    if hdr:  # iPhone HLG/Dolby Vision -> SDR BT.709 (what CapCut's default export does)
        return ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0:peak=5,"
                "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    return "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"

def norm(w, repl=None):
    t = re.sub(r"[^\w$%'&+-]", "", w.strip().lower())
    return (repl or {}).get(t, t)

# ---------------------------------------------------------------- check / font
def build_font(dst_dir):
    os.makedirs(dst_dir, exist_ok=True)
    out = os.path.join(dst_dir, "UGCCaption-Bold.ttf")
    if os.path.exists(out): return out
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    f = TTFont(FONT_VF)
    s = instantiateVariableFont(f, {"wght": 700, "wdth": 100, "opsz": 36, "slnt": 0})
    for rec in s["name"].names:
        if rec.nameID in (1, 4, 16, 21): rec.string = CAPTION_FONT_NAME
        elif rec.nameID in (2, 17, 22): rec.string = "Regular"
        elif rec.nameID == 6: rec.string = "UGCCaption-Bold"
    s.save(out); return out

def cmd_check(a):
    ok = True
    print("ffmpeg:", ff(), "| major", ff_major())
    flt = run([ff(), "-hide_banner", "-filters"]).stdout
    for f in ("zscale", "tonemap", "ass", "ebur128", "acompressor", "alimiter"):
        has = re.search(rf"\s{f}\s", flt) is not None; ok &= has
        print(f"  filter {f}: {'ok' if has else 'MISSING (use a full ffmpeg build)'}")
    for mod in ("faster_whisper", "fontTools", "numpy"):
        try: __import__(mod); print(f"python {mod}: ok")
        except ImportError: ok = False; print(f"python {mod}: MISSING -> pip install {'faster-whisper' if mod=='faster_whisper' else mod.lower()}")
    if ok:
        print("caption font:", build_font(os.path.join(SKILL, ".cache")))
    print("READY" if ok else "NOT READY")

def cmd_probe(a):
    for c in a.clips:
        i = probe(c); L, P = loudness(c)
        print(f"{os.path.basename(c)}: {i.get('width')}x{i.get('height')} @ {i.get('fps', 0):.3f}fps  "
              f"{i['duration']:.2f}s  HDR={i.get('hdr')}  {i.get('pix_fmt')}  loud {L} LUFS peak {P}")

def cmd_sheet(a):
    os.makedirs(a.out, exist_ok=True)
    for c in a.clips:
        i = probe(c); n = max(1, math.ceil(i["duration"] * a.fps))
        cols = 8; rows = math.ceil(n / cols)
        out = os.path.join(a.out, os.path.splitext(os.path.basename(c))[0] + "_sheet.jpg")
        vf = f"fps={a.fps},scale=270:-2,{tonemap_chain(i.get('hdr'))},drawtext=text='%{{pts\\:hms}}':x=6:y=6:fontsize=18:fontcolor=yellow:box=1:boxcolor=black@0.6,tile={cols}x{rows}"
        r = subprocess.run([ff(), "-v", "error", "-y", "-i", c, "-vf", vf, "-frames:v", "1", out], capture_output=True, text=True)
        if r.returncode != 0:  # drawtext may be missing a default font on some builds
            vf = vf.replace(",drawtext=text='%{pts\\:hms}':x=6:y=6:fontsize=18:fontcolor=yellow:box=1:boxcolor=black@0.6", "")
            run([ff(), "-v", "error", "-y", "-i", c, "-vf", vf, "-frames:v", "1", out])
        print(out, f"({a.fps} frames/s, {cols} per row, read left->right)")

# ---------------------------------------------------------------- transcribe
def energy_map(wav_path, hop_s=0.02):
    import numpy as np
    w = wave.open(wav_path); sr = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(float) / 32768
    hop = int(sr * hop_s); n = len(x) // hop
    r = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9
    return (20 * np.log10(r)).round(1).tolist()

def cmd_transcribe(a):
    from faster_whisper import WhisperModel
    os.makedirs(os.path.join(a.work, "wav"), exist_ok=True)
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    out_path = os.path.join(a.work, "words.json")
    data = json.load(open(out_path)) if os.path.exists(out_path) else {}
    for c in a.clips:
        key = os.path.basename(c); wav = os.path.join(a.work, "wav", os.path.splitext(key)[0] + ".wav")
        run([ff(), "-v", "error", "-y", "-i", c, "-vn", "-ac", "1", "-ar", "16000", wav])
        segs, _ = model.transcribe(wav, word_timestamps=True, beam_size=5, language="en")
        words = [[round(w.start, 3), round(w.end, 3), w.word.strip()] for s in segs for w in s.words]
        data[key] = {"words": words, "energy_db": energy_map(wav), "hop": 0.02}
        print(f"{key}: " + " ".join(f"[{w[0]:.2f}]{w[2]}" for w in words))
    json.dump(data, open(out_path, "w"))
    print("->", out_path)

# ---------------------------------------------------------------- suggest cuts
def speech_regions(en, hop, peak_rel=28, floor=-45, min_gap=0.06):
    pk = max(en); thr = max(pk - peak_rel, floor)
    on = [e > thr for e in en]; regs = []; i = 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and on[j]: j += 1
            regs.append([i * hop, j * hop]); i = j
        else: i += 1
    merged = []
    for r in regs:
        if merged and r[0] - merged[-1][1] < min_gap: merged[-1][1] = r[1]
        else: merged.append(r)
    return [r for r in merged if r[1] - r[0] >= 0.05]

def cmd_suggest(a):
    plan = json.load(open(a.plan)); base = os.path.dirname(os.path.abspath(a.plan))
    work = os.path.join(base, plan.get("work_dir", ".ugc_work"))
    tr = json.load(open(os.path.join(work, "words.json")))
    pre, post, maxpause, keep = a.pre, a.post, a.max_pause, a.keep_pause
    segs = []
    for clip in plan["clips"]:
        key = os.path.basename(clip); d = tr[key]; hop = d["hop"]
        regs = speech_regions(d["energy_db"], hop)
        words = d["words"]
        if not regs: continue
        # keep only regions that overlap a transcribed word (drops handling noise / breaths)
        regs = [r for r in regs if any(w[0] - 0.15 < r[1] and w[1] + 0.15 > r[0] for w in words)] or regs
        dur = len(d["energy_db"]) * hop
        cur = [max(0.0, regs[0][0] - pre), None]
        for k in range(1, len(regs)):
            gap = regs[k][0] - regs[k - 1][1]
            if gap > maxpause:  # long pause -> jump cut, leave a short natural beat
                cur[1] = regs[k - 1][1] + keep / 2 + post / 2
                segs.append({"clip": key, "in": round(cur[0], 2), "out": round(cur[1], 2)})
                cur = [regs[k][0] - keep / 2, None]
        cur[1] = min(dur, regs[-1][1] + post)
        segs.append({"clip": key, "in": round(cur[0], 2), "out": round(cur[1], 2)})
    plan["segments"] = segs
    json.dump(plan, open(a.plan, "w"), indent=2)
    for s in segs: print(f"{s['clip']}: {s['in']:.2f} -> {s['out']:.2f}")
    print("segments written to plan. Review them against the transcript before rendering.")

# ---------------------------------------------------------------- timeline model
class Timeline:
    def __init__(self, plan, base):
        self.plan, self.base = plan, base
        self.work = os.path.join(base, plan.get("work_dir", ".ugc_work"))
        self.tr = json.load(open(os.path.join(self.work, "words.json")))
        self.repl = {k.lower(): v for k, v in plan.get("replacements", {}).items()}
        self.segs = plan["segments"]; self.out0 = []; t = 0.0
        for s in self.segs: self.out0.append(t); t += s["out"] - s["in"]
        self.total = t
        # kept words in output order
        self.words = []
        for si, s in enumerate(self.segs):
            for w in self.tr[s["clip"]]["words"]:
                mid = (w[0] + w[1]) / 2
                inside = s["in"] <= mid <= s["out"]
                # Whisper often stamps a word up to ~0.3 s early. A word that falls in a cut
                # gap just before this segment's in-point is really spoken inside it.
                orphan = not any(t["clip"] == s["clip"] and t["in"] <= mid <= t["out"] for t in self.segs)
                # ...and a word Whisper stretched across a jump cut (mid in the gap, end inside
                # this segment) is also spoken here - energy decides, not Whisper's midpoint.
                early = (not inside and orphan and
                         (0 <= s["in"] - w[1] < 0.3 or (w[0] < s["in"] < w[1] <= s["out"] + 0.05)))
                if inside or early:
                    st = max(w[0], s["in"]); en = max(st + 0.05, min(w[1], s["out"]))
                    self.words.append({"seg": si, "t0": self.o(si, st), "t1": self.o(si, en),
                                       "raw": w[2], "n": norm(w[2], self.repl)})

    def o(self, si, src):
        s = self.segs[si]; return self.out0[si] + (src - s["in"])

    def seg_end(self, si): return self.out0[si] + self.segs[si]["out"] - self.segs[si]["in"]
    def seg_at(self, t):
        for si in range(len(self.segs)):
            if self.out0[si] - 1e-6 <= t < self.seg_end(si) + 1e-6: return si
        return len(self.segs) - 1

    def find(self, spec):
        """spec: {"word": "ai", "occurrence": 1} | {"phrase": "called me broke"} -> (first_word, last_word)"""
        target = [norm(x, self.repl) for x in (spec.get("phrase") or spec.get("word")).split()]
        occ = spec.get("occurrence", 1); seen = 0
        for i in range(len(self.words) - len(target) + 1):
            if [self.words[i + k]["n"] for k in range(len(target))] == target:
                seen += 1
                if seen == occ: return self.words[i], self.words[i + len(target) - 1]
        sys.exit(f"anchor not found in kept words: {spec}. Kept words: {' '.join(w['n'] for w in self.words)}")

    def at(self, spec, default_edge="start"):
        if isinstance(spec, (int, float)): return float(spec)
        if "t" in spec: return float(spec["t"]) + spec.get("offset", 0)
        if "clip" in spec and "src" in spec:
            for si, s in enumerate(self.segs):
                if s["clip"] == spec["clip"] and s["in"] <= spec["src"] <= s["out"]:
                    return self.o(si, spec["src"]) + spec.get("offset", 0)
            sys.exit(f"source time not inside any kept segment: {spec}")
        a, b = self.find(spec)
        edge = spec.get("edge", default_edge)
        return (a["t0"] if edge == "start" else b["t1"]) + spec.get("offset", 0)

    def until(self, start, spec):
        if spec in (None, "segment_end"): return self.seg_end(self.seg_at(start))
        if spec == "end": return self.total
        if isinstance(spec, dict) and "seconds" in spec: return start + spec["seconds"]
        if isinstance(spec, dict) and "segments" in spec:  # hold across N following segments
            return self.seg_end(min(len(self.segs) - 1, self.seg_at(start) + spec["segments"]))
        return self.at(spec, default_edge="end")

# ---------------------------------------------------------------- captions
def caption_chunks(tl, st):
    forced = [c.lower().split() for c in tl.plan.get("caption_chunks", [])]
    chunks, cur = [], []
    words = tl.words
    if forced:
        k = 0
        for fc in forced:
            grp = words[k:k + len(fc)]; k += len(fc); chunks.append(grp)
        if k < len(words): chunks.append(words[k:])
        return [c for c in chunks if c]
    # 1) phrases: break at sentence punctuation, pauses and cuts (how a person reads it)
    phrases = []
    for w in words:
        if cur:
            prev = cur[-1]
            if (w["seg"] != prev["seg"] or w["t0"] - prev["t1"] > st["pause_break"]
                    or re.search(r"[.?!,;:]$", prev["raw"])):
                phrases.append(cur); cur = []
        cur.append(w)
    if cur: phrases.append(cur)
    # 2) split long phrases into balanced lines (7 words -> 4+3, never a 1-word orphan),
    #    preferring not to end a line on a weak word ("a", "the", "my", "to", ...)
    min_words = 1 if st["max_words"] <= 2 else 2
    weak = {"a", "an", "the", "my", "your", "to", "of", "and", "but", "so", "i", "i'm", "it", "is", "be",
            "for", "with", "in", "on", "at", "this", "that", "if", "or", "can", "gonna", "not", "am", "are"}
    fits = lambda g: len(g) <= st["max_words"] and len(" ".join(x["n"] for x in g)) <= st["max_chars"]
    def split(g):
        # dynamic programme over break points: lines of 2..max_words words (1 only if the
        # phrase is 1 word), close to ~17 characters, penalise ending on a weak word
        n = len(g)
        if fits(g) or n < 2: return [g]
        INF = float("inf"); best = [(INF, None)] * (n + 1); best[0] = (0, None)
        for j in range(1, n + 1):
            for i in range(max(0, j - st["max_words"]), j):
                line = g[i:j]
                if len(line) < min_words or not fits(line) or best[i][0] == INF: continue
                c = (len(" ".join(x["n"] for x in line)) - st["target_chars"]) ** 2 + (60 if j < n and line[-1]["n"] in weak else 0)
                if len(line) == 1 and min_words == 1: c += 25   # prefer 2-word captions, allow 1
                if best[i][0] + c < best[j][0]: best[j] = (best[i][0] + c, i)
        if best[n][0] == INF: return [g[:n // 2], g[n // 2:]]
        out, j = [], n
        while j > 0: i = best[j][1]; out.append(g[i:j]); j = i
        return out[::-1]
    for ph in phrases: chunks += split(ph)
    return chunks

def counter_events(tl):
    """plan["counter"] = {"prefix": "net worth: ", "values": [{"text": "-$10,281", "at": ANCHOR}, ...],
    "until": ANCHOR|"end"} -> [[t0, t1, text]]. Each value holds until the next one; the last until `until`."""
    c = tl.plan.get("counter")
    if not c: return []
    vals = [[tl.at(v["at"]), v["text"]] for v in c["values"]]
    end = tl.total if c.get("until", "end") == "end" else tl.at(c["until"])
    out = []
    for k, (t0, text) in enumerate(vals):
        t1 = vals[k + 1][0] if k + 1 < len(vals) else end
        out.append([t0, t1, c.get("prefix", "") + text])
    return out

def caption_text(grp):
    t = " ".join(w["n"] if not w["raw"].strip().endswith("?") else w["n"] + "?" for w in grp)
    return t.replace(" ?", "?")

def write_ass(tl, W, H, path):
    s = W / 2160.0; st = dict(STYLE, **tl.plan.get("style", {}))
    fs = round(st["font_size"] * s); bottom = round(st["cap_bottom_frac"] * H)
    caps = []
    for grp in caption_chunks(tl, st):
        caps.append([grp[0]["t0"], grp[-1]["t1"], caption_text(grp)])
    for i in range(len(caps)):
        if i + 1 < len(caps) and caps[i + 1][0] - caps[i][1] < 0.6: caps[i][1] = caps[i + 1][0]
        else: caps[i][1] = min(tl.total, caps[i][1] + 0.2)
    if caps: caps[0][0] = 0.0
    ts = lambda x: f"{int(x // 3600)}:{int(x % 3600 // 60):02d}:{x % 60:05.2f}"
    txt = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\n"
           f"ScaledBorderAndShadow: yes\nYCbCr Matrix: TV.709\n\n[V4+ Styles]\n"
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
           f"Style: Cap,{CAPTION_FONT_NAME},{fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,"
           f"{max(1, round(st['outline'] * s))},0,2,{round(st['cap_margin_lr'] * s)},{round(st['cap_margin_lr'] * s)},{H - bottom},1\n\n"
           "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    for a, b, t in caps: txt += f"Dialogue: 0,{ts(max(0, a))},{ts(b)},Cap,,0,0,0,,{t}\n"
    for a, b, t in counter_events(tl):  # live counter: same font/style, top-centred (an8)
        txt += f"Dialogue: 1,{ts(max(0, a))},{ts(b)},Cap,,0,0,0,,{{\\an8\\pos({W // 2},{round(st['counter_top_frac'] * H)})}}{t}\n"
    open(path, "w", encoding="utf-8").write(txt)
    return caps, fs, bottom

# ---------------------------------------------------------------- audio
def clip_path(tl, key):
    for c in tl.plan["clips"]:
        if os.path.basename(c) == key: return c if os.path.isabs(c) else os.path.join(tl.base, c)
    sys.exit(f"clip {key} not in plan['clips']")

def sfx_events(tl):
    ev = []
    for e in tl.plan.get("sfx", []):
        f = e["file"] if os.path.isabs(e["file"]) else os.path.join(tl.base, e["file"])
        ev.append({"file": f, "t": tl.at(e["at"]), "gain": e.get("gain_db", STYLE["sfx_gain_db"])})
    return ev

def render_voice(tl, gains, out_wav):
    keys = list(dict.fromkeys(s["clip"] for s in tl.segs)); idx = {k: i for i, k in enumerate(keys)}
    args = [ff(), "-y", "-hide_banner", "-loglevel", "error"]
    for k in keys: args += ["-i", clip_path(tl, k)]
    fc = []; fe = STYLE["edge_fade"]
    for i, s in enumerate(tl.segs):
        d = s["out"] - s["in"]
        fc.append(f"[{idx[s['clip']]}:a]atrim=start={s['in']}:end={s['out']},asetpts=PTS-STARTPTS,aresample=48000,"
                  f"aformat=channel_layouts=stereo,volume={gains[i]:.2f}dB,afade=t=in:d={fe},afade=t=out:st={max(0, d - fe * 1.5):.3f}:d={fe * 1.5:.3f}[a{i}]")
    fc.append("".join(f"[a{i}]" for i in range(len(tl.segs))) + f"concat=n={len(tl.segs)}:v=0:a=1,"
              "highpass=f=70,acompressor=threshold=-22dB:ratio=2.5:attack=8:release=120:makeup=2dB[v]")
    fcp = os.path.join(tl.work, "voice_fc.txt"); open(fcp, "w").write(";\n".join(fc))
    run(args + [fc_flag(), fcp, "-map", "[v]", "-c:a", "pcm_s16le", out_wav])

def render_mix(tl, voice_wav, master_gain, out_wav):
    ev = sfx_events(tl)
    args = [ff(), "-y", "-hide_banner", "-loglevel", "error", "-i", voice_wav]
    for e in ev: args += ["-i", e["file"]]
    fc = []; labels = ["[0:a]"]
    for j, e in enumerate(ev):
        d = int(round(e["t"] * 1000))
        fc.append(f"[{j + 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume={e['gain']}dB,"
                  f"afade=t=out:st={STYLE['sfx_fade_at']}:d={STYLE['sfx_len'] - STYLE['sfx_fade_at']},"
                  f"atrim=end={STYLE['sfx_len']},adelay={d}|{d}[s{j}]")
        labels.append(f"[s{j}]")
    lim = 10 ** (STYLE["limit_dbfs"] / 20)
    fc.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=first,volume={master_gain:.2f}dB,"
              f"alimiter=limit={lim:.3f}:attack=2:release=60:level=disabled[m]")
    fcp = os.path.join(tl.work, "mix_fc.txt"); open(fcp, "w").write(";\n".join(fc))
    run(args + [fc_flag(), fcp, "-map", "[m]", "-t", f"{tl.total:.3f}", "-c:a", "pcm_s16le", out_wav])

def build_audio(tl):
    st = STYLE; tgt = st["voice_target_lufs"]
    # pass 0: raw loudness of every kept segment -> starting gain
    gains = []
    for s in tl.segs:
        L, _ = loudness(clip_path(tl, s["clip"]), s["in"], s["out"])
        gains.append(max(-12, min(18, tgt - L)) if L > -60 else 0.0)
    voice = os.path.join(tl.work, "voice.wav")
    for it in range(2):  # passes 1-2: re-measure after the compressor and correct per segment
        render_voice(tl, gains, voice)
        meas = []
        for i, s in enumerate(tl.segs):
            a, b = tl.out0[i], tl.out0[i] + s["out"] - s["in"]
            meas.append(loudness(voice, a, b)[0] if b - a >= 0.4 else None)
        # short segments inherit the correction of their neighbour from the same clip
        for i in range(len(meas)):
            if meas[i] is None:
                same = [j for j in range(len(meas)) if meas[j] is not None and tl.segs[j]["clip"] == tl.segs[i]["clip"]]
                meas[i] = meas[same[0]] if same else tgt
        spread = max(meas) - min(meas)
        print(f"  voice pass {it + 1}: segment loudness {[round(m, 1) for m in meas]} (spread {spread:.1f} dB)")
        if spread < 1.0: break
        avg = sum(meas) / len(meas)
        gains = [g + 0.8 * (avg - m) for g, m in zip(gains, meas)]
        if it == 1: render_voice(tl, gains, voice)
    mix = os.path.join(tl.work, "mix.wav"); mg = 0.0
    for it in range(3):  # master to -14 LUFS through a -1 dBTP limiter
        render_mix(tl, voice, mg, mix); I, P = loudness(mix)
        print(f"  master pass {it + 1}: {I} LUFS, peak {P} dBFS")
        if abs(I - st["master_lufs"]) <= 0.4: break
        mg += st["master_lufs"] - I
    return mix

# ---------------------------------------------------------------- video
def overlay_images(tl, W, H, fs, cap_bottom):
    s = W / 2160.0; st = STYLE; out = []
    from struct import unpack
    for e in tl.plan.get("images", []):
        f = e["file"] if os.path.isabs(e["file"]) else os.path.join(tl.base, e["file"])
        i = probe(f); asp = i["height"] / i["width"]
        w = e.get("width_frac", None)
        w = round(w * W) if w else round((st["img_w_tall"] if asp > 0.8 else st["img_w_wide"]) * s)
        bottom = cap_bottom - fs - round(st["img_gap"] * s)
        top_limit = round(STYLE["img_top_frac"] * H)
        if bottom - w * asp < top_limit: w = int((bottom - top_limit) / asp)
        t0 = tl.at(e["at"]); t1 = tl.until(t0, e.get("until", "segment_end"))
        out.append({"file": f, "w": w // 2 * 2, "bottom": bottom, "t0": t0, "t1": t1})
    return out

def cmd_render(a):
    plan = json.load(open(a.plan)); base = os.path.dirname(os.path.abspath(a.plan))
    tl = Timeline(plan, base); os.makedirs(tl.work, exist_ok=True)
    STYLE.update(plan.get("style", {}))
    fontdir = os.path.join(tl.work, "fonts"); build_font(fontdir)
    first = probe(clip_path(tl, tl.segs[0]["clip"]))
    W, H = plan.get("resolution", [first["width"], first["height"]])
    fps = plan.get("fps") or (60 if first["fps"] > 50 else 30)
    hdr = any(probe(clip_path(tl, k)).get("hdr") for k in set(s["clip"] for s in tl.segs))
    caps, fs, cap_bottom = write_ass(tl, W, H, os.path.join(tl.work, "captions.ass"))
    imgs = overlay_images(tl, W, H, fs, cap_bottom)
    sfx = sfx_events(tl)
    out = os.path.abspath(a.out)
    print(f"timeline {tl.total:.2f}s | {W}x{H}@{fps} | HDR source={hdr} | {len(caps)} captions | {len(imgs)} images | {len(sfx)} sfx")
    for c in caps: print(f"  cap {c[0]:6.2f}-{c[1]:6.2f}  {c[2]}")
    for im in imgs: print(f"  img {im['t0']:6.2f}-{im['t1']:6.2f}  {os.path.basename(im['file'])}")
    for e in sfx: print(f"  sfx {e['t']:6.2f}  {os.path.basename(e['file'])}")
    for c in counter_events(tl): print(f"  ctr {c[0]:6.2f}-{c[1]:6.2f}  {c[2]}")
    if a.dry: return
    print("building audio ..."); mix = build_audio(tl)
    if a.mode == "audio":
        if not a.video: sys.exit("--video FILE required for --mode audio")
        run([ff(), "-y", "-hide_banner", "-loglevel", "error", "-i", a.video, "-i", mix, "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-t", f"{tl.total:.3f}", out])
        print("->", out); return
    prev = a.mode == "preview"; sc = 0.25 if prev else 1.0
    pw, ph = int(W * sc) // 2 * 2, int(H * sc) // 2 * 2
    keys = list(dict.fromkeys(s["clip"] for s in tl.segs)); idx = {k: i for i, k in enumerate(keys)}
    args = [ff(), "-y", "-hide_banner", "-loglevel", "error"]
    for k in keys: args += ["-i", clip_path(tl, k)]
    for im in imgs: args += ["-loop", "1", "-framerate", str(fps), "-t", f"{tl.total + 0.5:.2f}", "-i", im["file"]]
    args += ["-i", mix]; mix_idx = len(keys) + len(imgs)
    fc = []
    for i, s in enumerate(tl.segs):
        fc.append(f"[{idx[s['clip']]}:v]trim=start={s['in']}:end={s['out']},setpts=PTS-STARTPTS,fps={fps},"
                  f"scale={pw}:{ph}:force_original_aspect_ratio=increase,crop={pw}:{ph},format=yuv420p10le[v{i}]")
    fc.append("".join(f"[v{i}]" for i in range(len(tl.segs))) + f"concat=n={len(tl.segs)}:v=1:a=0,{tonemap_chain(hdr)}[base]")
    last = "base"
    for j, im in enumerate(imgs):
        w = max(2, int(im["w"] * sc) // 2 * 2)
        fc.append(f"[{len(keys) + j}:v]scale={w}:-2:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuv420p[i{j}]")
        fc.append(f"[{last}][i{j}]overlay=x=(W-w)/2:y={int(im['bottom'] * sc)}-h:enable='between(t,{im['t0']:.3f},{im['t1']:.3f})':eof_action=pass[o{j}]")
        last = f"o{j}"
    fc.append(f"[{last}]ass=captions.ass:fontsdir=fonts:original_size={W}x{H}[vout]")
    fcp = os.path.join(tl.work, "video_fc.txt"); open(fcp, "w").write(";\n".join(fc))
    args += [fc_flag(), "video_fc.txt", "-map", "[vout]", "-map", f"{mix_idx}:a", "-t", f"{tl.total:.3f}"]
    if prev: args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    else:
        args += ["-c:v", "libx264", "-preset", plan.get("x264_preset", "slow"), "-crf", str(plan.get("crf", 13)),
                 "-profile:v", "high", "-pix_fmt", "yuv420p", "-x264-params", f"keyint={fps * 2}:min-keyint={fps}",
                 "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
    args += ["-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-r", str(fps), "-movflags", "+faststart", out]
    print(f"rendering {a.mode} ... (final 4K60 on CPU can take ~1 min per second of video)")
    run(args, cwd=tl.work)
    print("->", out)

# ---------------------------------------------------------------- qc
def cmd_qc(a):
    plan = json.load(open(a.plan)); base = os.path.dirname(os.path.abspath(a.plan)); tl = Timeline(plan, base)
    i = probe(a.video); I, P = loudness(a.video)
    print(f"{os.path.basename(a.video)}: {i['width']}x{i['height']} @ {i['fps']:.2f}fps {i['duration']:.2f}s "
          f"{os.path.getsize(a.video) / 1e6:.0f} MB | {I} LUFS, peak {P} dBFS (target {STYLE['master_lufs']}, <= {STYLE['limit_dbfs']})")
    sfx_t = [e["t"] for e in sfx_events(tl)]
    for si, s in enumerate(tl.segs):  # voice-only windows (skip the 2.4 s after each sfx)
        a0, b0 = tl.out0[si], tl.seg_end(si); win = [(a0, b0)]
        for t in sfx_t:
            win = [w for x in win for w in ((x[0], min(x[1], t)), (max(x[0], t + STYLE["sfx_len"]), x[1])) if w[1] - w[0] > 0.01]
        win = [w for w in win if w[1] - w[0] >= 0.4]
        vals = [loudness(a.video, w[0], w[1])[0] for w in win]
        print(f"  seg {si} {s['clip']} {a0:6.2f}-{b0:6.2f}: " + (", ".join(f"{v:.1f}" for v in vals) + " LUFS" if vals else "(sfx / too short)"))
    out = a.sheet or os.path.join(tl.work, "qc")
    os.makedirs(out, exist_ok=True)
    caps, _, _ = write_ass(tl, i["width"], i["height"], os.path.join(tl.work, "qc_caps.ass"))
    ts = sorted(set([round(c[0] + 0.15, 2) for c in caps] + [round(im["t0"] + 0.2, 2) for im in overlay_images(tl, i["width"], i["height"], 1, 1)]))
    for k, t in enumerate(ts):
        run([ff(), "-v", "error", "-y", "-ss", f"{t}", "-i", a.video, "-frames:v", "1", "-vf", "scale=360:-2", os.path.join(out, f"q{k:03d}.png")])
    cols = 8; rows = math.ceil(len(ts) / cols)
    sheet = os.path.join(out, "qc_sheet.jpg")
    run([ff(), "-v", "error", "-y", "-framerate", "1", "-i", os.path.join(out, "q%03d.png"), "-vf", f"tile={cols}x{rows}", "-frames:v", "1", sheet])
    print("frame sheet (one frame per caption/image start):", sheet)

# ---------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("check")
    x = sp.add_parser("probe"); x.add_argument("clips", nargs="+")
    x = sp.add_parser("sheet"); x.add_argument("clips", nargs="+"); x.add_argument("--out", required=True); x.add_argument("--fps", type=float, default=2)
    x = sp.add_parser("transcribe"); x.add_argument("clips", nargs="+"); x.add_argument("--work", required=True); x.add_argument("--model", default="medium.en")
    x = sp.add_parser("suggest"); x.add_argument("plan"); x.add_argument("--pre", type=float, default=0.10)
    x.add_argument("--post", type=float, default=0.15); x.add_argument("--max-pause", type=float, default=0.70); x.add_argument("--keep-pause", type=float, default=0.40)
    x = sp.add_parser("render"); x.add_argument("plan"); x.add_argument("--mode", choices=["preview", "final", "audio"], default="preview")
    x.add_argument("--out", required=True); x.add_argument("--video"); x.add_argument("--dry", action="store_true")
    x = sp.add_parser("qc"); x.add_argument("video"); x.add_argument("plan"); x.add_argument("--sheet")
    a = p.parse_args()
    {"check": cmd_check, "probe": cmd_probe, "sheet": cmd_sheet, "transcribe": cmd_transcribe, "suggest": cmd_suggest,
     "render": cmd_render, "qc": cmd_qc}[a.cmd](a)

if __name__ == "__main__":
    main()
