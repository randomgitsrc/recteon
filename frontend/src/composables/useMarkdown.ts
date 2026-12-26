import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'
import mkKatex from '@iktakahiro/markdown-it-katex'
import mkTaskLists from 'markdown-it-task-lists'
import mkFootnote from 'markdown-it-footnote'
import mkSub from 'markdown-it-sub'
import mkSup from 'markdown-it-sup'
import type { TocHeading, MarkdownBlock, MarkdownBlocksResult } from '@/types'
type HighlightCodeFn = (code: string, lang: string, theme: 'github-dark' | 'github-light') => Promise<string>
let shikiHighlightPromise: Promise<HighlightCodeFn> | null = null
function loadShikiHighlightCode(): Promise<HighlightCodeFn> {
  if (!shikiHighlightPromise) {
    shikiHighlightPromise = import('./useShiki')
      .then((mod) => mod.useShiki().highlightCode)
      .catch((err) => {
        shikiHighlightPromise = null
        throw err
      })
  }
  return shikiHighlightPromise
}
import { resolvePath } from '@/utils/path-map'
import type { PathMap } from '@/utils/path-map'

// Compat type for MarkdownViewer (removed in Task 7)
export interface MarkdownRenderResult extends MarkdownBlocksResult {
  html: string
  mermaidSources: Map<number, string>
  plantumlSources: Map<number, string>
  svgSources: Map<number, string>
}

function buildCodeBlockWrapper(
  lang: string,
  code: string,
  highlighted: string,
  escapeFn: (text: string) => string,
): string {
  return `<div class="code-block-wrapper">
    <div class="code-block-header">
      <span class="code-lang">${lang.toUpperCase()}</span>
      <button class="code-copy-btn" data-code="${escapeFn(code)}" data-action="copy-code-block">Copy</button>
    </div>
    ${highlighted}
  </div>`
}

function buildFallbackCodeBlock(
  lang: string,
  code: string,
  escapeFn: (text: string) => string,
): string {
  const escapedCode = code
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
  return `<div class="code-block-wrapper">
    <div class="code-block-header">
      <span class="code-lang">${lang.toUpperCase()}</span>
      <button class="code-copy-btn" data-code="${escapeFn(code)}" data-action="copy-code-block">Copy</button>
    </div>
    <pre><code class="language-${lang}">${escapedCode}</code></pre>
  </div>`
}

