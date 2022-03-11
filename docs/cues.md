# Cue sheets

Stage management calls a show from department cue sheets. Each
production keeps named cue lists per department (lighting, sound, fly,
stage, video, automation, pyro):

```bash
cuelight cue list-add HAMLET lighting "Main plot"
cuelight cue add 1 1 "House to half" --act 1 --scene 1 --fade-seconds 5
cuelight cue add 1 1.5 "Half state"
cuelight cue add 1 2 "Ghost light" --trigger auto_follow --follow-seconds 10
cuelight cue sheet 1
cuelight cue list-status 1 locked
cuelight cue execute 12 1 1 2022-10-01T19:30 --called-by Sam
cuelight cue report 12
```

## Numbering

Cue numbers carry one fractional digit (`12`, `12.5`) so a cue can be
inserted between neighbours during tech without renumbering the sheet.
A number is unique among the active cues of a list; cutting a cue
(`cue cut`) frees its number for reuse. `cue renumber --start 10
--step 5` rewrites the sheet sequentially once insertions settle. The
sheet view reports whole-number gaps and cues with no act/scene anchor.

## Triggers

- `manual` — called "GO" by stage management after a standby warning
  (`--warn-seconds`, default 30).
- `auto_follow` — fires `--follow-seconds` after the previous cue. It
  cannot be the first cue of a list, and cutting the cue it hangs from
  is refused if that would strand it. The sheet reports the longest
  auto-follow chain: the longest stretch the show runs uncalled.
- `timecode` — fires at an `HH:MM:SS:FF` mark. Timecode cues must run
  in increasing order down the sheet.

## Locking

Lists move `draft -> locked -> archived`. Locking needs at least one
cue and a production that has reached tech; a locked list refuses adds,
cuts and renumbering. Unlocking is refused once the production is
running, and the locked sheet of a running production cannot be
archived. Every lock/unlock bumps the revision so printed sheets can
be told apart.

## Execution

`cue execute` records what actually happened at a performance (`go`,
`late`, `missed`, `held`), one row per cue per performance. The
performance must belong to the list's production and be live (on sale
or performed). `cue report <performance>` rolls the records up per
list with clean-GO accuracy and the list of problem cues.
