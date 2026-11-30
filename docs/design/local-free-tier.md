# Local free tier

Linear: TIN-8889. Design only. Nothing in this note is built.

Jess's words, TIN-8889, 2026-11-30:

> public, base "local" orented user fee-free so longas their IP is in easter seaboard, this could be a vecor for inviting users into our email list and contact ist (with dfaeult consent_)

Every open choice below is marked **Question for Jess**. The note lists the
choices and does not make them. The consent section is a summary for her
decision. It is not legal advice, and the legal call is hers (TIN-2345).

## What the words ask for

| Her words | Reading in this note |
|---|---|
| "public" | Anyone can open search.xoxd.ai and search. No sign-in for the base tier |
| "base \"local\" orented user" | The base tier is for people near here |
| "fee-free so longas their IP is in easter seaboard" | A visitor whose address is in the eastern seaboard pays nothing |
| "a vecor for inviting users into our email list and contact ist" | The free tier shows an invitation to join the lists |
| "with dfaeult consent_" | The invitation starts from yes. What that may mean in law is the consent section |

## Deciding locality

The decision is made at the edge, once per request, from headers the edge
adds. The application never reads or stores the address for this purpose.

Cloudflare adds `CF-IPCountry` to every proxied request when IP geolocation is
on. Its "Add visitor location headers" managed transform adds `cf-region`,
`cf-region-code`, `cf-ipcity`, `cf-postal-code` and others. The check is:

1. `CF-IPCountry` equals `US`.
2. `cf-region-code` is in the configured list of states.

The edge then sets one request header for the origin, for example
`X-Xoxd-Local: 1`, and strips any copy of that header a client sent. The
origin reads only that one bit. It never sees the region or the city. The
state list is configuration, so the boundary changes without a code change.

Limits of this method:

- It decides by address, not by person. A resident who travels reads as not
  local. A visitor who uses a VPN exit in Virginia reads as local.
- Tor exits carry the country code `T1` and have no region. Visitors on the
  onion service have no client address at all. All of them read as not local.
- Region data for mobile carriers is often wrong by a state or more.
- The origin must accept the header only from the edge. If a request can reach
  the origin another way, a client can forge the bit.

Open choices:

- **Question for Jess:** which states count as the eastern seaboard? The 14
  Atlantic coast states are Maine, New Hampshire, Massachusetts, Rhode Island,
  Connecticut, New York, New Jersey, Delaware, Maryland, Virginia, North
  Carolina, South Carolina, Georgia and Florida. Pennsylvania, Vermont and the
  District of Columbia have no Atlantic coast and are often counted anyway.
- **Question for Jess:** is search.xoxd.ai served through Cloudflare's proxy
  today, or would this design put it there? This note has not checked the
  live DNS. The headers exist only on proxied requests.
- **Question for Jess:** what does a visitor outside the area get? The choices
  are the same search with no invitation, the same search with a note that
  the free tier is local, a rate limit, or a paid tier.
- **Question for Jess:** what do Tor and onion visitors get? They can never
  read as local. The onion service ships today under "Onion now, bridge later"
  (`bcf956f6`).
- **Question for Jess:** may a person who reads as not local claim locality
  another way, for example a postal code on the sign-up form?

## What fee-free implies

"fee-free so longas their IP is in easter seaboard" has a second half that
the words leave open: what happens when the address is elsewhere. Naming a
free tier implies some tier that is not free, now or later. Things that follow:

- The search page today has no account, no payment path and no metering by
  person. A paid tier needs all three. That is a project of its own.
- A paid tier needs a way to know a returning payer. That is sign-in, which
  the private index note also depends on.
- The source is AGPL-3.0-or-later and public. Anyone can run the same search.
  A fee would be for this instance's capacity and its local features. The
  software stays free of charge.
- The engines the instance asks have their own terms. A fee for results
  drawn from them may breach some of those terms. Each engine's terms need a
  read before any charge.
- A promise of "free for locals" is a public statement. Changing it later
  costs trust. The wording on the page should say what is promised and for
  how long.

Open choices:

- **Question for Jess:** is a paid tier planned, or is "fee-free" a statement
  that the local tier stays free with nothing else on offer?
- **Question for Jess:** if a paid tier is planned, what does it buy? The
  candidates are use from outside the area, a higher rate limit, the private
  index, or an API key.
- **Question for Jess:** what does the page promise locals, in her words?

## Invite flow

The invitation is one quiet element on the page for a visitor who reads as
local. It never blocks a search.

1. A visitor opens search.xoxd.ai. The edge sets the local bit.
2. The page shows a one-line invitation on the home page and in the footer of
   results. It names who is asking and what the list is for.
3. The visitor chooses it. A form opens with an email field, the consent
   wording and a submit button.
4. The visitor submits. The site sends one confirmation message with a link.
5. The visitor follows the link. Only then is the address on the list.
6. Every later message carries an unsubscribe link that works in one step.

