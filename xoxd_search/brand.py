# SPDX-License-Identifier: AGPL-3.0-or-later
"""Brand strings for search.xoxd.ai (TIN-8889).

Jess set the name, the credit, the motto, the engines notice, the About line
and the footer in TIN-8889 ``edc04c4a``. Her "curtosy" ships as "courtesy".
Those strings are hers and carry no DRAFT mark.

Two lines are still DRAFT placeholders for her edit, on her answers in
TIN-8889 ``e280c60f``: the storage note on About and the busy line. Neither
states what the service keeps, for how long or who receives a search.
``DRAFTS`` names them. No page renders a DRAFT line: ``PAGE_STRINGS`` leaves
them out until Jess writes the final words.

``SOURCES`` names the record for each string.
"""

from __future__ import annotations

# Jess, edc04c4a: "Great Falls Metasearch, curtosy of xoxd.ai". The tab title
# and the wordmark show the name. The credit stands next to it.
DISPLAY_NAME = "Great Falls Metasearch"
CREDIT = "courtesy of xoxd.ai"

# Jess, edc04c4a: "No motto". Nothing renders it.
MOTTO = ""

# Jess, edc04c4a, About first paragraph: "One line for now".
ABOUT = "Great Falls Metasearch is run by xoxd.ai in Lewiston, Maine."

# Jess, edc04c4a. ``engines_notice`` fills in n and total.
ENGINES_NOTICE = "{n} of {total} search engines did not answer."

# Jess, edc04c4a, footer on every page.
FOOTER = "Backend infrastructure may include offsite burst compute provided by Modal Labs and GCP."

# DRAFT. Placeholder, not rendered. Its place is the About page, after the
# page text, where the upstream promises of no stored search data and no
# third-party sharing stood. It makes no retention claim: the full statement
# is hers to write.
STORAGE_NOTE = "A full statement of what this service keeps is coming."

# DRAFT. Placeholder, not rendered. Its place is under the search box from
# submit until the result page arrives. Until then the busy sign is the
# spinner alone.
BUSY_LINE = "Asking the search engines."

DRAFTS = frozenset({"STORAGE_NOTE", "BUSY_LINE"})

# The lines a template may render, by name. ``MOTTO`` is not here: it is empty
# and not rendered. No DRAFT line is here: a placeholder never reaches a
# visitor. ``ABOUT`` is the first paragraph of each about.md.
PAGE_STRINGS = {
    "DISPLAY_NAME": DISPLAY_NAME,
    "CREDIT": CREDIT,
    "FOOTER": FOOTER,
}

SOURCES = {
    "DISPLAY_NAME": "TIN-8889 edc04c4a 'Great Falls Metasearch, curtosy of xoxd.ai'",
    "CREDIT": "TIN-8889 edc04c4a 'Great Falls Metasearch, curtosy of xoxd.ai', spelled courtesy",
    "MOTTO": "TIN-8889 edc04c4a 'No motto'",
    "ABOUT": "TIN-8889 edc04c4a 'One line for now', the option's line",
    "ENGINES_NOTICE": "TIN-8889 edc04c4a '{n} of {total} search engines did not answer.'",
    "FOOTER": "TIN-8889 edc04c4a 'Translator and search, your words', the option's sentence",
    "STORAGE_NOTE": "TIN-8889 e280c60f 'Remove promises now'; placeholder, no retention claim",
    "BUSY_LINE": "TIN-8889 e280c60f 'One page, busy sign'; placeholder",
}


def engines_notice(n: int, total: int) -> str:
    """The line above the results when ``n`` of ``total`` engines did not
    answer."""
    return ENGINES_NOTICE.format(n=n, total=total)
