import { describe, it, expect } from 'vitest'
import { normalizeFileQuery, resolveDefaultFile } from '@/utils/default-file'
import { transformFile } from '@/api/client'
import type { FileResponse } from '@/api/types'
import type { File } from '@/types'

function file(
  id: number,
  filename: string,
  path: string | null = null,
  isPrimary?: boolean,
): File {
  return {
    id,
    path,
    filename,
    language: 'markdown',
    isBinary: false,
    size: 10,
    lineCount: 1,
    ...(isPrimary !== undefined ? { is_primary: isPrimary } : {}),
  }
}

describe('normalizeFileQuery', () => {
  it('default file drops the file key and keeps other params', () => {
    const got = normalizeFileQuery({ share: 'TOK', file: '42' }, 42, 42)
    expect('file' in got).toBe(false)
    expect(got.share).toBe('TOK')
  })

  it('non-default file writes file as a string and keeps share', () => {
    const got = normalizeFileQuery({ share: 'TOK' }, 99, 42)
    expect(got.file).toBe('99')
    expect(got.share).toBe('TOK')
  })

  it('null active file drops the file key', () => {
    const got = normalizeFileQuery({ file: '99' }, null, 42)
    expect('file' in got).toBe(false)
  })

  it('does not mutate the input query', () => {
    const input = { file: '99' }
    normalizeFileQuery(input, null, 42)
    expect(input.file).toBe('99')
  })
})

describe('resolveDefaultFile', () => {
  it('returns null for an empty list', () => {
    expect(resolveDefaultFile([])).toBeNull()
  })

  it('prefers root README over a lexicographically earlier file', () => {
    const got = resolveDefaultFile([file(1, 'AAA.txt'), file(2, 'README.md')])
    expect(got?.id).toBe(2)
  })

  it('ignores a subdirectory README', () => {
    const got = resolveDefaultFile([file(1, 'README.md', 'sub/README.md'), file(2, 'aaa.md')])
    expect(got?.id).toBe(2)
  })

  it('breaks ties on id when sort keys are equal', () => {
    const got = resolveDefaultFile([file(7, 'dup.md'), file(3, 'dup.md')])
    expect(got?.id).toBe(3)
  })

  // contract: G3-C4
  it('prefers persisted is_primary=true ahead of root README.md and index.md', () => {
    const got = resolveDefaultFile([
      file(1, 'README.md', 'README.md', false),
      file(2, 'index.md', 'index.md', false),
      file(3, 'guide.md', 'docs/guide.md', true),
    ])
    expect(got?.id).toBe(3)
  })

  // contract: G3-C4
  it('preserves README.md > index.md > first-file fallback when no file is primary', () => {
    const withReadme = resolveDefaultFile([
      file(1, 'aaa.md', 'aaa.md', false),
      file(2, 'index.md', 'index.md', false),
      file(3, 'README.md', 'README.md', false),
    ])
    expect(withReadme?.id).toBe(3)

    const withIndex = resolveDefaultFile([
      file(1, 'aaa.md', 'aaa.md', false),
      file(2, 'index.md', 'index.md', false),
    ])
    expect(withIndex?.id).toBe(2)

    const withIndexHtml = resolveDefaultFile([
      file(1, 'metrics.json', 'data/metrics.json'),
      file(2, 'index.html', 'index.html'),
      file(3, 'detail.html', 'detail.html'),
    ])
    expect(withIndexHtml?.id).toBe(2)

    const fallbackFirst = resolveDefaultFile([
      file(1, 'zzz.md', 'zzz.md', false),
      file(2, 'aaa.md', 'aaa.md', false),
    ])
    expect(fallbackFirst?.id).toBe(2)
  })

  // contract: G3-C4
  it('preserves is_primary end-to-end from API FileResponse through transformFile to resolveDefaultFile', () => {
    const apiFiles: FileResponse[] = [
      {
        id: 1,
        path: 'README.md',
        filename: 'README.md',
        language: 'markdown',
        is_binary: false,
        size: 10,
        line_count: 1,
        is_primary: false,
      },
      {
        id: 2,
        path: 'docs/guide.md',
        filename: 'guide.md',
        language: 'markdown',
        is_binary: false,
        size: 20,
        line_count: 2,
        is_primary: true,
      },
      {
        id: 3,
        path: 'notes.txt',
        filename: 'notes.txt',
        language: 'text',
        is_binary: false,
        size: 5,
        line_count: 1,
      },
    ]

    const mapped = apiFiles.map(transformFile)
    expect(mapped[0].is_primary).toBe(false)
    expect(mapped[0].isPrimary).toBe(false)
    expect(mapped[1].is_primary).toBe(true)
    expect(mapped[1].isPrimary).toBe(true)
    expect(mapped[2].is_primary).toBe(false)
    expect(mapped[2].isPrimary).toBe(false)

    const resolved = resolveDefaultFile(mapped)
    expect(resolved?.id).toBe(2)
  })
})
