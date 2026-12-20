set shell := ["bash", "-euo", "pipefail", "-c"]
root := justfile_directory()

# Bazel reads .bazelrc, which sets the same python bootstrap flag that every
# row in .github/lanes.json passes, so these runs build the actions GF builds.

_default:
    @just --list

# Every test row of .github/lanes.json, the targets GF runs on a pushed head.
check:
    cd {{ root }} && bazelisk test $(jq -r '.actions[] | select(.command == "test") | .targets[]' .github/lanes.json)

# The release artifact: run every test row, build //image:image and print its
# digest, the sha256 that blahaj tofu/stacks/searxng pins. The build pulls the
# base image by digest, so run it where GF's image row runs. Pushing stays
# `bazelisk run //image:push`, which needs a registry write credential.
release:
    #!/usr/bin/env bash
    set -euo pipefail
    cd {{ root }}
    trap 'bazelisk shutdown' EXIT
    bazelisk test $(jq -r '.actions[] | select(.command == "test") | .targets[]' .github/lanes.json)
    bazelisk build //image:image //image:image.digest
    digest_file="$(bazelisk cquery --output=files //image:image.digest 2>/dev/null)"
    cat "$digest_file"
    echo
