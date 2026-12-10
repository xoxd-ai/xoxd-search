# SPDX-License-Identifier: AGPL-3.0-or-later
"""The two local marks on the home page (TIN-9053).

Jess, December 10, 2026: "we should also add the lewiston chamber of commerce
logo, maine / town crest etc", and her ruling the same day, "Chamber and city,
no state seal". The home page shows the two as one quiet row of links. The
About page credits each one.

Neither file came with a licence or brand terms, and neither organization
has been asked. Each is shown by Jess's decision of December 10, 2026. The
credit says that permission is still to be confirmed.

The city's site serves its 2021 logo, the honeycomb with "1863", and no seal
file. That logo is the city mark here.

``ground`` is the ground each file is drawn for: the chamber's logo is green
and grey for a light ground, the city's logo is white for a dark one. The row
sets each on its own ground, so both read in light and dark mode without a
change to either file.
"""

from __future__ import annotations

MARKS = [
    {
        "name": "Lewiston Auburn Metropolitan Chamber of Commerce",
        "href": "https://lametrochamber.com/",
        "file": "lewiston-auburn-chamber-logo.png",
        "alt": "Lewiston Auburn Metropolitan Chamber of Commerce",
        "width": 1261,
        "height": 420,
        "ground": "light",
        "source": "https://lametrochamber.com/wp-content/uploads/2021/01/LAMCC_Logo_Horiz_CMYK.png",
        "sha256": "188c3191970faa8d220c89e4d21d76a21df0eae06c73a44463203caafa1330a2",
        "credit": (
            "The Lewiston Auburn Metropolitan Chamber of Commerce logo is the chamber's mark, "
            "from lametrochamber.com. xoxd.ai shows it by its decision of December 10, 2026. "
            "The chamber's permission is not yet confirmed."
        ),
    },
    {
        "name": "City of Lewiston, Maine",
        "href": "https://www.lewistonmaine.gov/",
        "file": "city-of-lewiston-logo.png",
        "alt": "City of Lewiston, Maine logo",
        "width": 287,
        "height": 248,
        "ground": "dark",
        "source": "https://www.lewistonmaine.gov/ImageRepository/Document?documentId=19732",
        "sha256": "724adcaba80ea3fb39a6cec9aa770c4b6b9640fa7ce9b2427a3b6875791466c4",
        "credit": (
            "The City of Lewiston, Maine logo is the city's mark, from lewistonmaine.gov. "
            "xoxd.ai shows it by its decision of December 10, 2026. "
            "The city's permission is not yet confirmed."
        ),
    },
]

# Said once under the credits on About.
NOT_AFFILIATED = "Neither the chamber nor the city runs this site or has endorsed it."
