#!/usr/bin/env node
/**
 * Build-time bundle budget & entry-purity gate.
 *
 * Enforces:
 * 1. dist/index.html must never reference heavy viewer libraries (shiki, mermaid, katex).
 * 2. Entry JS (index-*.js) transitive static import graph must never pull in shiki,
 *    mermaid, katex, or markdown viewer chunks.
 * 3. Entry critical-path JS (entry + transitive static JS imports) gzipped size <= 150 KB.
 * 4. MarkdownViewer-*.js and CodeViewer-*.js static import graphs must never pull in
 *    shiki, zsh, mermaid, or wasm chunks; MarkdownViewer chunk gzipped size <= 150 KB.
 * 5. No single JS chunk may exceed 1,800 KB raw (prevents blanket language-pack bundling).
 */
import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const distDir = path.resolve(__dirname, '..', 'dist')
const assetsDir = path.join(distDir, 'assets')

const MAX_ENTRY_GZIP_KB = 150
const MAX_MARKDOWN_VIEWER_GZIP_KB = 150
const MAX_SINGLE_CHUNK_RAW_KB = 1800
const FORBIDDEN_IN_INDEX_HTML = /shiki|mermaid|katex/i
const FORBIDDEN_IN_ENTRY_GRAPH = /shiki|mermaid|katex|markdown/i
const FORBIDDEN_IN_VIEWER_STATIC_GRAPH = /(?:^|\/)(?:shiki|zsh|mermaid|wasm)[^/]*\.js$/i

const errors = []

function gzipKb(buf) {
  return zlib.gzipSync(buf, { level: 9 }).length / 1024
}

function collectStaticJsImports(jsContent) {
  const imports = new Set()
  // Matches both minified (`import{a}from"./x.js"`, `export{a}from"./x.js"`, `import"./x.js"`)
  // and formatted static ES imports while excluding dynamic `import("./x.js")`.
  const re = /(?:\bfrom\s*|(?:^|[;}\n])\s*import\s*)["'](\.\/[^"']+\.js)["']/g
  let m
  while ((m = re.exec(jsContent)) !== null) {
    imports.add(m[1].replace(/^\.\//, ''))
  }
  return [...imports]
}

function walkStaticGraph(rootFilename) {
  const visited = new Set()
  const queue = [rootFilename]
  while (queue.length > 0) {
    const file = queue.shift()
    if (visited.has(file)) continue
    visited.add(file)
    const full = path.join(assetsDir, file)
    if (!fs.existsSync(full)) continue
    const code = fs.readFileSync(full, 'utf8')
    for (const dep of collectStaticJsImports(code)) {
      if (!visited.has(dep)) queue.push(dep)
    }
  }
  return [...visited]
}

if (!fs.existsSync(path.join(distDir, 'index.html'))) {
  console.error('[bundle-budget] FAIL: dist/index.html not found. Run `vite build` first.')
  process.exit(1)
}

const indexHtml = fs.readFileSync(path.join(distDir, 'index.html'), 'utf8')

// Check 1: dist/index.html purity
if (FORBIDDEN_IN_INDEX_HTML.test(indexHtml)) {
  const matches = indexHtml.match(new RegExp(FORBIDDEN_IN_INDEX_HTML.source, 'gi')) || []
  errors.push(`dist/index.html references forbidden heavy assets: ${[...new Set(matches)].join(', ')}`)
}

// Locate entry JS from index.html
const entryMatch = indexHtml.match(/<script[^>]+src="\/assets\/([^"]+\.js)"/)
if (!entryMatch) {
  errors.push('Could not locate entry JS <script src="/assets/..."> in dist/index.html')
} else {
  const entryFile = entryMatch[1]
  const entryGraph = walkStaticGraph(entryFile)

  // Check 2: transitive static import graph purity
  for (const chunk of entryGraph) {
    if (FORBIDDEN_IN_ENTRY_GRAPH.test(chunk)) {
      errors.push(`Entry static import graph includes forbidden chunk: ${chunk}`)
    }
  }

  // Check 3: entry critical-path gzipped budget
  let totalRawKb = 0
  let totalGzipKb = 0
  for (const chunk of entryGraph) {
    const buf = fs.readFileSync(path.join(assetsDir, chunk))
    totalRawKb += buf.length / 1024
    totalGzipKb += gzipKb(buf)
  }
  console.log(
    `[bundle-budget] Entry critical path: ${entryGraph.join(', ')} | ` +
    `${totalRawKb.toFixed(1)} KB raw / ${totalGzipKb.toFixed(1)} KB gzip`,
  )
  if (totalGzipKb > MAX_ENTRY_GZIP_KB) {
    errors.push(
      `Entry critical-path JS gzip (${totalGzipKb.toFixed(1)} KB) exceeds budget (${MAX_ENTRY_GZIP_KB} KB)`,
    )
  }
}

// Check 4: MarkdownViewer & CodeViewer static import purity + size budget
const jsFiles = fs.readdirSync(assetsDir).filter((f) => f.endsWith('.js'))
for (const viewerPrefix of ['MarkdownViewer-', 'CodeViewer-']) {
  const viewerChunk = jsFiles.find((f) => f.startsWith(viewerPrefix))
  if (!viewerChunk) {
    errors.push(`Expected async viewer chunk starting with ${viewerPrefix} not found`)
    continue
  }
  const graph = walkStaticGraph(viewerChunk)
  for (const dep of graph) {
    if (FORBIDDEN_IN_VIEWER_STATIC_GRAPH.test(dep)) {
      errors.push(`${viewerChunk} statically imports heavy chunk: ${dep} (must be lazy dynamic import)`)
    }
  }
  if (viewerPrefix === 'MarkdownViewer-') {
    const buf = fs.readFileSync(path.join(assetsDir, viewerChunk))
    const gz = gzipKb(buf)
    console.log(
      `[bundle-budget] ${viewerChunk}: ${(buf.length / 1024).toFixed(1)} KB raw / ${gz.toFixed(1)} KB gzip | static deps: ${graph.join(', ')}`,
    )
    if (gz > MAX_MARKDOWN_VIEWER_GZIP_KB) {
      errors.push(
        `${viewerChunk} gzip (${gz.toFixed(1)} KB) exceeds budget (${MAX_MARKDOWN_VIEWER_GZIP_KB} KB)`,
      )
    }
  }
}

// Check 5: max single JS chunk size
let largestName = ''
let largestRawKb = 0
for (const file of jsFiles) {
  const rawKb = fs.statSync(path.join(assetsDir, file)).size / 1024
  if (rawKb > largestRawKb) {
    largestRawKb = rawKb
    largestName = file
  }
  if (rawKb > MAX_SINGLE_CHUNK_RAW_KB) {
    errors.push(
      `Single JS chunk ${file} (${rawKb.toFixed(1)} KB raw) exceeds limit (${MAX_SINGLE_CHUNK_RAW_KB} KB raw)`,
    )
  }
}
console.log(
  `[bundle-budget] Total JS chunks: ${jsFiles.length} | Largest: ${largestName} (${largestRawKb.toFixed(1)} KB raw)`,
)

if (errors.length > 0) {
  console.error('\n[bundle-budget] FAILED:')
  for (const err of errors) {
    console.error(`  - ${err}`)
  }
  process.exit(1)
}

console.log('[bundle-budget] OK')
