"""Audit reviewed dependency graphs in explicit development or registry mode."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[1]
DIRECT = {"zcall", "zplugin", "zguard"}
NATIVE = {"zharness", "zcall", "zconv", "zplugin", "zsys", "zguard"}
MACROS = {"zplugin-macros", "syn", "quote", "proc-macro2", "unicode-ident"}
WASM = {"wasmi", "wasmi_core", "wasmi_ir", "wasmi_collections",
        "wasmparser", "spin", "libm", "bitflags"}
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
GIT = {name: f"https://github.com/LIghtJUNction/{name}.git"
       for name in ("zcall", "zconv", "zplugin", "zsys", "zguard")}
GIT["zplugin-macros"] = GIT["zplugin"]
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
                     r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
EDGES = {
    "zharness": {"zcall", "zguard", "zplugin"}, "zcall": {"zconv"},
    "zconv": set(), "zguard": set(), "zsys": set(),
    "zplugin": {"wasmi", "zplugin-macros", "zsys"},
    "zplugin-macros": {"proc-macro2", "quote", "syn"},
    "proc-macro2": {"unicode-ident"}, "quote": {"proc-macro2"},
    "syn": {"proc-macro2", "quote", "unicode-ident"}, "unicode-ident": set(),
    "wasmi": {"spin", "wasmi_collections", "wasmi_core", "wasmi_ir", "wasmparser"},
    "wasmi_core": {"libm"}, "wasmi_ir": {"wasmi_core"},
    "wasmparser": {"bitflags"}, "wasmi_collections": set(),
    "spin": set(), "libm": set(), "bitflags": set(),
}
ROOT_FEATURES = {"default": ["std"], "std": ["zplugin/std"], "wasm": ["zplugin/wasm"]}
CASES = {
    "core": (["--no-default-features"], set()),
    "default": ([], {"default", "std"}),
    "wasm-no-std": (["--no-default-features", "--features", "wasm"], {"wasm"}),
    "all": (["--all-features"], {"default", "std", "wasm"}),
}
FIXED_FEATURES = {
    "zcall": set(), "zconv": set(), "zguard": set(), "zsys": {"dylib"},
    "zplugin-macros": set(), "proc-macro2": {"default", "proc-macro"},
    "quote": {"default", "proc-macro"},
    "syn": {"clone-impls", "default", "derive", "full", "parsing", "printing", "proc-macro"},
    "unicode-ident": set(), "bitflags": set(), "libm": set(),
    "spin": {"mutex", "rwlock", "spin_mutex"},
    "wasmi": {"libm", "portable-dispatch", "stable", "validate"},
    "wasmi_core": {"libm"}, "wasmi_ir": set(), "wasmi_collections": set(),
    "wasmparser": {"features", "validate"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_manifest(manifest, mode="development"):
    require(mode in ("development", "registry"), "unknown audit mode")
    package = manifest.get("package", {})
    require(package.get("name") == "zharness" and isinstance(package.get("version"), str)
            and VERSION.fullmatch(package["version"]), "unexpected root package identity")
    require(not any(manifest.get(key) for key in
                    ("dev-dependencies", "build-dependencies", "target", "patch", "replace")),
            "extra dependency tables require review")
    require(not manifest.get("workspace", {}).get("dependencies"),
            "workspace dependency fallback requires review")
    dependencies = manifest.get("dependencies", {})
    require(set(dependencies) == DIRECT, "direct dependency set requires review")
    for name, dependency in dependencies.items():
        source_key = "git" if mode == "development" else "version"
        require(isinstance(dependency, dict)
                and set(dependency) <= {source_key, "default-features", "features"},
                f"{name}: mixed or unsupported dependency selectors")
        require(dependency.get("default-features") is False,
                f"{name}: default features must remain disabled")
        require(dependency.get("features", []) == (["macros"] if name == "zplugin" else []),
                f"{name}: dependency features require review")
        if mode == "development":
            require(dependency.get("git") == GIT[name],
                    f"{name}: development requires the canonical Git default branch without version")
        else:
            pin = dependency.get("version", "")
            require(isinstance(pin, str) and pin.startswith("=") and VERSION.fullmatch(pin[1:]),
                    f"{name}: registry audit requires an exact version")
    require(manifest.get("features") == ROOT_FEATURES, "root feature rules require review")


def validate_lock(manifest, lock, mode="development"):
    validate_manifest(manifest, mode)
    entries = lock.get("package", [])
    require(lock.get("version") == 4 and isinstance(entries, list)
            and len(entries) == len(EDGES)
            and {item.get("name") for item in entries} == set(EDGES),
            "lock must contain exactly one package for every reviewed dependency")
    packages = {item["name"]: item for item in entries}
    for name, item in packages.items():
        version = item.get("version", "")
        require(isinstance(version, str) and VERSION.fullmatch(version), f"{name}: invalid locked version")
        dependencies = item.get("dependencies", [])
        require(isinstance(dependencies, list) and len(dependencies) == len(EDGES[name])
                and set(dependencies) == EDGES[name], f"{name}: locked dependency edges require review")
        if name == "zharness":
            require(version == manifest["package"]["version"]
                    and "source" not in item and "checksum" not in item,
                    "root lock identity differs from the source manifest")
        elif name in GIT and mode == "development":
            require(isinstance(item.get("source"), str)
                    and re.fullmatch(re.escape("git+" + GIT[name]) + r"#[0-9a-f]{40}",
                                     item["source"]) is not None,
                    f"{name}: canonical Git URL and full commit SHA are required")
            require("checksum" not in item, f"{name}: Git packages cannot carry registry checksums")
        else:
            require(item.get("source") == REGISTRY and isinstance(item.get("checksum"), str)
                    and re.fullmatch(r"[0-9a-f]{64}", item.get("checksum", "")) is not None,
                    f"{name}: registry source and checksum are required")
    # Wasmi internal IR/executor symbols are generated together; mixing patch
    # versions has produced uncompilable release graphs despite semver resolution.
    require(len({packages[name]["version"] for name in
                 ("wasmi", "wasmi_core", "wasmi_ir", "wasmi_collections")}) == 1,
            "wasmi interpreter family must use one matching version")
    require(packages["zplugin"]["version"] == packages["zplugin-macros"]["version"],
            "plugin and macro versions must match")
    if mode == "development":
        require(packages["zplugin"]["source"] == packages["zplugin-macros"]["source"],
                "plugin and macro must use the same Git commit")
    else:
        for name in DIRECT:
            require(manifest["dependencies"][name]["version"] == "=" + packages[name]["version"],
                    f"{name}: exact registry pin differs from the lock")
    return packages


def runtime_names(metadata):
    """Follow normal dependencies, stopping at compiler-only proc-macro targets."""
    packages = {p["id"]: p for p in metadata["packages"]}
    nodes = {n["id"]: n for n in metadata["resolve"]["nodes"]}
    seen, pending = set(), [metadata["resolve"]["root"]]
    while pending:
        identifier = pending.pop()
        if identifier in seen:
            continue
        seen.add(identifier)
        for dependency in nodes[identifier]["deps"]:
            target = packages[dependency["pkg"]]
            if any("proc-macro" in target["kind"] for target in target["targets"]):
                continue
            if any(kind["kind"] is None for kind in dependency["dep_kinds"]):
                pending.append(dependency["pkg"])
    return {packages[identifier]["name"] for identifier in seen}


def validate_declarations(packages, locked, manifest, mode):
    # These are declarations, including optional Wasmi even in a core-only run.
    for name in NATIVE | {"zplugin-macros"}:
        dependencies = packages[name].get("dependencies", [])
        require(len(dependencies) == len(EDGES[name])
                and {d.get("name") for d in dependencies} == EDGES[name],
                f"{name}: declared dependency closure requires review")
        for dependency in dependencies:
            target = dependency["name"]
            features = (["macros"] if name == "zharness" and target == "zplugin" else
                        ["dylib"] if target == "zsys" else
                        ["stable", "validate", "portable-dispatch", "libm"] if target == "wasmi" else
                        ["full"] if target == "syn" else [])
            compiler_only = name == "zplugin-macros" or target == "zplugin-macros"
            require(dependency.get("kind") is None and dependency.get("target") is None
                    and dependency.get("rename") is None and not dependency.get("path")
                    and dependency.get("optional") is (target in ("wasmi", "zplugin-macros"))
                    and dependency.get("uses_default_features") is compiler_only
                    and dependency.get("features") == features,
                    f"{name} -> {target}: dependency kind or feature policy changed")
            if target in GIT:
                expected = (locked[target]["source"] if target == "zplugin-macros" else "git+" + GIT[target])
                if mode == "registry":
                    expected = REGISTRY
                require(dependency.get("source") == expected, f"{name} -> {target}: dependency source changed")
                requirement = ("*" if mode == "development" and target != "zplugin-macros"
                               else "=" + locked[target]["version"])
                require(dependency.get("req") == requirement, f"{name} -> {target}: dependency version selector changed")
            else:
                require(dependency.get("source") == REGISTRY, f"{name} -> {target}: compiler/engine source changed")
                if target == "wasmi":
                    require(dependency.get("req") == "=" + locked[target]["version"],
                            "Wasmi exact requirement differs from the lock")
    require(packages["zharness"].get("features") == manifest["features"],
            "resolved root feature declarations differ from the manifest")


def validate_metadata(metadata, manifest, lock, configuration, root=ROOT, mode="development"):
    require(configuration in CASES, "unknown feature configuration")
    locked = validate_lock(manifest, lock, mode)
    root_features = CASES[configuration][1]
    wasm = "wasm" in root_features
    expected_runtime = NATIVE | (WASM if wasm else set())
    expected = expected_runtime | MACROS
    entries = metadata.get("packages", [])
    require(len(entries) == len(expected) and {p.get("name") for p in entries} == expected,
            "resolved package set differs from the reviewed feature closure")
    packages = {p["name"]: p for p in entries}
    ids = {}
    for name, package in packages.items():
        require(package.get("version") == locked[name]["version"]
                and package.get("source") == locked[name].get("source"),
                f"{name}: resolved version/source differs from the committed lock")
        identifier = package.get("id")
        require(isinstance(identifier, str) and identifier not in ids, "duplicate or missing Cargo package ID")
        ids[identifier] = name
    root_id = packages["zharness"]["id"]
    require(metadata.get("resolve", {}).get("root") == root_id
            and metadata.get("workspace_members") == [root_id]
            and Path(metadata.get("workspace_root", "")).resolve() == Path(root).resolve()
            and Path(packages["zharness"].get("manifest_path", "")).resolve() == (Path(root) / "Cargo.toml").resolve(),
            "Cargo metadata is not rooted in this source checkout")
    validate_declarations(packages, locked, manifest, mode)
    nodes = metadata["resolve"].get("nodes", [])
    require(len(nodes) == len(expected) and {n.get("id") for n in nodes} == set(ids),
            "resolved nodes differ from the reviewed packages")
    for node in nodes:
        name = ids[node["id"]]
        edges = EDGES[name] & expected
        dependencies = node.get("deps", [])
        require(len(dependencies) == len(edges)
                and {ids.get(d.get("pkg")) for d in dependencies} == edges,
                f"{name}: resolved dependency edges require review")
        require(len(node.get("dependencies", [])) == len(edges)
                and {ids.get(d) for d in node.get("dependencies", [])} == edges,
                f"{name}: Cargo node dependency lists disagree")
        for dependency in dependencies:
            target = ids[dependency["pkg"]]
            require(dependency.get("name") == target.replace("-", "_")
                    and dependency.get("dep_kinds") == [{"kind": None, "target": None}],
                    f"{name} -> {target}: renamed, target-specific or build edge requires review")
        if name == "zharness":
            features = root_features
        elif name == "zplugin":
            features = {"macros"} | ({"alloc"} if root_features & {"std", "wasm"} else set())
            features |= root_features & {"std", "wasm"}
        else:
            features = FIXED_FEATURES[name]
        require(set(node.get("features", [])) == features,
                f"{name}: resolved features differ for {configuration}")
    require(runtime_names(metadata) == expected_runtime,
            "runtime closure changed or compiler-only macros escaped their boundary")
    return sorted(expected_runtime)


def committed_inputs(root, mode):
    """Bind audit inputs to Git blobs, preserving normal checkout EOL conversion."""
    blobs = {}
    for name in ("Cargo.toml", "Cargo.lock"):
        committed = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD:" + name])
        working = subprocess.check_output(
            ["git", "-C", str(root), "hash-object", "--path=" + name, str(Path(root) / name)])
        require(committed.strip() == working.strip(),
                f"{name} differs from HEAD; commit the reviewed dependency inputs before auditing")
        blobs[name] = committed.decode().strip()
    if mode == "registry":
        # Registry inputs must be a clean committed candidate with real Cargo
        # VCS metadata. The publisher separately verifies projection provenance
        # before invoking this audit inside its isolated registry checkout.
        status = subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"])
        require(not status.strip(), "registry audit requires a clean committed source candidate")
    return blobs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("development", "registry"), default="development")
    mode = parser.parse_args(argv).mode
    manifest = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((ROOT / "Cargo.lock").read_text(encoding="utf-8"))
    packages = validate_lock(manifest, lock, mode)
    blobs = committed_inputs(ROOT, mode)
    require(not (ROOT / "build.rs").exists(), "build.rs is forbidden")
    require(not (ROOT / "integration").exists(), "MCP integration belongs in its own repository")
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        content = workflow.read_text(encoding="utf-8")
        require("integration/mcp" not in content and "repository: LIghtJUNction/zmcp" not in content,
                "MCP integration workflows are forbidden")
    evidence = []
    for name, (features, root_features) in CASES.items():
        metadata = json.loads(subprocess.check_output(
            ["cargo", "metadata", "--locked", "--format-version", "1", *features],
            cwd=ROOT, text=True, encoding="utf-8"))
        closure = validate_metadata(metadata, manifest, lock, name, ROOT, mode)
        evidence.append({"configuration": name, "runtime_packages": closure,
                         "third_party_runtime_packages": len(WASM) if "wasm" in root_features else 0})
    print(json.dumps({"result": "pass", "mode": mode, "crate": "zharness",
                      "version": manifest["package"]["version"], "input_git_blobs": blobs,
                      "locked_packages": {name: {key: item[key] for key in ("version", "source", "checksum") if key in item}
                                          for name, item in packages.items()},
                      "compilation_only_packages": sorted(MACROS),
                      "configurations": evidence}, indent=2))


if __name__ == "__main__":
    main()
