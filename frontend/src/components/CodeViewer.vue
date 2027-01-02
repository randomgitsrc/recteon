<template>
  <div class="code-viewer">
    <!-- Loading -->
    <div v-if="loading" class="code-loading">
      <div v-for="i in 8" :key="i" class="code-skeleton">
        <span class="skeleton-line-number"></span>
        <span class="skeleton-line-content"></span>
      </div>
    </div>

    <!-- Code content -->
    <div
      v-else
      ref="codeBodyRef"
      class="code-body"
      :class="{ 'wrap-enabled': wrap, 'annotatable-lines': annotatable }"
      @click="handleCodeClick"
      v-html="highlightedCode"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, watch, computed, nextTick } from 'vue'
import { useThemeStore } from '@/stores/theme'
import { storeToRefs } from 'pinia'

let shikiHighlightFnPromise: Promise<(code: string, lang: string, theme: 'github-dark' | 'github-light') => Promise<string>> | null = null
function loadShikiHighlight() {
  if (!shikiHighlightFnPromise) {
    shikiHighlightFnPromise = import('@/composables/useShiki')
      .then((mod) => mod.useShiki().highlight)
      .catch((err) => {
        shikiHighlightFnPromise = null
        throw err
      })
  }
  return shikiHighlightFnPromise
}

const props = defineProps<{
  content: string
  filename: string
  language: string | null
  wrap: boolean
  canWrap: boolean
  loading?: boolean
  annotatable?: boolean
  highlightedLines?: { start: number; end: number } | null
}>()

const emit = defineEmits<{
  'toggle-wrap': []
  'select-line-range': [startLine: number, endLine: number]
}>()

const lastClickedLine = ref<number | null>(null)

function applyLineHighlights() {
  if (!codeBodyRef.value) return
  const lineNumbers = codeBodyRef.value.querySelectorAll('.line-number')
  const lines = codeBodyRef.value.querySelectorAll('.line')
  const range = props.highlightedLines
  let firstMatch: Element | null = null
  lines.forEach((line, idx) => {
    const ln = idx + 1
    const active = Boolean(range && ln >= range.start && ln <= range.end)
    line.classList.toggle('line-highlighted', active)
    if (lineNumbers[idx]) {
      lineNumbers[idx].classList.toggle('line-number-highlighted', active)
    }
    if (active && !firstMatch) firstMatch = line
  })
  if (firstMatch && typeof (firstMatch as HTMLElement).scrollIntoView === 'function') {
    ;(firstMatch as HTMLElement).scrollIntoView({ block: 'center', behavior: 'smooth' })
  }
}

function handleCodeClick(ev: MouseEvent) {
  if (!props.annotatable || !codeBodyRef.value) return
  const target = (ev.target as HTMLElement | null)?.closest('.line-number')
  if (!target) return
  const lineNum = Number.parseInt((target.textContent || '').trim(), 10)
  if (!Number.isInteger(lineNum) || lineNum < 1) return
  if (ev.shiftKey && lastClickedLine.value !== null) {
    const start = Math.min(lastClickedLine.value, lineNum)
    const end = Math.max(lastClickedLine.value, lineNum)
    emit('select-line-range', start, end)
  } else {
    lastClickedLine.value = lineNum
    emit('select-line-range', lineNum, lineNum)
  }
}

const themeStore = useThemeStore()
const { theme } = storeToRefs(themeStore)

const highlightedCode = ref('')
const isHighlighting = ref(false)
const codeBodyRef = ref<HTMLElement | null>(null)

const language = computed(() => props.language || 'text')

// Sync line heights between line numbers and code lines
async function syncLineHeights() {
  if (!codeBodyRef.value) return

  await nextTick()

  const lineNumbers = codeBodyRef.value.querySelectorAll('.line-number')
  const lines = codeBodyRef.value.querySelectorAll('.line')

  // Reset all line number heights first
  lineNumbers.forEach((ln) => {
    (ln as HTMLElement).style.height = ''
  })

  // Sync heights when wrap is enabled
  if (props.wrap) {
    lines.forEach((line, index) => {
      const lineNum = lineNumbers[index]
      if (lineNum && line) {
        const lineHeight = line.getBoundingClientRect().height
        ;(lineNum as HTMLElement).style.height = `${lineHeight}px`
      }
    })
  }
}

// Watch for wrap changes to sync heights
watch(() => props.wrap, () => {
  syncLineHeights()
})

// Also sync after highlighting completes
watch(() => highlightedCode.value, async () => {
  await syncLineHeights()
  applyLineHighlights()
})

watch(() => props.highlightedLines, async () => {
  await nextTick()
  applyLineHighlights()
}, { deep: true })

let highlightToken = 0

async function doHighlight() {
  const myToken = ++highlightToken
  if (!props.content) {
    highlightedCode.value = ''
    return
  }

  // Render readable plain code immediately so content never blocks on Shiki/WASM
  highlightedCode.value = `<pre><code>${escapeHtml(props.content)}</code></pre>`
  isHighlighting.value = true
  try {
    const highlight = await loadShikiHighlight()
    const result = await highlight(
      props.content,
      language.value,
      theme.value === 'dark' ? 'github-dark' : 'github-light'
    )
    if (myToken !== highlightToken) return
    highlightedCode.value = result
  } catch (err) {
    if (myToken === highlightToken) {
      console.error('Highlight error:', err)
      highlightedCode.value = `<pre><code>${escapeHtml(props.content)}</code></pre>`
    }
  } finally {
    if (myToken === highlightToken) isHighlighting.value = false
  }
}

function escapeHtml(text: string): string {
  const div = document.createElement('div')
  div.textContent = text
  return div.innerHTML
}

watch(
  () => [props.content, language.value, theme.value],
  () => doHighlight(),
  { immediate: true }
)
</script>

<style scoped>
@import '@/styles/code.css';
.annotatable-lines :deep(.line-number) { cursor: pointer; user-select: none; }
.annotatable-lines :deep(.line-number:hover) { color: var(--c-accent, #2563eb); font-weight: 600; }
:deep(.line-highlighted) { background: rgba(59, 130, 246, 0.14); border-radius: 3px; }
:deep(.line-number-highlighted) { color: var(--c-accent, #2563eb); font-weight: 700; }
</style>
