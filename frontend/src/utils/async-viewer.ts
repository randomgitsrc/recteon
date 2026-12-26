import { defineAsyncComponent, defineComponent, h } from 'vue'
import type { AsyncComponentLoader, Component } from 'vue'

export const AsyncViewerLoading = defineComponent({
  name: 'AsyncViewerLoading',
  setup() {
    return () =>
      h('div', { class: 'loading-state', 'data-testid': 'viewer-loading' }, [
        h('div', { class: 'skeleton-content' }, [
          h('div', { class: 'skeleton-bar skeleton-content-block' }),
        ]),
      ])
  },
})

export const AsyncViewerError = defineComponent({
  name: 'AsyncViewerError',
  setup() {
    return () =>
      h('div', { class: 'error-state', role: 'alert', 'data-testid': 'viewer-load-error' }, [
        h('p', '内容渲染组件加载失败，请检查网络后重试。'),
        h(
          'button',
          {
            type: 'button',
            class: 'btn btn-primary',
            style: 'margin-top: 12px',
            onClick: () => window.location.reload(),
          },
          '重新加载',
        ),
      ])
  },
})

export function createResilientViewer(loader: AsyncComponentLoader<Component>) {
  return defineAsyncComponent({
    loader,
    loadingComponent: AsyncViewerLoading,
    errorComponent: AsyncViewerError,
    delay: 150,
    timeout: 20000,
    onError(_error, retry, fail, attempts) {
      if (attempts <= 2) {
        setTimeout(() => retry(), 400 * attempts)
      } else {
        fail()
      }
    },
  })
}

export const AsyncCodeViewer = createResilientViewer(() => import('@/components/CodeViewer.vue'))
export const AsyncMarkdownViewer = createResilientViewer(() => import('@/components/MarkdownViewer.vue'))
export const AsyncHtmlViewer = createResilientViewer(() => import('@/components/HtmlViewer.vue'))
export const AsyncImageViewer = createResilientViewer(() => import('@/components/ImageViewer.vue'))
export const AsyncBinaryFileCard = createResilientViewer(() => import('@/components/BinaryFileCard.vue'))
export const AsyncTableView = createResilientViewer(() => import('@/components/TableView.vue'))
export const AsyncTreeView = createResilientViewer(() => import('@/components/TreeView.vue'))
