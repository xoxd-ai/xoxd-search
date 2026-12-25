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

# One batch call for the test rows and one for the build row, from the repository cache only. The image
# build needs its base in that cache.
# The targets of the rows with Bazel on this host. Local and non-qualifying.
test-local:
    @echo "test-local: local, non-qualifying (not GF execution)" >&2
    cd {{quote(justfile_directory())}} && bazel --batch test --config=offline //tests:brand_test //tests:cache_test //tests:gftb_test //tests:image_test //tests:justfile_test //tests:pilot_test //tests:settings_test //tests:stage_test //tests:suggest_test //tests:theme_test //tests:vendor_test //tests:version_test //tests:widget_test //tests:smoke_test
    cd {{quote(justfile_directory())}} && bazel --batch build --config=offline //image:image
