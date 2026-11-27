# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run one pytest file as a Bazel test: pytest_main.py <file> [pytest args]."""

import sys

import pytest

if __name__ == "__main__":
    sys.exit(pytest.main(["-p", "no:cacheprovider", "-q", *sys.argv[1:]]))
