# SPDX-License-Identifier: AGPL-3.0-or-later
"""xoxd-search: the result cache, typeahead and embedding client of search.xoxd.ai.

The modules here import nothing from ``searx``, so they test without the
SearXNG settings loader. The thin adapters in the vendored tree
(``searx/plugins/pg_cache.py`` and the ``/suggest`` route in ``searx/webapp.py``)
call into them.
"""
