"""Synthetic policy fixtures; these identities are never publication receipts."""

import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import audit


def snapshot(mode="development", configuration="all"):
    versions = {
        "zharness": "0.6.0", "zcall": "0.4.3", "zconv": "0.5.0", "zguard": "0.1.0",
        "zplugin": "0.3.1", "zplugin-macros": "0.3.1", "zsys": "0.1.2",
        "proc-macro2": "1.0.107", "quote": "1.0.47", "syn": "2.0.119", "unicode-ident": "1.0.27",
        "wasmi": "2.0.2", "wasmi_core": "2.0.2", "wasmi_ir": "2.0.2", "wasmi_collections": "2.0.2",
        "wasmparser": "0.228.0", "spin": "0.9.9", "libm": "0.2.16", "bitflags": "2.13.2",
    }
    edges = {
        "zharness": ["zcall", "zguard", "zplugin"], "zcall": ["zconv"],
        "zconv": [], "zguard": [], "zsys": [],
        "zplugin": ["wasmi", "zplugin-macros", "zsys"],
        "zplugin-macros": ["proc-macro2", "quote", "syn"],
        "proc-macro2": ["unicode-ident"], "quote": ["proc-macro2"],
        "syn": ["proc-macro2", "quote", "unicode-ident"], "unicode-ident": [],
        "wasmi": ["spin", "wasmi_collections", "wasmi_core", "wasmi_ir", "wasmparser"],
        "wasmi_core": ["libm"], "wasmi_ir": ["wasmi_core"], "wasmparser": ["bitflags"],
        "wasmi_collections": [], "spin": [], "libm": [], "bitflags": [],
    }
    features = {"default": ["std"], "std": ["zplugin/std"], "wasm": ["zplugin/wasm"]}
    manifest = {"package": {"name": "zharness", "version": "0.6.0"},
                "dependencies": {}, "features": features}
    for name in ("zcall", "zguard", "zplugin"):
        dependency = {"default-features": False}
        dependency.update({"git": audit.GIT[name]} if mode == "development"
                          else {"version": "=" + versions[name]})
        if name == "zplugin":
            dependency["features"] = ["macros"]
        manifest["dependencies"][name] = dependency
    lock = {"version": 4, "package": []}
    for name, version in versions.items():
        item = {"name": name, "version": version}
        if edges[name]:
            item["dependencies"] = edges[name].copy()
        if name in audit.GIT and mode == "development":
            url = audit.GIT[name]
            item["source"] = "git+" + url + "#" + hashlib.sha1(url.encode()).hexdigest()
        elif name != "zharness":
            item.update(source=audit.REGISTRY, checksum="1" * 64)
        lock["package"].append(item)
    return manifest, lock, metadata_for(manifest, lock, edges, mode, configuration)


