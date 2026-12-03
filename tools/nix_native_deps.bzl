"""Local Python source inputs for WRUH. Native runtime comes from IFRL."""

_ANGR_ENV = "GHOT_NIX_ANGR_ROOT"


def _angr_repository_impl(ctx):
    root = ctx.os.environ.get(_ANGR_ENV)
    if not root or not root.startswith("/nix/store/"):
        fail("{} must name an immutable Nix store output".format(_ANGR_ENV))
    site = ctx.path(root + "/lib/python3.12/site-packages")
    if not site.get_child("angr/__init__.py").exists:
        fail("{} lacks the Python 3.12 angr package".format(_ANGR_ENV))
    ctx.symlink(site, "site-packages")
    ctx.file("BUILD.bazel", """\
load("@rules_python//python:defs.bzl", "py_library")
package(default_visibility = ["//visibility:public"])
py_library(
    name = "pkg",
    srcs = glob(["site-packages/angr/**/*.py"]),
    data = glob(["site-packages/angr/**/*", "site-packages/angr-*.dist-info/**/*"], exclude = ["**/*.py", "**/__pycache__/**"]),
    imports = ["site-packages"],
    deps = ["@wruh_pypi//{}:pkg".format(name) for name in [
        "angr_data", "archinfo", "cachetools", "capstone", "cffi", "cle",
        "cxxheaderparser", "gitpython", "lmdb", "msgspec", "mulpyplexer",
        "networkx", "platformdirs", "protobuf", "psutil", "pycparser",
        "pydemumble", "pypcode", "pyvex", "rich", "sortedcontainers", "sympy",
        "typing_extensions", "z3_solver",
    ]],
)
""")


_angr_repository = repository_rule(
    implementation = _angr_repository_impl,
    configure = True,
    environ = [_ANGR_ENV],
    local = True,
)


def _angr_extension_impl(_module_ctx):
    _angr_repository(name = "nix_angr")


nix_angr = module_extension(implementation = _angr_extension_impl)


_AYXG_SOURCE_ENV = "WRUH_AYXG_SOURCE"


def _ayxg_repository_impl(ctx):
    root = ctx.os.environ.get(_AYXG_SOURCE_ENV)
    if not root or not root.startswith("/nix/store/"):
        fail("{} must name an immutable Nix store source".format(_AYXG_SOURCE_ENV))
    package = ctx.path(root + "/python/ayxg")
    if not package.get_child("__init__.py").exists:
        fail("{} lacks python/ayxg/__init__.py".format(_AYXG_SOURCE_ENV))
    ctx.symlink(ctx.path(root + "/python"), "python")
    ctx.file("BUILD.bazel", """load("@rules_python//python:defs.bzl", "py_library")
package(default_visibility = ["//visibility:public"])
py_library(
    name = "ayxg",
    srcs = glob(["python/ayxg/*.py"], exclude = ["python/ayxg/z3.py", "python/ayxg/fp_z3.py"]),
    data = ["python/ayxg/py.typed"],
    imports = ["python"],
)
py_library(
    name = "z3",
    srcs = ["python/ayxg/z3.py", "python/ayxg/fp_z3.py"],
    imports = ["python"],
    deps = [":ayxg", "@shared_angr//:pkg"],
)
""")


ayxg_python_repository = repository_rule(
    implementation = _ayxg_repository_impl,
    configure = True,
    environ = [_AYXG_SOURCE_ENV],
    local = True,
)


def _equanimity_repository_impl(ctx):
    source = ctx.getenv("WRUH_EQUANIMITY_SOURCE", "")
    if not source.startswith("/nix/store/") or not ctx.path(source + "/equanimity/__init__.py").exists:
        fail("Run Bazel in the pinned WRUH dev shell")
    ctx.symlink(ctx.path(source + "/equanimity"), "equanimity")
    imports = ["."]
    for i, path in enumerate(ctx.getenv("WRUH_ASPECTLIB_PATH", "").split(":")):
        if not path.startswith("/nix/store/"):
            fail("WRUH_ASPECTLIB_PATH must contain pinned Python package directories")
        name = "extra{}".format(i)
        ctx.symlink(ctx.path(path), name)
        imports.append(name)
    ctx.file("BUILD.bazel", """load("@rules_python//python:defs.bzl", "py_library")
py_library(
    name = "backend",
    srcs = glob(["equanimity/**/*.py", "extra*/**/*.py"]),
    deps = ["@shared_angr//:pkg", "@wruh_ayxg//:z3"],
    imports = %s,
    visibility = ["//visibility:public"],
)
""" % repr(imports))


equanimity_repository = repository_rule(
    implementation = _equanimity_repository_impl,
    configure = True,
    local = True,
)
