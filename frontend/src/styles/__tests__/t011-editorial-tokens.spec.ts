// @vitest-environment node
import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

const repoFrontendRoot = path.resolve(__dirname, '../../..')
const variablesCss = fs.readFileSync(path.join(repoFrontendRoot, 'src/styles/variables.css'), 'utf-8')
const baseCss = fs.readFileSync(path.join(repoFrontendRoot, 'src/styles/base.css'), 'utf-8')
const indexHtml = fs.readFileSync(path.join(repoFrontendRoot, 'index.html'), 'utf-8')

describe('T011 Open Editorial Design Tokens & Geometric SVG Logo', () => {
  it('BDD-1: variables.css defines Open Editorial palette (#F5F7FA light, #151C25 dark, #315D77 accent)', () => {
    const darkBlock = variablesCss.match(/\[data-theme="dark"\]\s*\{[\s\S]*?\}/)?.[0] || ''
    const lightBlock = variablesCss.match(/\[data-theme="light"\]\s*\{[\s\S]*?\}/)?.[0] || ''

    expect(darkBlock.toUpperCase()).toContain('--C-BG: #151C25')
    expect(darkBlock.toUpperCase()).toContain('--C-ACCENT: #92C4E1')
    expect(lightBlock.toUpperCase()).toContain('--C-BG: #F5F7FA')
    expect(lightBlock.toUpperCase()).toContain('--C-ACCENT: #315D77')
  })

  it('BDD-2: typography tokens define Inter UI font stack and JetBrains Mono monospace stack', () => {
    expect(variablesCss).toContain('--font-sans:')
    expect(variablesCss).toContain('Inter')
    expect(variablesCss).toContain('--font-mono:')
    expect(variablesCss).toContain('JetBrains Mono')
    expect(baseCss).toContain('Inter')
  })

  it('BDD-3: public/logo.svg exists with geometric dual-plane Recteon mark and index.html links it as favicon', () => {
    const logoSvgPath = path.join(repoFrontendRoot, 'public/logo.svg')
    expect(fs.existsSync(logoSvgPath)).toBe(true)
    const logoSvg = fs.readFileSync(logoSvgPath, 'utf-8')
    expect(logoSvg).toContain('<svg')
    expect(logoSvg.toUpperCase()).toContain('#315D77')
    expect(indexHtml).toContain('/logo.svg')
  })

  it('BDD-4: all header & landing views use the new geometric Recteon R/dual-plane SVG mark (no legacy P path)', () => {
    const filesToCheck = [
      'src/components/EntryDetailHeader.vue',
      'src/views/LandingView.vue',
      'src/views/EntryListView.vue',
      'src/views/PublishView.vue',
      'src/views/SettingsView.vue',
      'src/views/StarManageView.vue',
      'src/views/TeamsView.vue',
      'src/views/ApiKeyListView.vue',
    ]

    for (const rel of filesToCheck) {
      const content = fs.readFileSync(path.join(repoFrontendRoot, rel), 'utf-8')
      // Legacy PeekView "P" stem path must be completely replaced
      expect(content, `${rel} still contains legacy P logo path`).not.toContain('M12 23.5V9.5h5.4a4.6 4.6 0 0 1 0 9.2H12')
      // Must include the new geometric Recteon R / dual-plane mark
      expect(content, `${rel} missing canonical symbol`).toContain('<BrandSymbol')
    }
  })
})