def metadata_for(manifest, lock, edges, mode, configuration):
    root_features = {"core": [], "default": ["default", "std"],
                     "wasm-no-std": ["wasm"], "all": ["default", "std", "wasm"]}[configuration]
    wasm_names = {"wasmi", "wasmi_core", "wasmi_ir", "wasmi_collections",
                  "wasmparser", "spin", "libm", "bitflags"}
    locked = {p["name"]: p for p in lock["package"]}
    names = set(locked) - (set() if "wasm" in root_features else wasm_names)
    features = {
        "zharness": root_features,
        "zplugin": ["macros"] + (["alloc"] if {"std", "wasm"} & set(root_features) else [])
                   + [f for f in ("std", "wasm") if f in root_features],
        "zcall": [], "zconv": [], "zguard": [], "zsys": ["dylib"], "zplugin-macros": [],
        "proc-macro2": ["default", "proc-macro"], "quote": ["default", "proc-macro"],
        "syn": ["clone-impls", "default", "derive", "full", "parsing", "printing", "proc-macro"],
        "unicode-ident": [], "bitflags": [], "libm": [],
        "spin": ["mutex", "rwlock", "spin_mutex"],
        "wasmi": ["libm", "portable-dispatch", "stable", "validate"],
        "wasmi_core": ["libm"], "wasmi_ir": [], "wasmi_collections": [],
        "wasmparser": ["features", "validate"],
    }
    packages, nodes = [], []
    for name in sorted(names):
        item = locked[name]
        package = {"id": name, "name": name, "version": item["version"],
                   "source": item.get("source"),
                   "targets": [{"kind": ["proc-macro" if name == "zplugin-macros" else "lib"]}],
                   "dependencies": []}
        if name == "zharness":
            package.update(manifest_path=str(audit.ROOT / "Cargo.toml"),
                           features=copy.deepcopy(manifest["features"]))
        if name in {"zharness", "zcall", "zconv", "zguard", "zplugin", "zplugin-macros", "zsys"}:
            for target in edges[name]:
                source = audit.REGISTRY
                requirement = "^2" if target == "syn" else "^1"
                if target in audit.GIT:
                    source = (locked[target]["source"] if target == "zplugin-macros"
                              else "git+" + audit.GIT[target]) if mode == "development" else audit.REGISTRY
                    requirement = "*" if mode == "development" and target != "zplugin-macros" else "=" + locked[target]["version"]
                elif target == "wasmi":
                    requirement = "=" + locked[target]["version"]
                dependency_features = (["macros"] if name == "zharness" and target == "zplugin"
                                       else ["dylib"] if target == "zsys"
                                       else ["stable", "validate", "portable-dispatch", "libm"] if target == "wasmi"
                                       else ["full"] if target == "syn" else [])
                package["dependencies"].append({
                    "name": target, "source": source, "req": requirement,
                    "kind": None, "target": None, "rename": None,
                    "optional": target in ("wasmi", "zplugin-macros"),
                    "uses_default_features": name == "zplugin-macros" or target == "zplugin-macros",
                    "features": dependency_features,
                })
        packages.append(package)
        resolved = [target for target in edges[name] if target in names]
        nodes.append({"id": name, "features": features[name], "dependencies": resolved,
                      "deps": [{"name": target.replace("-", "_"), "pkg": target,
                                "dep_kinds": [{"kind": None, "target": None}]} for target in resolved]})
    return {"packages": packages, "resolve": {"root": "zharness", "nodes": nodes},
            "workspace_members": ["zharness"], "workspace_root": str(audit.ROOT)}


def package(data, name):
    return next(p for p in data["packages"] if p["name"] == name)


def node(data, name):
    return next(p for p in data["resolve"]["nodes"] if p["id"] == name)


def locked(lock, name):
    return next(p for p in lock["package"] if p["name"] == name)


