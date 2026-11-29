#!/usr/bin/env node
// Build and verify the file maps shared by the panel image and release artifact.

import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const IMAGE_REPOSITORY = "ghcr.io/anysda/ai-proxy/panel";

function fail(message) {
  console.error(`panel manifest: ${message}`);
  process.exit(1);
}

function listFiles(directory, root = directory) {
  const files = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const absolute = join(directory, entry.name);
    if (entry.isSymbolicLink()) fail(`symbolic links are not allowed: ${absolute}`);
    if (entry.isDirectory()) files.push(...listFiles(absolute, root));
    else if (entry.isFile()) files.push(relative(root, absolute).split("\\").join("/"));
    else fail(`unsupported filesystem entry: ${absolute}`);
  }
  return files.sort();
}

function hashFiles(root) {
  const files = {};
  for (const name of listFiles(root)) {
    if (name === "manifest.json") continue;
    files[name] = createHash("sha256").update(readFileSync(join(root, name))).digest("hex");
  }
  for (const required of ["index.html", "200.html"]) {
    if (!files[required]) fail(`the generated panel does not contain ${required}`);
  }
  return files;
}

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch (error) {
    fail(`cannot read ${path}: ${error.message}`);
  }
}

function validateCommit(commit) {
  if (!/^[0-9a-f]{40}$/.test(commit)) fail("commit must be a lowercase 40-character SHA");
}

function validateManifest(manifest) {
  if (!manifest || typeof manifest !== "object") fail("manifest must be a JSON object");
  validateCommit(manifest.commit ?? "");
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(manifest.built_at ?? "")) {
    fail("built_at must be an ISO 8601 UTC timestamp");
  }
  if (!manifest.files || typeof manifest.files !== "object" || Array.isArray(manifest.files)) {
    fail("files must be an object");
  }
  for (const [name, digest] of Object.entries(manifest.files)) {
    if (name.startsWith("/") || name.includes("\\") || name.split("/").some((part) => !part || part === "." || part === "..")) {
      fail(`unsafe file path: ${name}`);
    }
    if (!/^[0-9a-f]{64}$/.test(digest)) fail(`invalid SHA-256 for ${name}`);
  }
}

function verifyFiles(root, expected) {
  const actual = hashFiles(root);
  const expectedNames = Object.keys(expected).sort();
  const actualNames = Object.keys(actual).sort();
  if (JSON.stringify(actualNames) !== JSON.stringify(expectedNames)) fail("the file set differs from the manifest");
  for (const name of expectedNames) {
    if (actual[name] !== expected[name]) fail(`SHA-256 mismatch for ${name}`);
  }
}

const [mode, ...args] = process.argv.slice(2);
if (mode === "image" && args.length === 3) {
  const [directory, commit, builtAt] = args;
  const root = resolve(directory);
  validateCommit(commit);
  const manifest = { commit, built_at: builtAt, files: hashFiles(root) };
  validateManifest(manifest);
  writeFileSync(join(root, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
} else if (mode === "release" && args.length === 5) {
  const [directory, version, image, output, commit] = args;
  const root = resolve(directory);
  const embedded = readJson(join(root, "manifest.json"));
  validateManifest(embedded);
  if (embedded.commit !== commit) fail("the embedded commit differs from the source commit");
  if (!/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$/.test(version)) {
    fail("version must be a semantic version without a v prefix");
  }
  const imagePrefix = `${IMAGE_REPOSITORY}@sha256:`;
  if (!image.startsWith(imagePrefix) || !/^[0-9a-f]{64}$/.test(image.slice(imagePrefix.length))) {
    fail(`image must be a digest in ${IMAGE_REPOSITORY}`);
  }
  verifyFiles(root, embedded.files);
  const release = { version, commit, built_at: embedded.built_at, image, files: embedded.files };
  writeFileSync(resolve(output), `${JSON.stringify(release, null, 2)}\n`);
} else if (mode === "verify" && args.length === 2) {
  const root = resolve(args[0]);
  const release = readJson(resolve(args[1]));
  validateManifest(release);
  verifyFiles(root, release.files);
  const embedded = readJson(join(root, "manifest.json"));
  validateManifest(embedded);
  if (embedded.commit !== release.commit || embedded.built_at !== release.built_at) {
    fail("the embedded image manifest differs from the release manifest");
  }
  if (JSON.stringify(embedded.files) !== JSON.stringify(release.files)) fail("the embedded file map differs");
  console.log(`verified ${Object.keys(release.files).length} panel files`);
} else {
  fail("usage: image DIRECTORY COMMIT BUILT_AT | release DIRECTORY VERSION IMAGE OUTPUT COMMIT | verify DIRECTORY RELEASE_MANIFEST");
}
