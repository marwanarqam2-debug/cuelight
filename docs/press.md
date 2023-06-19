# Press and reviews

Press nights are managed as a funnel with a seat budget and an
embargo, not as a list of free tickets. Media **outlets** (newspaper,
magazine, broadcast, online, podcast, blog; national/regional/local/
trade reach) hold **contacts** — critics, editors, photographers,
producers, presenters — with unique codes and emails. Inactive
outlets and contacts receive no invitations.

Each performance that admits the press first gets an **allocation**:
a seat cap carved out of the house, an RSVP deadline before curtain,
and an embargo moment that cannot lift before curtain. Invitations
draw against the cap — invited, accepted and attended seats count;
declined and cancelled ones free theirs — and a revised cap cannot
strand seats already committed.

```bash
cuelight press outlet-add gazette "The Gazette" newspaper --reach national
cuelight press contact-add GAZETTE vera "Vera Critic" vera@gazette.example
cuelight press allocation-set 12 20 2022-10-01T17:00 2022-10-03T00:00
cuelight press invite 12 VERA 2022-09-25T10:00 --seats 2
cuelight press chase 2022-10-02T09:00
cuelight press rsvp-accept 1 2022-09-26T10:00
cuelight press attend 1 2022-10-02T19:30
cuelight press review-add 1 2022-10-03T08:00 rave --stars 4.5 \
    --headline "A Hamlet for the ages"
cuelight press quote-add 1 "Utterly electrifying"
cuelight press quote-approve 1 2022-10-03T12:00
cuelight press quote-use 1 "front-of-house poster"
cuelight press quote-sheet HAMLET
cuelight press report HAMLET
cuelight press outlet-report GAZETTE
cuelight press breaches
```

## Invitations

An invitation walks `invited -> accepted/declined -> attended/
no_show`, and can be cancelled while live. One critic holds at most
one live invitation per performance; after declining or cancelling
they may be invited again. Accepting after the RSVP deadline is
refused unless `--allow-late` seats them anyway; declining late is
always allowed. `chase` lists invitations still unanswered past
their deadline while curtain is still ahead.

Attendance is only recorded inside the show window (two hours before
curtain to three hours after the scheduled end), and a no-show is
only known after curtain, so both facts stay honest in the record.

## Reviews and the embargo

A review is recorded against an **attended** invitation, one per
invitation. Ratings are half-stars from 0 to 5, and the verdict word
must agree with them: `rave` is 4.5–5, `positive` 3.5–4, `mixed`
2.5–3, `negative` 1.5–2, `pan` 0–1; an unrated review may carry any
verdict. Publishing before curtain is refused. Publishing inside
the embargo is not refused — the review is already out — but it is
recorded as an **embargo breach**, visible on the outlet's record
and in `press breaches`, so the next invitation decision is informed.

Retracting a review requires a reason and retires every pull quote
taken from it, so marketing never prints words the outlet withdrew.

## Pull quotes

Quotes walk `proposed -> approved/rejected -> in_use -> retired`.
Approval stamps who approved and when; putting a quote into use
records where it ran. Only quotes from published reviews can be
approved or used. `quote-sheet` prints a production's approved and
in-use quotes best-stars-first with attribution (defaulting to
"critic, outlet"), ready for a poster or programme.

## Reports

`report` summarises a production's press: invitations by status,
response/attendance/no-show rates, reviews, average stars, verdict
split, embargo breaches and live quotes. `outlet-report` is the same
track record from the outlet's side, across every production.
