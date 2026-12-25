# xoxd-search: the one command is `just test` (TIN-8889, TIN-8469).

set shell := ["bash", "--noprofile", "--norc", "-eu", "-o", "pipefail", "-c"]

default:
    @just --list

# Nothing builds on this host. GF's head work runs the same rows for every pushed head, so whichever
# asks second gets the stored result. Pass labels a row names to ask for some of them. gf-test and
# gf-reapi-credhelper come from GloriousFlywheel's services/gf-reapi-cell/cmd/gf-test.
# Ask the GF cell for the rows of .github/lanes.json over the work tree as it is.
[positional-arguments]
test *args:
    @command -v gf-test >/dev/null || { echo "The installed GF package must include gf-test and gf-reapi-credhelper." >&2; exit 2; }
    @exec gf-test -rows-only -include-builds -root {{quote(justfile_directory())}} -from {{quote(invocation_directory())}} "$@"

# The test rows with Bazel on this host, from the repository cache only, one batch call. Local and non-qualifying.
test-local:
    @echo "test-local: local, non-qualifying (not GF execution)" >&2
    cd {{quote(justfile_directory())}} && bazel --batch test --config=offline //tests:all
