# Projection and video

A production's video design sits on surfaces — cyclorama, gauze,
screen, scenic flat, floor, ceiling, LED wall — fixed to a stage and
fed by playback servers whose physical outputs are finite. An output
marries one surface to one server output for one production.

```bash
cuelight projection surface-add GRAND MAIN CYC Cyclorama cyclorama 800 450
cuelight projection server-add GRAND PB1 "Playback 1" 2 --hire-cents 25000
cuelight projection asset-add HAMLET STORM "Storm clouds" video <sha256> \
    1920 1080 2022-09-01 2027-06-01 --duration 120 --licence-cents 75000
cuelight projection asset-approve HAMLET STORM SUE 2022-09-15
cuelight projection output-add HAMLET CYC-OUT GRAND MAIN CYC PB1 1 12000
cuelight projection cue-add HAMLET Q1 CYC-OUT STORM 600 60 --fade 5
cuelight projection calibration-record HAMLET CYC-OUT VERA \
    2022-10-01T17:00 pass 92 95 90
cuelight projection readiness HAMLET 1
cuelight projection execution-log HAMLET Q1 1 executed 2022-10-01T19:40
cuelight projection plan HAMLET
cuelight projection server-load --venue GRAND
```

## Surfaces, servers and outputs

A server output serves one live mapping at a time across every
production, a surface takes one feed per production, and neither a
fed surface nor a feeding server can be sent to maintenance. The
projector must be bright enough for the surface — 300 lumens per
square metre — or the mapping is refused with the number it needs.
If the production is assigned to a stage, its surfaces must sit on
that stage.

## Media assets and rights

Assets are versioned and checksummed (hex, e.g. a SHA-256). Revising
cuts a new version and supersedes the old one rather than
overwriting it; the checksum must actually change. Approval is a
named sign-off inside the asset's rights window, and only approved
media can be plotted. A cue's asset must fit its surface — aspect
within ten percent, at least two pixels per centimetre across — and
its rights must cover the production's announced run; the show log
and readiness re-check rights against each performance date.
Revising an asset that cues still point at strands them on
superseded media, which the plan and readiness reports name until
the cues are replotted.

## Cues, calibration and faults

Content cues land on an output at a show second, on a layer, for a
duration plus fade. One layer of one output plays one thing at a
time, fade included; other layers may composite over the same
moment, up to four at once. A cue cannot outrun its asset's length.
Locked cues no longer cancel.

Outputs walk `planned -> aligned -> live`, with `failed` and
`retired` exits. `aligned` is earned by a calibration record whose
brightness, focus and alignment scores all clear 80%; a failed
calibration knocks the output to `failed`. Faults block an output
from going live or passing calibration, high and critical faults
fail it outright, and a failed cue execution opens a fault
automatically. `readiness` answers for one performance — outputs
aligned with a passing calibration, no open faults, cue rights
covering the date — naming every blocker and exiting 1 when the
answer is no. The plan rolls up licence money and weekly server
hire in integer cents.