export function useMarkdown() {
  const md = new MarkdownIt({ html: true, linkify: true, typographer: true })
  md.use(mkKatex, { throwOnError: false })
  md.use(mkTaskLists)
  md.use(mkFootnote)
  md.use(mkSub)
  md.use(mkSup)

  // Front matter extraction regex - must be at the very beginning of the file
  // Note: no /m flag so ^ matches only start of string, not each line
  const frontMatterRegex = /^---\s*\n([\s\S]*?)\n---\s*\n/

  function slugify(text: string): string {
    // Keep CJK characters and other word characters, remove punctuation
    return text
      .toLowerCase()
      .replace(/[^\w\s一-龥぀-ゟ゠-ヿ-]/g, '') // Keep CJK, hiragana, katakana
      .replace(/\s+/g, '-')
      .replace(/^-+|-+$/g, '') // Trim leading/trailing dashes
      .substring(0, 50) || 'heading' // Fallback if empty
  }

  interface InlineTokenLike {
    type: string
    content: string
    children: InlineTokenLike[] | null
  }

  // Heading display text must be the rendered plain text (no markdown markup),
  // so the TOC and the body heading read the same string.
  function inlinePlainText(children: InlineTokenLike[]): string {
    let out = ''
    for (const child of children) {
      if (child.type === 'text' || child.type === 'code_inline') out += child.content
      else if (child.type === 'image') out += inlinePlainText(child.children ?? [])
      else if (child.type === 'softbreak' || child.type === 'hardbreak') out += ' '
    }
    return out.trim()
  }

  function escapeHtmlAttribute(text: string): string {
    return text
      .replace(/&/g, '&amp;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
  }

  function escapeHtml(text: string): string {
    return text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
  }

  // Override inline code renderer
  md.renderer.rules.code_inline = (tokens, idx) => {
    const token = tokens[idx]
    const code = token.content
    const escapedCode = code
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
    return `<code>${escapedCode}</code>`
  }

  // Store code blocks for async highlighting
  interface CodeBlock {
    index: number
    lang: string
    code: string
  }

  function rewriteHtmlRefs(html: string, pathMap: PathMap, slug: string): string {
    const doc = new DOMParser().parseFromString(html, 'text/html')

    for (const img of doc.querySelectorAll('img[src]')) {
      const src = img.getAttribute('src')
      if (!src) continue
      const fileId = resolvePath(src, pathMap)
      if (fileId !== null) {
        img.setAttribute('src', `/api/v1/entries/${slug}/files/${fileId}/content`)
      }
    }

    for (const a of doc.querySelectorAll('a[href]')) {
      const href = a.getAttribute('href')
      if (!href) continue
      const fileId = resolvePath(href, pathMap)
      if (fileId !== null) {
        a.setAttribute('href', `/${slug}?file=${fileId}`)
        a.setAttribute('data-recteon-file-id', String(fileId))
      }
    }

    return doc.body.innerHTML
  }

  function parseMarkdownPass(
    content: string,
    pathMap: PathMap | null = null,
    slug: string = '',
  ) {
    const headings: TocHeading[] = []
    // 全局唯一 ID 分配：记录**最终 ID**而非基础 slug 的次数。
    // 只数基础 slug 会出现「## foo / ## foo / ## foo-1」→ foo / foo-1 / foo-1 的碰撞，
    // 因为自然标题 `foo-1` 的基础 slug 与重复标题的派生产物相同。
    // 每次 renderMarkdown 调用都新建本 Set，故不同文档之间互不影响。
    const usedHeadingIds = new Set<string>()
    const codeBlocks: CodeBlock[] = []
    let frontMatterHtml = ''
    let processedContent = content
    const frontMatterMatch = content.match(frontMatterRegex)
    if (frontMatterMatch) {
      const frontMatterContent = frontMatterMatch[1].trim()
      processedContent = content.slice(frontMatterMatch[0].length)

      // Parse front matter into key-value pairs (supporting multi-line values)
      const frontMatterData: Array<{ key: string; value: string; isMultiLine: boolean }> = []
      const lines = frontMatterContent.split('\n')
      let currentKey = ''
      let currentValue = ''
      let isMultiLine = false

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i]
        const match = line.match(/^(\w+):\s*(.*)$/)

        if (match) {
          // Save previous entry if exists
          if (currentKey) {
            frontMatterData.push({
              key: currentKey,
              value: currentValue.trim(),
              isMultiLine
            })
          }
          currentKey = match[1]
          const valuePart = match[2].trim()

          // Check for multi-line indicator (>)
          if (valuePart === '>') {
            isMultiLine = true
            currentValue = ''
            // Collect following indented lines
            i++
            while (i < lines.length && (lines[i].startsWith('  ') || lines[i] === '')) {
              currentValue += (currentValue ? '\n' : '') + lines[i].replace(/^  /, '')
              i++
            }
            i-- // Step back one line since the outer loop will increment
          } else if (valuePart.startsWith('>')) {
            // Folded style with content on same line
            isMultiLine = true
            currentValue = valuePart.slice(1).trim()
            // Collect following indented lines
            i++
            while (i < lines.length && (lines[i].startsWith('  ') || lines[i] === '')) {
              currentValue += (currentValue ? '\n' : '') + lines[i].replace(/^  /, '')
              i++
            }
            i-- // Step back one line
          } else {
            isMultiLine = false
            currentValue = valuePart
          }
        } else if (currentKey && isMultiLine && line.startsWith('  ')) {
          // Continuation of multi-line value
          currentValue += (currentValue ? '\n' : '') + line.replace(/^  /, '')
        }
      }

      // Save last entry
      if (currentKey) {
        frontMatterData.push({
          key: currentKey,
          value: currentValue.trim(),
          isMultiLine
        })
      }

      if (frontMatterData.length > 0) {
        // Build front matter HTML (compact design without header)
        frontMatterHtml = `<div class="front-matter">
          <div class="front-matter-content">
            ${frontMatterData.map(({ key, value, isMultiLine }) => {
              // Handle array format like [tag1, tag2]
              if (value.startsWith('[') && value.endsWith(']')) {
                const items = value.slice(1, -1).split(',').map(v => v.trim()).filter(Boolean)
                return `<div class="front-matter-row">
                  <span class="front-matter-key">${escapeHtml(key)}</span>
                  <span class="front-matter-separator">:</span>
                  <span class="front-matter-value">
                    ${items.map(item => `<span class="front-matter-tag">${escapeHtml(item)}</span>`).join('')}
                  </span>
                </div>`
              }
              // Handle multi-line text
              if (isMultiLine) {
                return `<div class="front-matter-row multi-line">
                  <span class="front-matter-key">${escapeHtml(key)}</span>
                  <span class="front-matter-separator">:</span>
                  <span class="front-matter-value">
                    ${value.split('\n').map(v => `<span class="front-matter-line">${escapeHtml(v)}</span>`).join('')}
                  </span>
                </div>`
              }
              // Handle empty value (like place:)
              if (!value) {
                return `<div class="front-matter-row">
                  <span class="front-matter-key">${escapeHtml(key)}</span>
                  <span class="front-matter-separator">:</span>
                  <span class="front-matter-value empty">—</span>
                </div>`
              }
              // Standard key-value
              return `<div class="front-matter-row">
                <span class="front-matter-key">${escapeHtml(key)}</span>
                <span class="front-matter-separator">:</span>
                <span class="front-matter-value">${escapeHtml(value)}</span>
              </div>`
            }).join('')}
          </div>
        </div>`
      }
    }

    // Store original fence renderer
    const originalFence = md.renderer.rules.fence

    // Raw inline SVG protection: markdown-it's html_block rule breaks an <svg>
    // block at every internal blank line, and single-line fragments like
    // `<text ...>label</text>` fall back to paragraph rendering (`<p><text>`).
    // A <p> inside the svg foreign content forces the HTML parser to break out,
    // closing the <svg> early; DOMPurify then drops the stray SVG elements and
    // the cascading fragments swallow the rest of the block. Extracting block
    // level `<svg>...</svg>` (line-start, outside fences) into placeholders and
    // sanitizing each one as its own html block keeps inline SVG rendering
    // intact. Indented (list-nested) svg and nested <svg> are not extracted.
    const rawSvgChunks: string[] = []
    {
      const svgLines: string[] = processedContent.split('\n')
      const outLines: string[] = []
      let inFence = false
      let fenceMarker = ''
      let collecting: string[] | null = null
      for (const line of svgLines) {
        const fenceMatch = line.match(/^\s{0,3}(```+|~~~+)/)
        if (collecting === null) {
          if (fenceMatch && !inFence) {
            inFence = true
            fenceMarker = fenceMatch[1].slice(0, 3)
            outLines.push(line)
            continue
          }
          if (inFence) {
            if (line.includes(fenceMarker)) inFence = false
            outLines.push(line)
            continue
          }
          if (/^<svg\b/.test(line)) {
            collecting = [line]
            if (/<\/svg>\s*$/.test(line)) {
              rawSvgChunks.push(collecting.join('\n'))
              outLines.push(`\n<!--RAW_SVG_${rawSvgChunks.length - 1}-->\n`)
              collecting = null
            }
            continue
          }
          outLines.push(line)
        } else {
          collecting.push(line)
          if (/<\/svg>\s*$/.test(line)) {
            rawSvgChunks.push(collecting.join('\n'))
            outLines.push(`\n<!--RAW_SVG_${rawSvgChunks.length - 1}-->\n`)
            collecting = null
          }
        }
      }
      if (collecting !== null) outLines.push(...collecting)
      processedContent = outLines.join('\n')
    }

    // First pass: collect code blocks
    md.renderer.rules.fence = (tokens, idx) => {
      const token = tokens[idx]
      const code = token.content
      const lang = token.info.trim() || 'text'
      const index = codeBlocks.length
      codeBlocks.push({ index, lang, code })
      // Placeholder that will be replaced
      return `<!--CODE_BLOCK_${index}-->`
    }

    // 分配一个在整个文档内唯一的最终 ID。
    // 逐个候选检查（base / base-1 / base-2 …）直到找到未使用过的，
    // 而不是按基础 slug 计数——后者无法避免与**自然**标题（如 `foo-1`）相撞。
    function allocateHeadingId(baseSlug: string): string {
      const base = baseSlug || 'heading'
      let candidate = base
      let suffix = 1
      while (usedHeadingIds.has(candidate)) {
        candidate = `${base}-${suffix}`
        suffix += 1
      }
      usedHeadingIds.add(candidate)
      return candidate
    }

    // Set up heading renderer — single source of truth for body anchors and TOC entries
    const originalHeading = md.renderer.rules.heading_open
    md.renderer.rules.heading_open = (tokens, idx, options, env, self) => {
      const token = tokens[idx]
      const level = parseInt(token.tag.substring(1))
      if (level >= 1 && level <= 4) {
        const nextToken = tokens[idx + 1]
        if (nextToken?.type === 'inline') {
          const plain = inlinePlainText((nextToken.children ?? []) as InlineTokenLike[]) || nextToken.content
          const baseId = slugify(plain)
          const id = allocateHeadingId(baseId)
          token.attrSet('id', id)
          headings.push({ level, text: plain, id })
        }
      }
      return originalHeading ? originalHeading(tokens, idx, options, env, self) : self.renderToken(tokens, idx, options)
    }

    // Override image renderer for path resolution
    const originalImage = md.renderer.rules.image
    if (pathMap && slug) {
      md.renderer.rules.image = (tokens, idx, options, env, self) => {
        const token = tokens[idx]
        const srcAttr = token.attrGet('src')
        if (srcAttr) {
          const fileId = resolvePath(srcAttr, pathMap)
          if (fileId !== null) {
            token.attrSet('src', `/api/v1/entries/${slug}/files/${fileId}/content`)
          }
        }
        return originalImage
          ? originalImage(tokens, idx, options, env, self)
          : self.renderToken(tokens, idx, options)
      }
    }

    // Override link_open renderer for path resolution
    const originalLinkOpen = md.renderer.rules.link_open
    if (pathMap && slug) {
      md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
        const token = tokens[idx]
        const hrefAttr = token.attrGet('href')
        if (hrefAttr) {
          const fileId = resolvePath(hrefAttr, pathMap)
          if (fileId !== null) {
            token.attrSet('href', `/${slug}?file=${fileId}`)
            token.attrSet('data-recteon-file-id', String(fileId))
          }
        }
        return originalLinkOpen
          ? originalLinkOpen(tokens, idx, options, env, self)
          : self.renderToken(tokens, idx, options)
      }
    }

    // Render markdown (with placeholders) - use processedContent (without front matter)
    let html = md.render(processedContent)

    // Restore link_open renderer
    if (pathMap && slug) {
      md.renderer.rules.link_open = originalLinkOpen
    }

    // Restore image renderer
    if (pathMap && slug) {
      md.renderer.rules.image = originalImage
    }

    // Restore heading renderer
    md.renderer.rules.heading_open = originalHeading

    // Restore fence renderer
    md.renderer.rules.fence = originalFence

    return { html, headings, codeBlocks, frontMatterHtml, rawSvgChunks }
  }

  function finalizeBlocks(
    blocks: MarkdownBlock[],
    frontMatterHtml: string,
    pathMap: PathMap | null,
    slug: string,
  ): MarkdownBlock[] {
    if (frontMatterHtml) {
      blocks.unshift({ type: 'html', html: frontMatterHtml })
    }
    for (const block of blocks) {
      if (block.type === 'html') {
        block.html = DOMPurify.sanitize(block.html, {
          ADD_ATTR: ['data-action', 'data-code', 'data-line', 'data-block-id', 'data-index', 'data-mode', 'data-recteon-file-id', 'target', 'rel'],
          ADD_TAGS: ['button'],
        })
      }
    }
    if (pathMap && slug) {
      for (const block of blocks) {
        if (block.type === 'html') {
          block.html = rewriteHtmlRefs(block.html, pathMap, slug)
        }
      }
    }
    return blocks
  }

  function splitHtmlSegments(part: string, rawSvgChunks: string[]): MarkdownBlock[] {
    const segmentBlocks: MarkdownBlock[] = []
    const svgParts = part.split(/<!--RAW_SVG_(\d+)-->/)
    for (let j = 0; j < svgParts.length; j++) {
      if (j % 2 === 0) {
        const segment = svgParts[j].trim()
        if (segment) {
          segmentBlocks.push({ type: 'html', html: segment })
        }
      } else {
        const svgIdx = parseInt(svgParts[j])
        const rawSvg = rawSvgChunks[svgIdx]
        if (rawSvg) {
          segmentBlocks.push({ type: 'html', html: rawSvg })
        }
      }
    }
    return segmentBlocks
  }

  function renderPreview(
    content: string,
    pathMap: PathMap | null = null,
    slug: string = '',
  ): MarkdownRenderResult & { hasCodeBlocks: boolean } {
    const { html, headings, codeBlocks, frontMatterHtml, rawSvgChunks } = parseMarkdownPass(content, pathMap, slug)
    const parts = html.split(/<!--CODE_BLOCK_(\d+)-->/)
    const blocks: MarkdownBlock[] = []
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 0) {
        blocks.push(...splitHtmlSegments(parts[i], rawSvgChunks))
      } else {
        const blockIdx = parseInt(parts[i])
        const codeBlock = codeBlocks[blockIdx]
        if (codeBlock.lang === 'mermaid' || codeBlock.lang === 'plantuml' || codeBlock.lang === 'svg') {
          blocks.push({
            type: 'diagram',
            lang: codeBlock.lang as 'mermaid' | 'plantuml' | 'svg',
            code: codeBlock.code,
            codeViewHtml: `<pre><code>${escapeHtml(codeBlock.code)}</code></pre>`,
            index: codeBlock.index,
          })
        } else {
          blocks.push({
            type: 'html',
            html: buildFallbackCodeBlock(codeBlock.lang, codeBlock.code, escapeHtmlAttribute),
          })
        }
      }
    }
    finalizeBlocks(blocks, frontMatterHtml, pathMap, slug)
    return {
      blocks,
      headings,
      hasCodeBlocks: codeBlocks.length > 0,
      html: '',
      mermaidSources: new Map(),
      plantumlSources: new Map(),
      svgSources: new Map(),
    }
  }

  async function render(
    content: string,
    theme: 'github-dark' | 'github-light',
    pathMap: PathMap | null = null,
    slug: string = '',
  ): Promise<MarkdownRenderResult> {
    const { html, headings, codeBlocks, frontMatterHtml, rawSvgChunks } = parseMarkdownPass(content, pathMap, slug)
    const parts = html.split(/<!--CODE_BLOCK_(\d+)-->/)
    let highlightCode: HighlightCodeFn | null = null
    if (codeBlocks.length > 0) {
      try {
        highlightCode = await loadShikiHighlightCode()
      } catch {
        highlightCode = null
      }
    }

    const blockPromises: Array<Promise<MarkdownBlock[]>> = []
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 0) {
        blockPromises.push(Promise.resolve(splitHtmlSegments(parts[i], rawSvgChunks)))
      } else {
        const blockIdx = parseInt(parts[i])
        const codeBlock = codeBlocks[blockIdx]
        if (codeBlock.lang === 'mermaid' || codeBlock.lang === 'plantuml' || codeBlock.lang === 'svg') {
          const highlightLang = codeBlock.lang === 'svg' ? 'xml' : codeBlock.lang === 'mermaid' ? 'mermaid' : 'text'
          const fallbackHtml = `<pre><code>${escapeHtml(codeBlock.code)}</code></pre>`
          blockPromises.push(
            (highlightCode ? highlightCode(codeBlock.code, highlightLang, theme).catch(() => fallbackHtml) : Promise.resolve(fallbackHtml))
              .then((codeViewHtml): MarkdownBlock[] => [{
                type: 'diagram',
                lang: codeBlock.lang as 'mermaid' | 'plantuml' | 'svg',
                code: codeBlock.code,
                codeViewHtml,
                index: codeBlock.index,
              }]),
          )
        } else {
          blockPromises.push(
            (highlightCode
              ? highlightCode(codeBlock.code, codeBlock.lang, theme)
                  .then((highlighted): MarkdownBlock[] => [{
                    type: 'html',
                    html: buildCodeBlockWrapper(codeBlock.lang, codeBlock.code, highlighted, escapeHtmlAttribute),
                  }])
                  .catch((): MarkdownBlock[] => [{
                    type: 'html',
                    html: buildFallbackCodeBlock(codeBlock.lang, codeBlock.code, escapeHtmlAttribute),
                  }])
              : Promise.resolve<MarkdownBlock[]>([{
                  type: 'html',
                  html: buildFallbackCodeBlock(codeBlock.lang, codeBlock.code, escapeHtmlAttribute),
                }])),
          )
        }
      }
    }
    const blocks: MarkdownBlock[] = (await Promise.all(blockPromises)).flat()
    finalizeBlocks(blocks, frontMatterHtml, pathMap, slug)

    return { blocks, headings, html: '', mermaidSources: new Map(), plantumlSources: new Map(), svgSources: new Map() }
  }

  return { render, renderPreview }
}
