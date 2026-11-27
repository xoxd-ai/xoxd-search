# SPDX-License-Identifier: AGPL-3.0-or-later
# pylint: disable=missing-module-docstring
# The output of `python -m searx.version freeze` for upstream fd29de6c55
# (commit date 2026-09-02), written by hand because the image has no git and no
# .git tree. Without it searx/version.py runs `git` at import and the webapp
# fails to start (TIN-8889). //tests:version_test checks it against the pin.

VERSION_STRING = "2026.9.2+fd29de6c55"
VERSION_TAG = "2026.9.2+fd29de6c55"
DOCKER_TAG = "2026.9.2-fd29de6c55"
GIT_URL = "https://github.com/xoxd-ai/xoxd-search"
GIT_BRANCH = "main"