Step 4 and step 5 are double opt-in. They are one of the choices in the
consent section, not a decision. The flow works with them removed.

A dismissed invitation stays dismissed through a cookie, in the same way the
preferences are kept. No server record is needed for a dismissal.

Open choices:

- **Question for Jess:** who is the sender? CAN-SPAM requires a clear sender
  and a valid physical postal address in every message.
- **Question for Jess:** what is the list for? The wording on the form must
  say it. "email list" and "contact ist" may be two lists with two purposes.
- **Question for Jess:** which mail system holds the list and sends the mail?
- **Question for Jess:** does the invitation show to every local visitor, or
  only after some number of searches?
- **Question for Jess:** does the form ask for anything besides an email
  address? Each extra field is more data to keep.

## Consent

Her words are "with dfaeult consent_". Two readings are possible. In the
first, a consent box on the sign-up form starts ticked. In the second, using
the free tier is itself treated as consent to be contacted. The second
reading needs an address the site does not have, so it only works together
with a sign-up step.

What the rules say, in plain terms:

- **US CAN-SPAM.** It allows commercial mail without consent given first. It
  is an opt-out rule. It requires honest headers and subject lines, a clear
  sender, a valid physical postal address, a working opt-out and an opt-out
  honored within 10 business days. A pre-ticked box is allowed under it.
- **GDPR.** Consent must be a clear affirmative act. A pre-ticked box is not
  consent (Recital 32, and the Court of Justice in Planet49, 2019). The rule
  follows the person, so it can reach a visitor from the European Union whose
  address reads as local, for example a traveller or a VPN user.
- **Some US state rules.** Several state privacy laws define consent as an
  affirmative act and say that a pre-ticked box or a dark pattern is not
  consent. Those definitions bite where the law requires consent. Many of
  these laws apply only above size thresholds. Which of them reach this
  service has not been checked.
- **Canada's CASL.** It requires opt-in consent for commercial mail. It
  matters only if Canadian addresses join the list.

The locality check lowers the share of visitors from outside the United
States. It does not bring it to zero.

The choices:

| Choice | What the visitor sees | CAN-SPAM | GDPR and affirmative-act state rules |
|---|---|---|---|
| A. Pre-ticked box | A box that starts ticked. Submitting joins the list | Meets it, with the required footer | Does not meet them |
| B. Unticked box | A box that starts empty. The visitor ticks it to join | Meets it | Meets them, if the wording is specific |
| C. The form is the consent | No box. The form's only purpose is to join, and the button says so | Meets it | Generally meets them, since submitting is the affirmative act |
| D. Double opt-in on top of A, B or C | A confirmation message with a link | Meets it | Adds proof of consent. It does not repair a pre-ticked box |
| E. Free use as consent | No form. Use of the free tier is treated as consent | No address to mail | Does not meet them |

Choice A is the literal reading of "dfaeult consent_". Choice C gives the
same low-effort path, one field and one button, without a pre-ticked box.

Open choices:

- **Question for Jess:** which of A, B, C or E, and with or without D?
- **Question for Jess:** does the list accept an address when the visitor
  reads as outside the United States?
- **Question for Jess:** should a lawyer read the form wording before it goes
  live? The call is hers under TIN-2345.

## Data kept

What the search keeps today, for reference:

- No account and no search history by person.
- The result cache keeps query text and results for at most 24 hours, with no
  client address.
- Valkey keeps a HyperLogLog of distinct askers per query. Its members are
  HMAC tags of the client address under a salt. It holds neither the query
  nor an address (`xoxd_search/clients.py`).
- The rate limit and bot detection count requests by client address in
  Valkey for short windows.

What this design would add:

| Data | Where | How long | Notes |
|---|---|---|---|
| The local bit | One request header | The request | Never written to a log or a database |
| Country and region | The edge only | The request | The origin never receives them |
| Client address | Nothing new | Nothing new | The locality check stores no address |
| Invitation dismissed | A cookie in the browser | Until cleared | No server record |
| Email address | The mail system | Until the person unsubscribes or asks for removal | Only after sign-up |
| Consent record | With the email address | As long as the address is kept | Time, form version and wording shown. This is the proof of consent |
| Unsubscribes | A suppression list | Indefinite | Needed so an address is never mailed again |

A consent record is stronger with the client address and time of the sign-up.
Keeping the address there conflicts with "no IP storage". The record can hold
the time, the form version and the confirmation click instead.

The email address must never be joined to searches. The sign-up form posts to
the mail system or to a separate small service. It does not post to the search
application, and the search application gets no list membership bit.

Open choices:

- **Question for Jess:** may the consent record hold the client address of
  the sign-up, or is "no IP storage" absolute?
- **Question for Jess:** how long is an address kept after the last message
  the person opened or the last time they confirmed?
- **Question for Jess:** who answers a removal or access request, and at what
  address?

## Not in this note

- The edge rule itself, the form, the mail system and the page changes. Each
  waits on the answers above.
- A paid tier's design.
- Any change to what the search logs today.
