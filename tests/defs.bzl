"""pytest_test: one pytest file as one Bazel py_test."""

load("@pypi//:requirements.bzl", "requirement")
load("@rules_python//python:py_test.bzl", "py_test")

def pytest_test(name, src, deps = [], data = [], **kwargs):
    py_test(
        name = name,
        srcs = ["pytest_main.py", src],
        main = "pytest_main.py",
        args = ["$(rootpath %s)" % src],
        deps = deps + [
            requirement("pytest"),
            requirement("pyyaml"),
        ],
        data = data,
        # No generated __init__.py in runfiles: vendor_test hashes the tree.
        legacy_create_init = False,
        **kwargs
    )
