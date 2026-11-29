#!/usr/bin/env node
// scripts/web_build.mjs — stamp web/build.json (M4D cache-busting manifest).
//
// The backend serves web/ with Last-Modified + ETag and no Cache-Control, so browsers
// keep ES modules "heuristically fresh" for a while and nested `import './x.js'` URLs
// carry no version: right after a deploy a reload re-fetched only index.html and ran
// the PREVIOUS deploy's cached modules (Gus stood at the old spot instead of sitting).
//
// web/build.json = { id, modules }. `id` is a content hash of everything the browser
// can load from web/; `modules` lists every ES module. web/index.html reads it with
// `cache: 'no-store'` and loads each module as `<module>?v=<id>` through an import map.
//
//   node scripts/web_build.mjs          rewrite web/build.json (run after ANY web/ change)
//   node scripts/web_build.mjs --check  exit 1 when web/build.json is out of date
//
// web/tests/room.test.mjs fails while the committed manifest is stale.

import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const WEB_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'web');
export const BUILD_FILE = 'build.json';
// Not shipped to / not loaded by the browser, or the manifest itself.
const EXCLUDED = [/^tests\//, /^assets\/source\//, /^build\.json$/, /(^|\/)\.DS_Store$/];

function listFiles(dir, prefix = '') {
  const out = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isDirectory()) out.push(...listFiles(join(dir, entry.name), rel));
    else if (entry.isFile()) out.push(rel);
  }
  return out;
}

/** Every file the deployed page can load, sorted (posix paths relative to web/). */
export function listWebFiles(webDir = WEB_DIR) {
  return listFiles(webDir).filter((f) => !EXCLUDED.some((re) => re.test(f))).sort();
}

/** The manifest for the current contents of web/: deterministic, content-addressed. */
export function computeWebBuild(webDir = WEB_DIR) {
  const files = listWebFiles(webDir);
  const hash = createHash('sha256');
  for (const f of files) {
    hash.update(f);
    hash.update('\0');
    hash.update(createHash('sha256').update(readFileSync(join(webDir, f))).digest('hex'));
    hash.update('\n');
  }
  return {
    id: hash.digest('hex').slice(0, 16),
    modules: files.filter((f) => f.endsWith('.js')),
  };
}

export function readWebBuild(webDir = WEB_DIR) {
  try {
    return JSON.parse(readFileSync(join(webDir, BUILD_FILE), 'utf8'));
  } catch {
    return null;
  }
}

export function serializeWebBuild(build) {
  return `${JSON.stringify(build, null, 2)}\n`;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const build = computeWebBuild();
  const current = readWebBuild();
  const upToDate = current !== null && serializeWebBuild(current) === serializeWebBuild(build);
  if (process.argv.includes('--check')) {
    if (!upToDate) {
      console.error(`web/build.json is stale (expected id ${build.id}). Run: node scripts/web_build.mjs`);
      process.exit(1);
    }
    console.log(`web/build.json is up to date (${build.id})`);
  } else {
    if (!upToDate) writeFileSync(join(WEB_DIR, BUILD_FILE), serializeWebBuild(build));
    console.log(`${upToDate ? 'unchanged' : 'wrote'} web/build.json: id ${build.id}, ${build.modules.length} modules`);
  }
}
