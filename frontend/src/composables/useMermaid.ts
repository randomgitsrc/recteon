import { ref } from 'vue'

const MERMAID_TIMEOUT = 5000 // 5 seconds
let lastInitializedTheme: 'dark' | 'light' | null = null
let mermaidPromise: Promise<typeof import('mermaid')['default']> | null = null

function getMermaid(): Promise<typeof import('mermaid')['default']> {
  if (!mermaidPromise) {
    mermaidPromise = import('mermaid')
      .then((mod) => mod.default)
      .catch((err) => {
        mermaidPromise = null
        throw err
      })
  }
  return mermaidPromise
}

export function useMermaid() {
  const isInitialized = ref(false)

  async function init(theme: 'dark' | 'light') {
    const mermaid = await getMermaid()
    if (lastInitializedTheme === theme) {
      isInitialized.value = true
      return
    }
    mermaid.initialize({
      startOnLoad: false,
      theme: 'base',
      themeVariables: theme === 'dark' ? {
        darkMode: true,
        background: '#151C25',
        primaryColor: '#293B4C',
        primaryTextColor: '#E8EDF2',
        primaryBorderColor: '#92C4E1',
        secondaryColor: '#263A3C',
        secondaryTextColor: '#E8EDF2',
        secondaryBorderColor: '#83C8B7',
        tertiaryColor: '#1F2934',
        tertiaryTextColor: '#E8EDF2',
        tertiaryBorderColor: '#8999A9',
        lineColor: '#A2AFBC',
        textColor: '#E8EDF2',
        edgeLabelBackground: '#1F2934',
        clusterBkg: '#19232E',
        clusterBorder: '#8999A9',
      } : {
        darkMode: false,
        background: '#FFFFFF',
        primaryColor: '#E7EDF3',
        primaryTextColor: '#202832',
        primaryBorderColor: '#315D77',
        secondaryColor: '#E8EFEB',
        secondaryTextColor: '#202826',
        secondaryBorderColor: '#176B64',
        tertiaryColor: '#F5F7FA',
        tertiaryTextColor: '#202832',
        tertiaryBorderColor: '#657381',
        lineColor: '#52616E',
        textColor: '#202832',
        edgeLabelBackground: '#FFFFFF',
        clusterBkg: '#F5F7FA',
        clusterBorder: '#657381',
      },
      securityLevel: 'strict',
      fontFamily: 'inherit',
      suppressErrors: true,
    } as any)

    lastInitializedTheme = theme
    isInitialized.value = true
  }

  async function render(id: string, code: string, theme: 'dark' | 'light'): Promise<string> {
    const mermaid = await getMermaid()
    await init(theme)

    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        reject(new Error('Mermaid render timeout'))
      }, MERMAID_TIMEOUT)

      try {
        mermaid.render(`mermaid-${id}`, code).then(({ svg }) => {
          clearTimeout(timeout)
          resolve(svg)
        }).catch((err) => {
          clearTimeout(timeout)
          reject(err)
        })
      } catch (err) {
        clearTimeout(timeout)
        reject(err)
      }
    })
  }

  return { render }
}
