# Agent skills

A collection of skills for AI agents.
Each skill is a directory containing a `SKILL.md` file
with instructions for the agent.

## Skills

- **ugc** — turns a coding agent into a short-form video editor that cuts raw phone
  clips into a finished TikTok/Reels/Shorts video in the style of a human CapCut
  edit: tight hard cuts, 1-2 word lowercase captions, screenshots and sound hits
  on cue, and loud, even audio, exported at full source quality.

## How to use

With a coding agent that supports the common `SKILL.md` format, copy the skill
directory into your agent's skills folder (for Claude Code, `~/.claude/skills/`),
then ask the agent to use it ("cut these clips into a TikTok").

The `ugc` skill runs real tools, so it needs an agent that can execute commands.
It ships with a Python script (`scripts/ugc.py`) and expects `ffmpeg` and
`pip install faster-whisper fonttools numpy`. Run `python scripts/ugc.py check`
once to confirm everything is installed.

## What's in a skill directory

    ugc/
      SKILL.md               instructions the agent reads
      scripts/ugc.py         probe, transcribe, suggest cuts, render, QC
      references/            the exact style numbers and the plan.json schema
      examples/              a complete reference edit plan
      assets/fonts/          TikTok Sans (SIL Open Font License)

## Contributing

These are skills I use day to day, shared as they are. I'm not looking for new
skills or for pull requests that change the text of existing ones. If you've
adapted a skill and it works better for you, that's great, but please keep your
own copy.

Issues are welcome if something doesn't work as described, though I may not be
able to act on all of them.

## Prior art

Jump-cut talking heads with auto-captions and meme sound effects are simply how
a lot of short-form video is edited by hand, in apps like CapCut. The layout of
this repository follows Jane Street's
[agent_skills](https://github.com/janestreet/agent_skills). The bundled caption
font is [TikTok Sans](https://github.com/tiktok/TikTokSans), used under the SIL
Open Font License (see `ugc/assets/fonts/OFL.txt`).
