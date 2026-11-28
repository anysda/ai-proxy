#!/usr/bin/env python3
"""Anonymous, digest-verified OCI panel downloads using only the stdlib."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEFAULT_REGISTRY = "https://ghcr.io"
REPOSITORY = "anysda/ai-proxy/panel"
IMAGE_REPOSITORY = f"ghcr.io/{REPOSITORY}"
MANIFEST_ACCEPT = (
    "application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json, "
    "application/vnd.oci.image.index.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json"
)
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_LAYER_BYTES = 256 * 1024 * 1024
MAX_EXTRACTED_BYTES = 512 * 1024 * 1024


class PanelError(RuntimeError):
    """The OCI artifact or extracted panel failed verification."""


@dataclass(frozen=True)
class Manifest:
    document: dict[str, Any]
    digest: str


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def require_digest(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise PanelError("an OCI descriptor has an invalid SHA-256 digest")
    return value


def parse_json(content: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except ValueError as exc:
        raise PanelError(f"{label} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise PanelError(f"{label} is not a JSON object")
    return value


def validate_file_map(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not value:
        raise PanelError("the panel manifest has no files map")
    result: dict[str, str] = {}
    for name, digest in value.items():
        if not isinstance(name, str):
            raise PanelError("the panel manifest contains a non-string path")
        if not name or name.startswith("/") or "\\" in name or any(part in ("", ".", "..") for part in name.split("/")):
            raise PanelError(f"the panel manifest contains an unsafe path: {name}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise PanelError(f"the panel manifest contains an invalid hash for {name}")
        result[name] = digest
    for required in ("index.html", "200.html"):
        if required not in result:
            raise PanelError(f"the panel manifest does not contain {required}")
    return result


def read_embedded_manifest(directory: Path) -> dict[str, Any]:
    path = directory / "manifest.json"
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise PanelError("the extracted panel has no readable manifest.json") from exc
    manifest = parse_json(content, "manifest.json")
    commit = manifest.get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise PanelError("the embedded panel manifest has no valid commit")
    if not isinstance(manifest.get("built_at"), str) or not manifest["built_at"]:
        raise PanelError("the embedded panel manifest has no build timestamp")
    manifest["files"] = validate_file_map(manifest.get("files"))
    return manifest


def actual_file_set(directory: Path) -> set[str]:
    result: set[str] = set()
    for root, directories, files in os.walk(directory, followlinks=False):
        root_path = Path(root)
        for name in directories + files:
            path = root_path / name
            if path.is_symlink():
                raise PanelError(f"the panel bundle contains a symbolic link: {path}")
        for name in files:
            path = root_path / name
            if not path.is_file():
                raise PanelError(f"the panel bundle contains a non-regular file: {path}")
            relative = path.relative_to(directory).as_posix()
            if relative != "manifest.json":
                result.add(relative)
    return result


def verify_directory(directory: Path, expected_commit: str = "", release: dict[str, Any] | None = None) -> int:
    embedded = read_embedded_manifest(directory)
    if expected_commit and embedded["commit"] != expected_commit:
        raise PanelError("the embedded panel commit differs from the checked-out commit")
    if release is not None:
        for key in ("commit", "built_at", "files"):
            if embedded[key] != release.get(key):
                raise PanelError(f"the embedded and release manifests differ in {key}")
    expected_files: dict[str, str] = embedded["files"]
    actual_files = actual_file_set(directory)
    if actual_files != set(expected_files):
        missing = sorted(set(expected_files) - actual_files)
        extra = sorted(actual_files - set(expected_files))
        raise PanelError(f"the panel file set differs from the manifest (missing={missing}, extra={extra})")
    for name, expected_digest in expected_files.items():
        path = directory / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected_digest:
            raise PanelError(f"SHA-256 mismatch for panel file {name}")
    return len(expected_files)


class RegistryClient:
    def __init__(self, registry: str, token_url: str = "") -> None:
        self.registry = registry.rstrip("/")
        self.token = self._anonymous_token(token_url) if token_url else ""

    @staticmethod
    def _anonymous_token(url: str) -> str:
        try:
            with urlopen(Request(url), timeout=30) as response:
                content = response.read(MAX_MANIFEST_BYTES + 1)
        except (OSError, HTTPError, URLError) as exc:
            raise PanelError("could not obtain an anonymous GHCR pull token") from exc
        if len(content) > MAX_MANIFEST_BYTES:
            raise PanelError("the registry token response is too large")
        document = parse_json(content, "the registry token response")
        token = document.get("token") or document.get("access_token")
        if not isinstance(token, str) or not token:
            raise PanelError("the registry did not return an anonymous pull token")
        return token

    def _download(self, path: str, accept: str, limit: int, expected_digest: str = "") -> tuple[bytes, Any]:
        headers = {"Accept": accept, "User-Agent": "ai-proxy-installer/1.0"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(f"{self.registry}{path}", headers=headers)
        try:
            with urlopen(request, timeout=120) as response:
                content = response.read(limit + 1)
                response_headers = response.headers
        except HTTPError as exc:
            raise PanelError(f"registry request failed with HTTP {exc.code}: {path}") from exc
        except (OSError, URLError) as exc:
            raise PanelError(f"registry request failed: {path}") from exc
        if len(content) > limit:
            raise PanelError(f"registry object exceeds the size limit: {path}")
        if expected_digest:
            require_digest(expected_digest)
            actual = f"sha256:{sha256_bytes(content)}"
            if actual != expected_digest:
                raise PanelError(f"registry object digest mismatch: {expected_digest}")
        return content, response_headers

    def manifest(self, reference: str) -> Manifest:
        expected = reference if reference.startswith("sha256:") else ""
        content, headers = self._download(
            f"/v2/{REPOSITORY}/manifests/{reference}",
            MANIFEST_ACCEPT,
            MAX_MANIFEST_BYTES,
            expected,
        )
        actual_digest = f"sha256:{sha256_bytes(content)}"
        declared_digest = headers.get("Docker-Content-Digest", "")
        if declared_digest and declared_digest != actual_digest:
            raise PanelError("the registry manifest digest header does not match its content")
        return Manifest(parse_json(content, f"manifest {reference}"), actual_digest)

    def blob(self, descriptor: Any) -> bytes:
        if not isinstance(descriptor, dict):
            raise PanelError("an OCI blob descriptor is not an object")
        digest = require_digest(descriptor.get("digest"))
        size = descriptor.get("size")
        if not isinstance(size, int) or size < 0 or size > MAX_LAYER_BYTES:
            raise PanelError("an OCI blob has an invalid or excessive size")
        media_type = descriptor.get("mediaType", "application/octet-stream")
        content, _ = self._download(f"/v2/{REPOSITORY}/blobs/{digest}", str(media_type), MAX_LAYER_BYTES, digest)
        if len(content) != size:
            raise PanelError(f"registry blob size differs from its descriptor: {digest}")
        return content

    def image(self, commit: str) -> tuple[Manifest, str]:
        top = self.manifest(commit)
        top_digest = top.digest
        media_type = top.document.get("mediaType", "")
        if media_type not in INDEX_TYPES and "manifests" not in top.document:
            return top, top_digest
        manifests = top.document.get("manifests")
        if not isinstance(manifests, list):
            raise PanelError("the OCI index has no manifests list")
        selected: list[dict[str, Any]] = []
        for descriptor in manifests:
            if not isinstance(descriptor, dict):
                continue
            platform = descriptor.get("platform")
            if isinstance(platform, dict) and platform.get("os") == "linux" and platform.get("architecture") == "amd64":
                selected.append(descriptor)
        if len(selected) != 1:
            raise PanelError("the OCI index must contain exactly one linux/amd64 image")
        child = self.manifest(require_digest(selected[0].get("digest")))
        if "manifests" in child.document:
            raise PanelError("nested OCI indexes are not supported")
        return child, top_digest

    def release_manifest(self, commit: str) -> dict[str, Any]:
        manifest = self.manifest(f"release-{commit}")
        layers = manifest.document.get("layers")
        if not isinstance(layers, list):
            raise PanelError("the OCI release artifact has no layers")
        candidates = []
        for descriptor in layers:
            if not isinstance(descriptor, dict):
                continue
            annotations = descriptor.get("annotations")
            title = annotations.get("org.opencontainers.image.title") if isinstance(annotations, dict) else None
            if title == "release-manifest.json" or descriptor.get("mediaType") == "application/json":
                candidates.append(descriptor)
        if len(candidates) != 1:
            raise PanelError("the OCI release artifact must contain exactly one release-manifest.json")
        return parse_json(self.blob(candidates[0]), "release-manifest.json")


def verify_release(release: dict[str, Any], commit: str, image_digest: str) -> None:
    if release.get("commit") != commit:
        raise PanelError("the release manifest commit differs from the checked-out commit")
    expected_image = f"{IMAGE_REPOSITORY}@{image_digest}"
    if release.get("image") != expected_image:
        raise PanelError("the release manifest image does not match the commit tag digest")
    version = release.get("version")
    if not isinstance(version, str) or not re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?",
        version,
    ):
        raise PanelError("the release manifest has no valid semantic version")
    release["files"] = validate_file_map(release.get("files"))
    if not isinstance(release.get("built_at"), str) or not release["built_at"]:
        raise PanelError("the release manifest has no build timestamp")


def verify_revision_label(client: RegistryClient, image: Manifest, commit: str) -> None:
    descriptor = image.document.get("config")
    if not isinstance(descriptor, dict):
        raise PanelError("the panel image has no config descriptor")
    config = parse_json(client.blob(descriptor), "the panel image config")
    runtime = config.get("config")
    labels = runtime.get("Labels") if isinstance(runtime, dict) else None
    if isinstance(labels, dict):
        revision = labels.get("org.opencontainers.image.revision")
        if revision is not None and revision != commit:
            raise PanelError("the OCI revision label differs from the checked-out commit")


def safe_member_name(member: tarfile.TarInfo) -> str:
    name = member.name
    if name.startswith("/") or "\\" in name:
        raise PanelError(f"unsafe path in panel layer: {name}")
    while name.startswith("./"):
        name = name[2:]
    if not name or name == ".":
        return ""
    path = PurePosixPath(name)
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise PanelError(f"unsafe path in panel layer: {name}")
    if path.name.startswith(".wh."):
        raise PanelError("OCI whiteouts are not accepted in the static panel image")
    return path.as_posix()


def extract_layer(content: bytes, destination: Path) -> None:
    extracted = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(content), mode="r:*") as archive:
            for member in archive:
                name = safe_member_name(member)
                if not name:
                    continue
                target = destination / name
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile() or member.size < 0 or extracted + member.size > MAX_EXTRACTED_BYTES:
                    raise PanelError(f"unsupported or excessive panel layer entry: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise PanelError(f"cannot read panel layer entry: {name}")
                with source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                extracted += member.size
    except tarfile.TarError as exc:
        raise PanelError("a panel image layer is not a readable tar archive") from exc


def fetch_panel(commit: str, destination: Path, registry: str, token_url: str) -> tuple[str, int]:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise PanelError("the checked-out commit is not a lowercase 40-character SHA")
    if destination.exists() and any(destination.iterdir()):
        raise PanelError("the panel staging directory is not empty")
    destination.mkdir(parents=True, exist_ok=True)
    client = RegistryClient(registry, token_url)
    image, image_digest = client.image(commit)
    release = client.release_manifest(commit)
    verify_release(release, commit, image_digest)
    verify_revision_label(client, image, commit)
    layers = image.document.get("layers")
    if not isinstance(layers, list) or not layers:
        raise PanelError("the panel image has no filesystem layers")
    for descriptor in layers:
        extract_layer(client.blob(descriptor), destination)
    count = verify_directory(destination, commit, release)
    return image_digest, count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=DEFAULT_REGISTRY)
    parser.add_argument("--token-url", default="")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch")
    fetch.add_argument("commit")
    fetch.add_argument("directory", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("directory", type=Path)
    arguments = parser.parse_args()
    try:
        if arguments.command == "verify":
            print(verify_directory(arguments.directory))
            return 0
        token_url = arguments.token_url
        if not token_url and arguments.registry == DEFAULT_REGISTRY:
            query = urlencode({"scope": f"repository:{REPOSITORY}:pull", "service": "ghcr.io"})
            token_url = f"{DEFAULT_REGISTRY}/token?{query}"
        digest, count = fetch_panel(arguments.commit, arguments.directory, arguments.registry, token_url)
        print(f"{digest} {count}")
        return 0
    except (PanelError, OSError, tarfile.TarError) as exc:
        print(f"panel OCI: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
