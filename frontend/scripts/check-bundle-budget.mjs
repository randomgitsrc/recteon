#!/usr/bin/env node
/**
 * Build-artifact bundle budget & entry-purity gate.
 *
 * Enforces:
 * 1. dist/index.html must not statically load or modulepreload heavy detail renderers
 *    (shiki, mermaid, katex).
 * 2. The entry JS chunk (index-*.js) and its transitive static import graph must not
 *    import heavy detail renderers (shiki, mermaid, katex, markdown).
 * 3. Entry critical-path JS total gzipped size must stay <= 150 KB.
 * 4. No single JS chunk in dist/assets/ may exceed 1,800 KB raw (prevents accidental
 *    monolithic collapse of lazy dynamic imports such as Shiki grammars or Mermaid diagrams).
 */

import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'

const distDir = path.resolve(process.cwd(), 'dist')
const assetsDir = path.join(distDir, 'assets')
const indexHtmlPath = path.join(distDir, 'index.html')

const FORBIDDEN_ENTRY_PATTERNS = [/shiki/i, /mermaid/i, /katex/i]
const FORBIDDEN_STATIC_IMPORT_PATTERNS = [/shiki/i, /mermaid/i, /katex/i, /markdown/i]
const MAX_ENTRY_CRITICAL_GZIP_BYTES = 150 * 1024
const MAX_SINGLE_JS_CHUNK_RAW_BYTES = 1800 * 1024

const errors = []

if (!fs.existsSync(indexHtmlPath) || !fs.existsSync(assetsDir)) {
  console.error('[bundle-budget] FAIL: dist/index.html or dist/assets/ not found. Run vite build first.')
  process.exit(1)
}

const indexHtml = fs.readFileSync(indexHtmlPath, 'utf-8')
const htmlAssetRefs = [...indexHtml.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((m) => m[1])

for (const ref of htmlAssetRefs) {
  for (const pat of FORBIDDEN_ENTRY_PATTERNS) {
    if (pat.test(ref)) {
      errors.push(`dist/index.html references forbidden heavy asset on initial load: ${ref}`)
    }
  }
}

const entryScriptMatch = indexHtml.match(/<script[^>]+src="\/assets\/([^"]+\.js)"/)
if (!entryScriptMatch) {
  errors.push('Could not locate entry <script src="/assets/*.js"> in dist/index.html')
} else {
  const entryName = entryScriptMatch[1]
  const visited = new Set()
  const queue = [entryName]
  let totalCriticalRaw = 0
  let totalCriticalGzip = 0

  while (queue.length > 0) {
    const file = queue.shift()
    if (visited.has(file)) continue
    visited.add(file)

    const fullPath = path.join(assetsDir, file)
    if (!fs.existsSync(fullPath)) {
      errors.push(`Entry static dependency missing on disk: assets/${file}`)
      continue
    }

    const buf = fs.readFileSync(fullPath)
    totalCriticalRaw += buf.length
    totalCriticalGzip += zlib.gzipSync(buf).length

    const content = buf.toString('utf-8')
    const staticImports = [...content.matchAll(/from\s*["']\.\/([^"']+\.js)["']/g)].map((m) => m[1])
    for (const dep of staticImports) {
      for (const pat of FORBIDDEN_STATIC_IMPORT_PATTERNS) {
        if (pat.test(dep)) {
          errors.push(`Entry critical-path chunk ${file} statically imports forbidden heavy chunk: ${dep}`)
        }
      }
      if (!visited.has(dep)) queue.push(dep)
    }
  }

  if (totalCriticalGzip > MAX_ENTRY_CRITICAL_GZIP_BYTES) {
    errors.push(
      `Entry critical-path JS gzip size (${(totalCriticalGzip / 1024).toFixed(1)} KB across ${visited.size} chunk(s)) exceeds limit (${MAX_ENTRY_CRITICAL_GZIP_BYTES / 1024} KB)`,
    )
  }

  console.log(
    `[bundle-budget] Entry critical path: ${[...visited].join(', ')} | ${(totalCriticalRaw / 1024).toFixed(1)} KB raw / ${(totalCriticalGzip / 1024).toFixed(1)} KB gzip`,
  )
}

const jsChunks = fs.readdirSync(assetsDir).filter((f) => f.endsWith('.js'))
let largestName = ''
let largestRaw = 0

for (const chunk of jsChunks) {
  const rawBytes = fs.statSync(path.join(assetsDir, chunk)).size
  if (rawBytes > largestRaw) {
    largestRaw = rawBytes
    largestName = chunk
  }
  if (rawBytes > MAX_SINGLE_JS_CHUNK_RAW_BYTES) {
    errors.push(
      `JS chunk ${chunk} (${(rawBytes / 1024).toFixed(1)} KB raw) exceeds single-chunk limit (${MAX_SINGLE_JS_CHUNK_RAW_BYTES / 1024} KB raw)`,
    )
  }
}

console.log(
  `[bundle-budget] Total JS chunks: ${jsChunks.length} | Largest: ${largestName} (${(largestRaw / 1024).toFixed(1)} KB raw)`,
)

if (errors.length > 0) {
  console.error('[bundle-budget] FAIL:')
  for (const err of errors) {
    console.error(`  - ${err}`)
  }
  process.exit(1)
}

console.log('[bundle-budget] OK')
