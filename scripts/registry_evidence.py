#!/usr/bin/env python3
"""Validate a registry projection of an immutable Git candidate, without publishing."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tomllib
from types import ModuleType

import audit
import release

TOOLS_REV = "8df81739982dd60c760d0d47c4f7b02df0e1db74"


def registry_lock(source_lock, checksum_for):
    """Retain every locked package/version/edge; only project Git origins."""
    chunks = source_lock.decode().split("[[package]]")
    for i in range(1, len(chunks)):
        item = tomllib.loads("[[package]]" + chunks[i])["package"][0]
        source = item.get("source", "")
        if source.startswith("git+"):
            name = item["name"]
            audit.require(name in audit.GIT and source.startswith("git+" + audit.GIT[name] + "#"),
                          f"{name}: unreviewed Git dependency")
            digest = checksum_for(name, item["version"])
            audit.require(re.fullmatch(r"[0-9a-f]{64}", digest), f"{name}: invalid registry checksum")
            chunks[i], count = re.subn(r'(?m)^source = "[^"]+"$',
                                      f'source = "{audit.REGISTRY}"\nchecksum = "{digest}"', chunks[i])
            audit.require(count == 1, f"{name}: invalid source entry")
    return "[[package]]".join(chunks).encode()


def registry_checksum(name, version):
    data = release.api("crates/" + name)
    audit.require(data is not None, f"{name}: registry crate missing")
    repo = (data["crate"].get("repository") or "").rstrip("/").removesuffix(".git")
    audit.require(repo.lower() == audit.GIT[name].removesuffix(".git").lower(),
                  f"{name}: registry repository differs")
    owners = release.api(f"crates/{name}/owners")
    audit.require(owners and any(u.get("login", "").lower() == "lightjunction" for u in owners["users"]),
                  f"{name}: registry ownership not verified")
    published = release.api(f"crates/{name}/{version}")
    audit.require(published and not published["version"].get("yanked"),
                  f"{name} {version}: unavailable or yanked")
    return published["version"]["checksum"]


def git_bytes(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def run_candidate(tools, destination, commit):
    root = audit.ROOT
    audit.require(git_bytes(root, "rev-parse", "HEAD").decode().strip() == commit,
                  "candidate must be HEAD")
    audit.require(not git_bytes(root, "status", "--porcelain").strip(), "candidate must be clean")
    audit.require(git_bytes(tools, "rev-parse", "HEAD").decode().strip() == TOOLS_REV,
                  "projection tools must match pinned revision")
    path = "scripts/release_projection_receipts.py"
    gate = ModuleType("release_projection_receipts")
    gate.__file__ = str(tools / path)
    source = git_bytes(tools, "show", f"{TOOLS_REV}:{path}")
    exec(compile(source, gate.__file__, "exec"), gate.__dict__)
    projection = gate.load_projection(tools, TOOLS_REV)
    allowlist = projection.internal_repositories()
    report = projection.stage(root, commit, "Cargo.toml", destination, allowlist)
    audit.require(not report["remaining_git_dependencies"], "unprojected Git dependency")
    staged = destination / "source"
    original_lock = git_bytes(root, "show", f"{commit}:Cargo.lock")
    manifest = tomllib.loads((staged / "Cargo.toml").read_text())
    lock_bytes = registry_lock(original_lock, registry_checksum)
    identity = gate.package_identity(root, commit, "Cargo.toml", "Cargo.toml", projection)
    lock = gate.validate_registry_lock(lock_bytes, original_lock, identity, projection, allowlist)
    audit.validate_lock(manifest, lock, "registry")
    (staged / "Cargo.lock").write_bytes(lock_bytes)
    # The Git-only release preflight consumes the committed source lock, not
    # the projected registry checkout produced by the external tool.
    release.registry_preflight(identity["version"], commit=commit)
    os.chdir(staged)
    for name, (flags, _) in audit.CASES.items():
        metadata = json.loads(subprocess.check_output(["cargo", "metadata", "--locked", "--format-version", "1", *flags], cwd=staged))
        print(name, audit.validate_metadata(metadata, manifest, lock, name, staged, "registry"), flush=True)
    target = destination / "target"
    subprocess.run(["cargo", "test", "--locked", "--release", "--all-targets", "--all-features", "--target-dir", str(target)], check=True)
    subprocess.run(["cargo", "package", "--locked", "--all-features", "--registry", "crates-io", "--target-dir", str(target)], check=True)
    archive = target / "package" / f'zharness-{identity["version"]}.crate'
    gate.archive_identity(archive, "zharness", identity["version"])
    with tarfile.open(archive, "r:gz") as bundle:
        prefix = f'zharness-{identity["version"]}/'
        packed = tomllib.loads(bundle.extractfile(prefix + "Cargo.lock").read().decode())
        audit.require(packed == lock, "packaged lock differs from reviewed registry lock")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    subprocess.run(["cargo", "publish", "--dry-run", "--locked", "--all-features", "--registry", "crates-io", "--target-dir", str(target)], check=True)
    audit.require(hashlib.sha256(archive.read_bytes()).hexdigest() == digest, "dry-run rebuilt different bytes")
    print(json.dumps({"source_commit": commit, "registry_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
                      "package_sha256": digest, "version": identity["version"],
                      "result": "verified-dry-run-no-publish"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    run_candidate(args.tools.resolve(), args.output.resolve(), args.commit)
