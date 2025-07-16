# Licensed spectrum and RF coordination

The `rf` command group manages the venue's licensed spectrum estate:
the licences that make transmission lawful, the channels coordinated
inside each band, the physical devices, and who wears what, when.
The `sound` group coordinates one production's channel plot; `rf` is
the licensing layer underneath it, across every production.

## Licences and channels

`rf licence-add CODE HOLDER AUTHORITY NUMBER BAND_LOW_KHZ
BAND_HIGH_KHZ FROM TO MAX_CHANNELS [--notes TEXT]` records a spectrum
licence: band edges in kHz (606500 is 606.500 MHz), a validity
window, and a cap on simultaneous channels. One authority's licence
number is recorded once. `licence-show` reports the band width, how
many carriers fit it at the 400 kHz coordination spacing, and the
effective capacity (the smaller of spacing capacity and the cap).
`licence-status CODE active|suspended|revoked` suspends,
reactivates or revokes; revocation is final.

`rf channel-add CODE LICENCE FREQUENCY_KHZ [--label TEXT]` coordinates
one carrier. The frequency must lie inside the licence band, and no
two live (planned or active) channels on one licence sit closer than
400 kHz. Channels walk `planned -> active -> retired` (planned may
retire directly); activation needs an active licence, and retiring a
channel with scheduled assignments is refused until they are
cancelled. Retiring frees the spectrum for a new carrier.

## Devices

`rf device-add CODE bodypack|handheld|iem|comms SERIAL
[--battery-type TEXT] [--notes TEXT]` registers one unit by its
unique serial. Devices walk `available -> in_service`, either may go
`faulty` (and back to `available` after repair), and any may retire
except while carrying a scheduled assignment.

## Assignments and the hard rules

`rf assign CODE DEVICE CHANNEL PRODUCTION WEARER STARTS_AT ENDS_AT
[--role-label TEXT]` books one device on one channel to one wearer
for a window of at most seven days. It is refused, naming the rule,
when:

- the licence is suspended or revoked, or does not cover the whole
  window;
- the channel is not active, or the device is faulty or retired;
- the device or the channel is already assigned at that time, or the
  wearer already wears a device in that production at that time;
- another live carrier anywhere in the building sits inside the
  400 kHz spacing at that time, whatever licence it runs under; or
- the licence's simultaneous-channel cap would be passed at the
  busiest overlapping moment (staggered calls that never peak past
  the cap are allowed).

`assignment-cancel CODE [--reason TEXT]` cancels a scheduled
assignment and frees device, channel, wearer and cap.
`assignment-complete CODE AT` closes out a call that ran;
`no-show CODE AT` closes one whose wearer never collected the device,
once the window has ended.

## Interference incidents

`rf incident-add CODE CHANNEL low|medium|high|critical DESCRIPTION
REPORTED_AT [--assignment CODE]` logs interference against a channel
(and the assignment it hit, which must run on that channel).
Incidents walk `open -> investigating -> resolved`:
`incident-investigate CODE` starts triage, and
`incident-resolve CODE RESOLUTION AT` closes it with the fix in
writing, no earlier than it was reported. A resolved incident cannot
be resolved again.

## Reports

- `rf expiry-report AS_OF [--within-days N]` — live licences expiring
  inside the window, already-expired ones flagged; exits 1 when any
  are listed.
- `rf channel-plan PRODUCTION ON` — the production's carriers for a
  date in frequency order, each with its gap to the next carrier;
  exits 1 when any gap is under 400 kHz (possible between
  non-overlapping calls on different licences).
- `rf utilisation-report FROM TO` — per licence: channels, active
  channels, assignments and minutes in the window, peak simultaneous
  carriers against the cap, and open incidents.
- `rf digest AS_OF` — active licences and channels, licences expiring
  within 30 days, unresolved incidents (critical ones counted),
  faulty devices, future assignments stranded on non-active licences,
  and assignments today; exits 1 when anything needs attention.
