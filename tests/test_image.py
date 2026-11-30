# SPDX-License-Identifier: AGPL-3.0-or-later
"""The image's Granian settings (TIN-8889, G2).

Upstream's container runs one Granian worker with 4 blocking threads. Searches,
image proxy misses and the kubelet probes all shared those 4 threads, so about
4 slow searches made the probes time out. The image sets 2 workers of 16
blocking threads, with backpressure at 16 requests per worker so a full worker
leaves new connections in the socket backlog.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
BUILD = (ROOT / "image/BUILD.bazel").read_text()


def _image_env() -> dict[str, str]:
    block = re.search(r'oci_image\(\s*name = "image",.*?\n\)', BUILD, re.S).group(0)
    env = re.search(r"env = (\{.*?\}),\n", block, re.S).group(1)
    return ast.literal_eval(env.replace("APP", repr("/usr/local/searxng")))


def test_image_sets_granian_workers_threads_and_backpressure():
    env = _image_env()
    assert env["GRANIAN_WORKERS"] == "2"
    assert env["GRANIAN_BLOCKING_THREADS"] == "16"
    assert env["GRANIAN_BACKPRESSURE"] == "16"
    assert int(env["GRANIAN_BACKPRESSURE"]) <= int(env["GRANIAN_BLOCKING_THREADS"])


def test_image_keeps_its_other_env():
    env = _image_env()
    assert env["PYTHONPATH"] == "/usr/local/searxng"
    assert env["SEARXNG_ONNX_MODEL_DIR"] == ""


def test_entrypoint_runs_granian_which_reads_the_env():
    entry = (ROOT / "third_party/searxng/container/entrypoint.sh").read_text()
    assert "exec /usr/local/searxng/.venv/bin/granian searx.webapp:app" in entry
    assert "--workers" not in entry and "--blocking-threads" not in entry
