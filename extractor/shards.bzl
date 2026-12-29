"""Action rules for independent instruction shards."""

_PYTHON_TOOLCHAIN = "@rules_python//python:toolchain_type"

def _python_path(ctx):
    runtime = ctx.toolchains[_PYTHON_TOOLCHAIN].py3_runtime
    if not runtime.interpreter_path:
        fail("WRUH extraction requires the registered Nix Python runtime")
    return runtime.interpreter_path.rsplit("/", 1)[0]

def _load_inputs(ctx):
    return [ctx.file.image] + ctx.files.runtime_files + ctx.files.select_object + ctx.files.runtime_manifest

def _load_arguments(ctx):
    arguments = ["--artifact", ctx.file.image.path, "--closed-runtime"]
    for provider in ctx.files.runtime_files:
        arguments.extend(["--runtime-file", provider.path])
    if ctx.file.runtime_manifest:
        arguments.extend(["--runtime-manifest", ctx.file.runtime_manifest.path])
    if ctx.file.select_object:
        arguments.extend(["--select-object", ctx.file.select_object.path])
    if ctx.attr.strict_deps:
        arguments.append("--strict-deps")
    return arguments

def _bind_impl(ctx):
    ctx.actions.run(
        executable = ctx.attr._extractor[DefaultInfo].files_to_run,
        inputs = _load_inputs(ctx) + [ctx.file.catalog, ctx.file.metadata, ctx.file.metadata_manifest],
        outputs = [ctx.outputs.out, ctx.outputs.archive, ctx.outputs.manifest],
        arguments = _load_arguments(ctx) + ["--bind-catalog", ctx.file.catalog.path, "--output", ctx.outputs.out.path],
        env = {
            "GHOT_LIBSTDCXX_RLOCATION": ctx.file._libstdcxx.short_path[3:],
            "PATH": _python_path(ctx),
        },
        mnemonic = "WruhBindCatalog",
    )

def _load_attrs():
    return {
        "image": attr.label(allow_single_file = True, mandatory = True),
        "strict_deps": attr.bool(default = False),
        "runtime_files": attr.label_list(allow_files = True),
        "runtime_manifest": attr.label(allow_single_file = True),
        "select_object": attr.label(allow_single_file = True),
        "out": attr.output(mandatory = True),
        "manifest": attr.output(mandatory = True),
        "_extractor": attr.label(default = "//extractor:fresh_extract", executable = True, cfg = "exec"),
        "_libstdcxx": attr.label(default = "@nix_native_deps//:libstdcxx", allow_single_file = True, cfg = "exec"),
    }

bind_catalog = rule(
    implementation = _bind_impl,
    toolchains = [_PYTHON_TOOLCHAIN],
    attrs = dict(
        _load_attrs(),
        catalog = attr.label(allow_single_file = True, mandatory = True),
        metadata = attr.label(allow_single_file = True, mandatory = True),
        metadata_manifest = attr.label(allow_single_file = True, mandatory = True),
        archive = attr.output(mandatory = True),
    ),
)

def _shard_impl(ctx):
    runtime = ctx.file._libstdcxx.short_path
    ctx.actions.run(
        executable = ctx.attr._extractor[DefaultInfo].files_to_run,
        inputs = _load_inputs(ctx) + [ctx.file.selector] + ctx.files.load_manifest,
        outputs = [ctx.outputs.out, ctx.outputs.manifest],
        arguments = _load_arguments(ctx) + (["--load-manifest", ctx.file.load_manifest.path] if ctx.file.load_manifest else []) + [
            "--selector",
            ctx.file.selector.path,
            "--output",
            ctx.outputs.out.path,
            "--shard-manifest",
            ctx.outputs.manifest.path,
        ],
        env = {
            "GHOT_LIBSTDCXX_RLOCATION": runtime[3:],
            "PATH": _python_path(ctx),
        },
        mnemonic = "WruhExtractShard",
    )

extract_shard = rule(
    implementation = _shard_impl,
    toolchains = [_PYTHON_TOOLCHAIN],
    attrs = dict(
        _load_attrs(),
        selector = attr.label(allow_single_file = True, mandatory = True),
        load_manifest = attr.label(allow_single_file = True),
    ),
)

def _merge_impl(ctx):
    if not ctx.files.shards:
        fail("No extraction jobs. Prepare and override the target catalog first.")
    args = ctx.actions.args()
    args.add("merge")
    args.add(ctx.file.catalog)
    args.add(ctx.file.metadata)
    args.add(ctx.file.metadata_manifest)
    args.add(ctx.outputs.out)
    args.add_all(ctx.files.shards)
    ctx.actions.run(
        executable = ctx.attr._merge[DefaultInfo].files_to_run,
        inputs = [ctx.file.catalog, ctx.file.metadata, ctx.file.metadata_manifest] + ctx.files.shards,
        outputs = [ctx.outputs.out],
        arguments = [args],
        env = {"PATH": _python_path(ctx)},
        mnemonic = "WruhMergeShards",
    )

merge_shards = rule(
    implementation = _merge_impl,
    toolchains = [_PYTHON_TOOLCHAIN],
    attrs = {
        "catalog": attr.label(allow_single_file = True, mandatory = True),
        "metadata_manifest": attr.label(allow_single_file = True, mandatory = True),
        "metadata": attr.label(allow_single_file = True, mandatory = True),
        "out": attr.output(mandatory = True),
        "shards": attr.label_list(allow_files = True),
        "_merge": attr.label(default = "//extractor:merge_fresh", executable = True, cfg = "exec"),
    },
)
