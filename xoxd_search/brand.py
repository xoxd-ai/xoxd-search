# SPDX-License-Identifier: AGPL-3.0-or-later
"""DRAFT brand strings for search.xoxd.ai, for Jess to edit (TIN-8889).

Jess, TIN-8889 ``a265257f``, on the display name, motto and about text: "I-81
drafts, you edit". Every string here is a DRAFT.

Nothing renders ``DISPLAY_NAME``, ``MOTTO`` or ``ABOUT`` yet. They go live only
after she edits them, by a change that wires them into the page.

The page does render the three placeholder lines in ``PAGE_STRINGS``, on her
answers in TIN-8889 ``e280c60f``: "Remove promises now" and "One page, busy
sign". Each is a neutral placeholder for her edit. None states what the
service keeps, for how long or who receives a search.

Each string is drawn only from words already on the record. ``SOURCES`` names
the record for each one. No claim is added: the about text says what the site
does (it asks third-party engines) and credits SearXNG (XL-ATTR-004).
"""

from __future__ import annotations

DRAFT = True

# DRAFT. Her words, f126ac02: "branding xoxd.ai search". The lower-case
# "xoxd.ai" follows the xoxd.ai copy ruling of 2026-11-19 (TIN-4435, TIN-8495).
DISPLAY_NAME = "xoxd.ai search"

# DRAFT. The last sentence of the xoxd.ai home thesis, word for word
# (src/content/copy/home-thesis.md).
MOTTO = "Down to metal, owned by you."

# DRAFT. "for the locality" and "for locals" are hers (5a98fc57, f126ac02).
# The SearXNG credit and licence are facts of this repository.
ABOUT = (
    "xoxd.ai search is search for locals, a public benefit tool for the locality. "
    "It sends each search to third-party search engines and shows their results. "
    "It runs SearXNG, an open metasearch engine by the SearXNG developers, "
    "under the AGPL-3.0-or-later licence. "
    "The source code is at https://github.com/xoxd-ai/xoxd-search."
)

# DRAFT. Placeholder. It stands on the About page where the upstream promises
# of no stored search data and no third-party sharing stood. It makes no
# retention claim: the full statement is hers to write.
STORAGE_NOTE = "A full statement of what this service keeps is coming."

# DRAFT. Placeholder. It stands above the results when engines failed, and the
# page lists their names after it.
ENGINES_NOTICE = "These search engines did not answer:"

# DRAFT. Placeholder. It shows under the search box from submit until the
# result page arrives.
BUSY_LINE = "Asking the search engines."

# The placeholder lines a template may render, by name. ``DISPLAY_NAME``,
# ``MOTTO`` and ``ABOUT`` are not here: they wait for her edit.
PAGE_STRINGS = {
    "STORAGE_NOTE": STORAGE_NOTE,
    "ENGINES_NOTICE": ENGINES_NOTICE,
    "BUSY_LINE": BUSY_LINE,
}

SOURCES = {
    "DISPLAY_NAME": "TIN-8889 f126ac02, her words 'branding xoxd.ai search'; lower case by TIN-4435 and TIN-8495",
    "MOTTO": "xoxd.ai src/content/copy/home-thesis.md, last sentence, word for word",
    "ABOUT": "TIN-8889 5a98fc57 'for the locality', f126ac02 'for locals'; SearXNG credit per XL-ATTR-004",
    "STORAGE_NOTE": "TIN-8889 e280c60f 'Remove promises now'; placeholder, no retention claim",
    "ENGINES_NOTICE": "TIN-8889 e280c60f 'Yes, all of it as drafts'; search-ux review finding 2; placeholder",
    "BUSY_LINE": "TIN-8889 e280c60f 'One page, busy sign'; placeholder",
}
