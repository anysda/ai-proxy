#!/usr/bin/env python3
"""Local authenticated OCI registry fixture used by test_panel_oci.sh."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPOSITORY = "anysda/ai-proxy/panel"
GOOD_COMMIT = "0123456789abcdef0123456789abcdef01234567"
BAD_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"


def digest(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


def json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


def descriptor(content: bytes, media_type: str, annotations: dict[str, str] | None = None) -> dict[str, object]:
    result: dict[str, object] = {
        "mediaType": media_type,
        "digest": digest(content),
        "size": len(content),
    }
    if annotations:
        result["annotations"] = annotations
    return result


def panel_layer(manifest: dict[str, object], files: dict[str, bytes]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as archive:
        for name, content in {**files, "manifest.json": json_bytes(manifest)}.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(content))
    return raw.getvalue()


def main() -> None:
    port_file = Path(sys.argv[1])
    files = {
        "index.html": b"<html>oci panel</html>\n",
        "200.html": b"<html>fallback</html>\n",
        "_nuxt/app.js": b"console.log('oci');\n",
    }
    built_at = "2026-01-01T00:00:00.000Z"
    file_hashes = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
    embedded = {"commit": GOOD_COMMIT, "built_at": built_at, "files": file_hashes}
    layer = panel_layer(embedded, files)
    config = json_bytes({"config": {"Labels": {"org.opencontainers.image.revision": GOOD_COMMIT}}})
    image = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": descriptor(config, "application/vnd.oci.image.config.v1+json"),
        "layers": [descriptor(layer, "application/vnd.oci.image.layer.v1.tar+gzip")],
    }
    image_raw = json_bytes(image)
    index = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {
                **descriptor(image_raw, "application/vnd.oci.image.manifest.v1+json"),
                "platform": {"os": "linux", "architecture": "amd64"},
            }
        ],
    }
    index_raw = json_bytes(index)
    image_digest = digest(index_raw)

    manifests: dict[str, tuple[bytes, str]] = {
        GOOD_COMMIT: (index_raw, index["mediaType"]),
        digest(image_raw): (image_raw, image["mediaType"]),
    }
    blobs: dict[str, tuple[bytes, str]] = {
        digest(layer): (layer, "application/vnd.oci.image.layer.v1.tar+gzip"),
        digest(config): (config, "application/vnd.oci.image.config.v1+json"),
    }

    def publish_release(commit: str, release_image: str) -> None:
        release = {
            "version": "1.0.0",
            "commit": commit,
            "built_at": built_at,
            "image": release_image,
            "files": file_hashes,
        }
        release_raw = json_bytes(release)
        empty_config = json_bytes({})
        artifact = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": descriptor(empty_config, "application/vnd.oci.empty.v1+json"),
            "layers": [
                descriptor(
                    release_raw,
                    "application/json",
                    {"org.opencontainers.image.title": "release-manifest.json"},
                )
            ],
        }
        artifact_raw = json_bytes(artifact)
        manifests[f"release-{commit}"] = (artifact_raw, artifact["mediaType"])
        blobs[digest(release_raw)] = (release_raw, "application/json")
        blobs[digest(empty_config)] = (
            empty_config,
            "application/vnd.oci.empty.v1+json",
        )

    publish_release(GOOD_COMMIT, f"ghcr.io/{REPOSITORY}@{image_digest}")
    manifests[BAD_COMMIT] = (index_raw, index["mediaType"])
    publish_release(BAD_COMMIT, f"ghcr.io/{REPOSITORY}@sha256:{'0' * 64}")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/token":
                self.respond(200, json_bytes({"token": "test-token"}), "application/json", "")
                return
            if self.headers.get("Authorization") != "Bearer test-token":
                self.respond(401, b"unauthorized", "text/plain", "")
                return
            prefix = f"/v2/{REPOSITORY}/manifests/"
            if self.path.startswith(prefix):
                reference = self.path.removeprefix(prefix)
                item = manifests.get(reference)
                if item:
                    content, media_type = item
                    self.respond(200, content, media_type, digest(content))
                    return
            prefix = f"/v2/{REPOSITORY}/blobs/"
            if self.path.startswith(prefix):
                item = blobs.get(self.path.removeprefix(prefix))
                if item:
                    content, media_type = item
                    self.respond(200, content, media_type, "")
                    return
            self.respond(404, b"not found", "text/plain", "")

        def respond(self, status: int, content: bytes, media_type: str, content_digest: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(content)))
            if content_digest:
                self.send_header("Docker-Content-Digest", content_digest)
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port_file.write_text(str(server.server_port), encoding="ascii")
    server.serve_forever()


if __name__ == "__main__":
    raise SystemExit(main())
