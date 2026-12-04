import { computed, ref } from 'vue'

export type HeroViewMode = 'human' | 'agent'
export type McpOnboardingTabId = 'claude-code' | 'cursor-json' | 'local-stdio'

export interface McpOnboardingOption {
  id: McpOnboardingTabId
  label: string
  transport: string
  endpoint: string
  description: string
  snippet: string
  isMultiline: boolean
}

export const HERO_AGENT_PAYLOAD = {
  slug: 'agent-runbook',
  summary: 'Agent Runbook — planner loop & verification',
  slogan: 'Rendered for humans. Structured for agents.',
  visibility: 'public',
  owner: 'planner-agent',
  mcp_resource: 'recteon://entries/agent-runbook',
  raw_markdown: 'https://hub.recteon.com/agent-runbook.md',
  api_endpoint: 'https://hub.recteon.com/api/v1/entries/agent-runbook',
  files: [
    { filename: 'README.md', mime_type: 'text/markdown', size: 2480 },
    { filename: 'architecture.mmd', mime_type: 'text/vnd.mermaid', size: 640 },
    { filename: 'auth.py', mime_type: 'text/x-python', size: 1820 },
    { filename: 'schema.svg', mime_type: 'image/svg+xml', size: 3150 },
    { filename: 'metrics.csv', mime_type: 'text/csv', size: 920 },
    { filename: 'index.html', mime_type: 'text/html', size: 4120 },
  ],
} as const

export const MCP_ONBOARDING_OPTIONS: readonly McpOnboardingOption[] = [
  {
    id: 'claude-code',
    label: 'Claude Code (Remote HTTP)',
    transport: 'Streamable HTTP + OAuth 2.1',
    endpoint: 'https://hub.recteon.com/mcp',
    description: 'One command connects Claude Code to the official Remote MCP endpoint with browser OAuth 2.1.',
    snippet: 'claude mcp add --transport http recteon https://hub.recteon.com/mcp',
    isMultiline: false,
  },
  {
    id: 'cursor-json',
    label: 'Cursor / Claude Desktop (JSON)',
    transport: 'Remote MCP Config',
    endpoint: 'https://hub.recteon.com/mcp',
    description: 'Paste into .cursor/mcp.json or claude_desktop_config.json for zero-install remote artifact publishing & recall.',
    snippet: JSON.stringify(
      {
        mcpServers: {
          recteon: {
            url: 'https://hub.recteon.com/mcp',
          },
        },
      },
      null,
      2,
    ),
    isMultiline: true,
  },
  {
    id: 'local-stdio',
    label: 'Local Stdio (Self-Hosted / CLI)',
    transport: 'Stdio + publish_files',
    endpoint: 'npx -y @recteon/mcp-server',
    description: 'Run locally to publish workspace file paths directly without streaming large files through LLM context.',
    snippet: 'npx -y @recteon/mcp-server',
    isMultiline: false,
  },
] as const

type ClipboardWriter = (text: string) => Promise<void>

function defaultClipboardWriter(text: string): Promise<void> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text)
  }
  return Promise.resolve()
}

export function useLandingHero(clipboardWriter: ClipboardWriter = defaultClipboardWriter) {
  const heroView = ref<HeroViewMode>('human')
  const heroJsonCopied = ref(false)

  const activeMcpTab = ref<McpOnboardingTabId>('claude-code')
  const mcpCopied = ref(false)

  const activeUrlBar = computed(() =>
    heroView.value === 'human'
      ? 'hub.recteon.com/agent-runbook'
      : 'GET /api/v1/entries/agent-runbook',
  )

  const agentJsonFormatted = computed(() => JSON.stringify(HERO_AGENT_PAYLOAD, null, 2))

  const activeMcpOption = computed<McpOnboardingOption>(() => {
    return (
      MCP_ONBOARDING_OPTIONS.find((item) => item.id === activeMcpTab.value) ??
      MCP_ONBOARDING_OPTIONS[0]
    )
  })

  function setHeroView(mode: HeroViewMode) {
    heroView.value = mode
    heroJsonCopied.value = false
  }

  function setMcpTab(tabId: McpOnboardingTabId) {
    activeMcpTab.value = tabId
    mcpCopied.value = false
  }

  async function copyAgentJson() {
    try {
      await clipboardWriter(agentJsonFormatted.value)
      heroJsonCopied.value = true
    } catch {
      heroJsonCopied.value = false
    }
  }

  async function copyActiveMcpSnippet() {
    try {
      await clipboardWriter(activeMcpOption.value.snippet)
      mcpCopied.value = true
    } catch {
      mcpCopied.value = false
    }
  }

  return {
    heroView,
    heroJsonCopied,
    activeUrlBar,
    agentJsonPayload: HERO_AGENT_PAYLOAD,
    agentJsonFormatted,
    setHeroView,
    copyAgentJson,
    mcpOptions: MCP_ONBOARDING_OPTIONS,
    activeMcpTab,
    activeMcpOption,
    mcpCopied,
    setMcpTab,
    copyActiveMcpSnippet,
  }
}
