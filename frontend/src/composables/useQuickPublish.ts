import type { PublishFileDraft } from '@/types'

export interface QuickPublishPreset {
  id: string
  label: string
  filename: string
  placeholder: string
}

export const QUICK_PUBLISH_PRESETS: readonly QuickPublishPreset[] = [
  {
    id: 'markdown',
    label: 'Markdown',
    filename: 'note.md',
    placeholder: '# Title\n\nPaste Markdown, Mermaid diagrams, or Agent runbooks here...',
  },
  {
    id: 'python',
    label: 'Python',
    filename: 'snippet.py',
    placeholder: 'def main() -> None:\n    print("Hello Recteon")\n',
  },
  {
    id: 'json',
    label: 'JSON',
    filename: 'data.json',
    placeholder: '{\n  "status": "ok"\n}\n',
  },
  {
    id: 'html',
    label: 'HTML',
    filename: 'index.html',
    placeholder: '<!doctype html>\n<html>\n  <body><h1>Hello Recteon</h1></body>\n</html>\n',
  },
  {
    id: 'text',
    label: 'Plain Text',
    filename: 'notes.txt',
    placeholder: 'Paste logs, notes, or structured text here...',
  },
] as const

export interface QuickPasteDraftResult {
  draft: PublishFileDraft | null
  error: string
}

function generateDraftId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `quick-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export function createQuickPasteDraft(rawPath: string, content: string): QuickPasteDraftResult {
  const normalizedPath = (rawPath ?? '').trim() || 'note.md'
  if (normalizedPath.startsWith('/')) {
    return { draft: null, error: '相对路径不能以 / 开头' }
  }
  if (normalizedPath.split('/').some((seg) => seg === '..')) {
    return { draft: null, error: '相对路径不能包含 .. 段' }
  }
  if (!content || !content.trim()) {
    return { draft: null, error: '请输入或粘贴要发布的内容' }
  }

  const leaf = normalizedPath.split('/').pop()?.trim() || 'note.md'
  const bytes = new TextEncoder().encode(content)
  const fileObj =
    typeof File !== 'undefined'
      ? new File([bytes], leaf, { type: 'text/plain;charset=utf-8' })
      : ({ name: leaf, size: bytes.byteLength } as unknown as globalThis.File)

  return {
    draft: {
      fileId: generateDraftId(),
      file: fileObj,
      filename: leaf,
      size: bytes.byteLength,
      isBinary: false,
      path: normalizedPath,
      encoded: content,
    },
    error: '',
  }
}
