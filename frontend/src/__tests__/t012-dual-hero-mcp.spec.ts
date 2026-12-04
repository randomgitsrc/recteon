// @vitest-environment node
import { describe, it, expect, vi } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { useLandingHero } from '@/composables/useLandingHero'

const repoFrontendRoot = path.resolve(__dirname, '../..')
const landingViewPath = path.join(repoFrontendRoot, 'src/views/LandingView.vue')

describe('T012: Dual-View Hero (Human / Agent JSON local toggle) & Remote MCP One-Click Onboarding', () => {
  it('BDD-1: LandingView.vue includes core slogan "Rendered for humans. Structured for agents." and preserves "Browse public" on all a.btn-primary links', () => {
    const sfc = fs.readFileSync(landingViewPath, 'utf-8')
    expect(sfc).toContain('Rendered for humans. Structured for agents.')
    expect(sfc).toContain('data-testid="hero-tab-human"')
    expect(sfc).toContain('data-testid="hero-tab-agent"')
    expect(sfc).toContain('data-testid="hero-human-view"')
    expect(sfc).toContain('data-testid="hero-agent-json"')
    expect(sfc).toContain('data-testid="remote-mcp-guide"')
    expect(sfc).toContain('data-testid="copy-mcp-config"')

    // Ensure no router-link or <a> with btn-primary uses text other than "Browse public"
    const primaryLinkMatches = [
      ...sfc.matchAll(/<(?:router-link|a)\b[^>]*class="[^"]*btn-primary[^"]*"[^>]*>([\s\S]*?)<\/(?:router-link|a)>/g),
    ]
    expect(primaryLinkMatches.length).toBeGreaterThanOrEqual(2)
    for (const match of primaryLinkMatches) {
      expect(match[1].trim()).toBe('Browse public')
    }
  })

  it('BDD-2: useLandingHero toggles locally between Human View and structured Agent JSON without network calls', () => {
    const hero = useLandingHero()

    // Default state is 'human'
    expect(hero.heroView.value).toBe('human')
    expect(hero.activeUrlBar.value).toBe('hub.recteon.com/agent-runbook')

    // Switch locally to 'agent'
    hero.setHeroView('agent')
    expect(hero.heroView.value).toBe('agent')
    expect(hero.activeUrlBar.value).toBe('GET /api/v1/entries/agent-runbook')

    // Structured JSON payload is valid JSON and mirrors the 6 files in the Human View
    const parsed = JSON.parse(hero.agentJsonFormatted.value)
    expect(parsed.slug).toBe('agent-runbook')
    expect(parsed.slogan).toBe('Rendered for humans. Structured for agents.')
    expect(parsed.mcp_resource).toBe('recteon://entries/agent-runbook')
    expect(parsed.raw_markdown).toBe('https://hub.recteon.com/agent-runbook.md')
    expect(Array.isArray(parsed.files)).toBe(true)
    expect(parsed.files.map((f: { filename: string }) => f.filename)).toEqual([
      'README.md',
      'architecture.mmd',
      'auth.py',
      'schema.svg',
      'metrics.csv',
      'index.html',
    ])

    // Switch back to 'human'
    hero.setHeroView('human')
    expect(hero.heroView.value).toBe('human')
  })

  it('BDD-3: Remote MCP one-click onboarding switches across Claude Code, Cursor/Desktop JSON, and Local Stdio with clipboard copy feedback', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    const hero = useLandingHero(writeText)

    // Default MCP onboarding tab is remote Claude Code HTTP MCP
    expect(hero.activeMcpTab.value).toBe('claude-code')
    expect(hero.activeMcpOption.value.snippet).toContain('claude mcp add --transport http recteon https://hub.recteon.com/mcp')

    // Switch to Cursor / Claude Desktop mcpServers JSON
    hero.setMcpTab('cursor-json')
    expect(hero.activeMcpTab.value).toBe('cursor-json')
    const mcpJson = JSON.parse(hero.activeMcpOption.value.snippet)
    expect(mcpJson.mcpServers.recteon.url).toBe('https://hub.recteon.com/mcp')

    // Copy active MCP config
    await hero.copyActiveMcpSnippet()
    expect(writeText).toHaveBeenCalledWith(hero.activeMcpOption.value.snippet)
    expect(hero.mcpCopied.value).toBe(true)

    // Switch to local stdio option
    hero.setMcpTab('local-stdio')
    expect(hero.activeMcpTab.value).toBe('local-stdio')
    expect(hero.activeMcpOption.value.snippet).toContain('@recteon/mcp-server')
    expect(hero.mcpCopied.value).toBe(false)
  })
})