class ManifestTests(unittest.TestCase):
    def test_rejects_incompatible_wasmi_family_patch_versions(self):
        for mode in ("development", "registry"):
            manifest, lock, _ = snapshot(mode)
            locked(lock, "wasmi_ir")["version"] = "2.0.6"
            with self.assertRaisesRegex(ValueError, "wasmi interpreter family"):
                audit.validate_lock(manifest, lock, mode)

    def test_modes_are_explicit_and_all_feature_graphs_pass(self):
        for mode in ("development", "registry"):
            for configuration in ("core", "default", "wasm-no-std", "all"):
                with self.subTest(mode=mode, configuration=configuration):
                    manifest, lock, data = snapshot(mode, configuration)
                    closure = audit.validate_metadata(data, manifest, lock, configuration, mode=mode)
                    self.assertEqual("wasmi" in closure, configuration in ("wasm-no-std", "all"))
                    self.assertNotIn("zplugin-macros", closure)
        manifest, _, _ = snapshot("registry")
        with self.assertRaises(ValueError):
            audit.validate_manifest(manifest)
        with self.assertRaisesRegex(ValueError, "unknown"):
            audit.validate_manifest(manifest, "auto")

    def test_mixed_sources_selectors_or_features_are_rejected(self):
        changes = ({"version": "=0.3.1"}, {"path": "../zplugin"}, {"branch": "main"},
                   {"tag": "v0.3.1"}, {"rev": "a" * 40}, {"package": "other"},
                   {"registry": "other"}, {"optional": True}, {"default-features": True},
                   {"features": ["macros", "std"]}, {"git": audit.GIT["zplugin"][:-4]})
        for change in changes:
            manifest, _, _ = snapshot()
            manifest["dependencies"]["zplugin"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit.validate_manifest(manifest)

    def test_unreviewed_dependency_tables_are_rejected(self):
        for section in ("dependencies", "dev-dependencies", "build-dependencies", "target", "patch", "replace"):
            manifest, _, _ = snapshot()
            manifest.setdefault(section, {})["surprise"] = "1"
            with self.subTest(section=section), self.assertRaises(ValueError):
                audit.validate_manifest(manifest)
        manifest, _, _ = snapshot()
        manifest["workspace"] = {"dependencies": {"zplugin": "1"}}
        with self.assertRaises(ValueError):
            audit.validate_manifest(manifest)

    def test_wasm_and_std_rules_are_not_interchangeable(self):
        for features in (["zplugin/wasm", "std"], ["zplugin/wasm", "zplugin/std"]):
            manifest, _, _ = snapshot()
            manifest["features"]["wasm"] = features
            with self.assertRaises(ValueError):
                audit.validate_manifest(manifest)
        manifest, _, _ = snapshot()
        manifest["features"]["default"].append("wasm")
        with self.assertRaises(ValueError):
            audit.validate_manifest(manifest)


class LockTests(unittest.TestCase):
    def test_full_sha_canonical_source_and_no_registry_disguise(self):
        for source in ("git+" + audit.GIT["zsys"] + "#abcdef0",
                       "git+" + audit.GIT["zsys"] + "?branch=main#" + "a" * 40,
                       "git+https://example.invalid/zsys.git#" + "a" * 40,
                       audit.REGISTRY, None):
            manifest, lock, _ = snapshot()
            locked(lock, "zsys")["source"] = source
            with self.subTest(source=source), self.assertRaises(ValueError):
                audit.validate_lock(manifest, lock)
        manifest, lock, _ = snapshot()
        locked(lock, "zsys")["checksum"] = "1" * 64
        with self.assertRaises(ValueError):
            audit.validate_lock(manifest, lock)

    def test_missing_extra_duplicate_or_changed_edges_are_rejected(self):
        mutations = (
            lambda lock: lock["package"].pop(),
            lambda lock: lock["package"].append(copy.deepcopy(locked(lock, "zplugin"))),
            lambda lock: lock["package"].append({"name": "surprise", "version": "1.0.0"}),
            lambda lock: locked(lock, "zplugin")["dependencies"].append("syn"),
            lambda lock: locked(lock, "zcall")["dependencies"].clear(),
        )
        for mutation in mutations:
            manifest, lock, _ = snapshot()
            mutation(lock)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                audit.validate_lock(manifest, lock)

    def test_root_and_plugin_macro_identities_are_bound(self):
        for name, field, value in (("zharness", "source", audit.REGISTRY),
                                  ("zharness", "version", "9.0.0"),
                                  ("zplugin-macros", "version", "0.3.0"),
                                  ("zplugin-macros", "source", "git+" + audit.GIT["zplugin"] + "#" + "a" * 40)):
            manifest, lock, _ = snapshot()
            locked(lock, name)[field] = value
            with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                audit.validate_lock(manifest, lock)

    def test_registry_pins_sources_and_checksums_are_mandatory(self):
        for change in ({"checksum": "bad"}, {"source": "git+" + audit.GIT["zsys"] + "#" + "a" * 40}):
            manifest, lock, _ = snapshot("registry")
            locked(lock, "zsys").update(change)
            with self.assertRaises(ValueError):
                audit.validate_lock(manifest, lock, "registry")
        manifest, lock, _ = snapshot("registry")
        manifest["dependencies"]["zcall"]["version"] = "=0.4.0"
        with self.assertRaises(ValueError):
            audit.validate_lock(manifest, lock, "registry")

    def test_versions_follow_the_reviewed_lock_instead_of_old_constants(self):
        manifest, lock, data = snapshot()
        for name, version in (("zcall", "0.4.4"), ("zconv", "0.5.1"), ("zsys", "0.1.3")):
            locked(lock, name)["version"] = version
            package(data, name)["version"] = version
        audit.validate_metadata(data, manifest, lock, "all")


class ClosureTests(unittest.TestCase):
    def test_proc_macros_and_build_dependencies_are_not_runtime(self):
        def package(name, kind="lib"):
            return {"id": name, "name": name, "targets": [{"kind": [kind]}]}

        def dependency(name, kind=None):
            return {"pkg": name, "dep_kinds": [{"kind": kind}]}

        metadata = {"packages": [package("root"), package("normal"),
                                 package("macro", "proc-macro"), package("parser"), package("build")],
                    "resolve": {"root": "root", "nodes": [
                        {"id": "root", "deps": [dependency("normal"), dependency("macro"),
                                                   dependency("build", "build")]},
                        {"id": "normal", "deps": []},
                        {"id": "macro", "deps": [dependency("parser")]},
                        {"id": "parser", "deps": []}, {"id": "build", "deps": []}]}}
        self.assertEqual(audit.runtime_names(metadata), {"root", "normal"})
        changed = copy.deepcopy(metadata)
        changed["resolve"]["nodes"][0]["deps"].append(dependency("parser"))
        self.assertEqual(audit.runtime_names(changed), {"root", "normal", "parser"})


class MetadataTests(unittest.TestCase):
    def test_resolved_version_and_source_must_match_lock(self):
        for name in ("zcall", "zconv", "zsys", "zplugin-macros", "wasmi"):
            for key, value in (("version", "99.0.0"), ("source", None)):
                manifest, lock, data = snapshot()
                package(data, name)[key] = value
                with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                    audit.validate_metadata(data, manifest, lock, "all")

    def test_metadata_must_describe_this_root_and_unique_packages(self):
        mutations = (
            lambda d: d.update(workspace_root=str(audit.ROOT / "elsewhere")),
            lambda d: package(d, "zharness").update(manifest_path=str(audit.ROOT / "elsewhere/Cargo.toml")),
            lambda d: d["resolve"].update(root="zcall"),
            lambda d: d["packages"].append(copy.deepcopy(package(d, "zplugin"))),
            lambda d: d["resolve"]["nodes"].append(copy.deepcopy(node(d, "zcall"))),
        )
        for mutation in mutations:
            manifest, lock, data = snapshot()
            mutation(data)
            with self.assertRaises(ValueError):
                audit.validate_metadata(data, manifest, lock, "all")

    def test_proc_macro_boundary_cannot_become_runtime(self):
        manifest, lock, data = snapshot()
        self.assertNotIn("syn", audit.runtime_names(data))
        package(data, "zplugin-macros")["targets"] = [{"kind": ["lib"]}]
        self.assertIn("syn", audit.runtime_names(data))
        with self.assertRaisesRegex(ValueError, "runtime closure"):
            audit.validate_metadata(data, manifest, lock, "all")
        manifest, lock, data = snapshot()
        node(data, "zharness")["deps"].append(
            {"name": "syn", "pkg": "syn", "dep_kinds": [{"kind": None, "target": None}]})
        node(data, "zharness")["dependencies"].append("syn")
        with self.assertRaises(ValueError):
            audit.validate_metadata(data, manifest, lock, "all")

    def test_unreviewed_declaration_kinds_defaults_and_sources_are_rejected(self):
        changes = ({"kind": "build"}, {"target": "cfg(unix)"}, {"rename": "alias"},
                   {"optional": True}, {"uses_default_features": True}, {"features": ["std"]},
                   {"source": "git+" + audit.GIT["zcall"] + "?branch=main"}, {"req": "=0.4.3"})
        for change in changes:
            manifest, lock, data = snapshot()
            dep = next(d for d in package(data, "zharness")["dependencies"] if d["name"] == "zcall")
            dep.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit.validate_metadata(data, manifest, lock, "all")

    def test_resolved_features_edges_and_compiler_kinds_remain_explicit(self):
        for target, feature in (("zcall", "server"), ("zplugin", "std"),
                                ("zsys", "std"), ("wasmi", "std")):
            manifest, lock, data = snapshot(configuration="wasm-no-std")
            node(data, target)["features"].append(feature)
            with self.subTest(target=target), self.assertRaises(ValueError):
                audit.validate_metadata(data, manifest, lock, "wasm-no-std")
        manifest, lock, data = snapshot()
        node(data, "zplugin")["deps"][0]["dep_kinds"] = [{"kind": "build", "target": None}]
        with self.assertRaises(ValueError):
            audit.validate_metadata(data, manifest, lock, "all")


class CommittedInputTests(unittest.TestCase):
    def test_checkout_eol_conversion_uses_git_blob_identity(self):
        with patch.object(audit.subprocess, "check_output", return_value=b"a" * 40 + b"\n") as command:
            blobs = audit.committed_inputs(audit.ROOT, "development")
        self.assertEqual(set(blobs), {"Cargo.toml", "Cargo.lock"})
        calls = [call.args[0] for call in command.call_args_list]
        self.assertIn(["git", "-C", str(audit.ROOT), "hash-object",
                       "--path=Cargo.lock", str(audit.ROOT / "Cargo.lock")], calls)

    def test_uncommitted_lock_and_missing_git_are_rejected(self):
        with patch.object(audit.subprocess, "check_output",
                          side_effect=[b"a\n", b"a\n", b"old\n", b"new\n"]):
            with self.assertRaisesRegex(ValueError, "Cargo.lock differs from HEAD"):
                audit.committed_inputs(audit.ROOT, "development")
        with patch.object(audit.subprocess, "check_output",
                          side_effect=subprocess.CalledProcessError(128, ["git"])):
            with self.assertRaises(subprocess.CalledProcessError):
                audit.committed_inputs(audit.ROOT, "development")

    def test_registry_candidate_must_be_clean_not_an_unproven_stage(self):
        with patch.object(audit.subprocess, "check_output",
                          side_effect=[b"a\n"] * 4 + [b" M src/lib.rs\n"]):
            with self.assertRaisesRegex(ValueError, "clean committed"):
                audit.committed_inputs(audit.ROOT, "registry")

    def test_cli_keeps_locked_metadata_and_reports_its_mode(self):
        for mode in ("development", "registry"):
            manifest, lock, _ = snapshot(mode)
            responses = [json.dumps(snapshot(mode, name)[2]) for name in
                         ("core", "default", "wasm-no-std", "all")]
            with patch.object(audit.tomllib, "loads", side_effect=[manifest, lock]), \
                    patch.object(Path, "read_text", return_value="fixture"), \
                    patch.object(Path, "exists", return_value=False), \
                    patch.object(Path, "glob", return_value=[]), \
                    patch.object(audit, "committed_inputs", return_value={"Cargo.toml": "manifest", "Cargo.lock": "lock"}) as committed, \
                    patch.object(audit.subprocess, "check_output", side_effect=responses) as cargo, \
                    patch("sys.stdout", new_callable=io.StringIO) as output:
                audit.main(["--mode", mode])
            committed.assert_called_once_with(audit.ROOT, mode)
            self.assertEqual(json.loads(output.getvalue())["mode"], mode)
            self.assertEqual(cargo.call_count, 4)
            for call in cargo.call_args_list:
                self.assertEqual(call.args[0][:5], ["cargo", "metadata", "--locked", "--format-version", "1"])


if __name__ == "__main__":
    unittest.main()
