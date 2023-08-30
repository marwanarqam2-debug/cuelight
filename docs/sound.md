# Sound and RF

A production's channel plot is the list of desk inputs it needs —
wireless mics on performers, wired mics, playback, instruments, DIs,
comms and spares — each with a unique desk number. Wireless channels
draw a physical pack from a venue's stock and a carrier frequency,
and the frequencies are coordinated, not just listed.

```bash
cuelight sound pack-add GRAND RF1 SN-001 uhf 470000 534000 --hire-cents 4500
cuelight sound channel-add HAMLET HAM 1 "Hamlet headset" wireless_mic \
    --person ALICE --role HAMLET --venue GRAND --pack RF1 --frequency 486200
cuelight sound channel-add HAMLET PB 17 "Playback L/R" playback
cuelight sound channel-status HAMLET HAM patched
cuelight sound check-record HAMLET HAM 1 BOB 2022-10-01T18:30 pass \
    --battery 92 --rf-dbm -62
cuelight sound handoff-add HAMLET HAM ALICE CARA 74 --cue "Q 31" --quick-change 90
cuelight sound rf-plan HAMLET
cuelight sound plot HAMLET
cuelight sound readiness HAMLET 1
```

## Packs and coordination

A pack has a band (UHF, VHF, DECT, 2.4/5.8 GHz ISM), a tuning range,
a unique serial and a weekly hire in integer cents. It is one
physical object: it serves one live channel at a time across every
production, cannot go to maintenance while assigned, and a spare can
be swapped onto a channel when one fails. A performer wears one
primary wireless channel per production and a role is miked once.

Two coordination rules guard every new or retuned carrier. Live
carriers in a production sit at least 400 kHz apart, and no
third-order intermodulation product (`2f1 - f2`, for any ordered
pair) may land within that spacing of another carrier — the classic
way a clean-looking plot still crackles. The RF plan reports the
carriers in frequency order with the tightest gap, the span and the
weekly pack hire.

## Checks, handoffs and faults

Channels walk `planned -> patched -> soundchecked -> live`, with
`failed` and `retired` exits. `soundchecked` is earned: a
per-performance check records who checked, the battery percentage
and the RF level, and a wireless pass needs at least 50% battery
and -95 dBm or better. A failed check knocks the channel to
`failed`; it must be re-patched and re-checked.

Quick-change handoffs pass a pack between performers mid-show. They
form a chain in show-minute order — the first giver wears the pack
now, each later giver received it in the previous handoff — and a
break in the chain is refused. Handoffs complete in order and move
the channel's wearer; cancelling is only safe at the end of the
chain, where nothing depends on it.

Faults are reported against a channel (optionally at a performance)
with a severity. High and critical faults fail the channel
outright, and any open fault blocks it from going live or passing a
check until resolved in writing. `readiness` answers for one
performance: every plotted channel patched, fault-free and holding
a passing check for that performance, or each blocker named — it
exits 1 when the answer is no.
