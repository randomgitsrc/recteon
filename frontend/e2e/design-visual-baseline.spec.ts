import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'

test('capture real Recteon product surfaces', async ({ page, browser }) => {
  const origin = new URL(process.env.BASE_URL || 'http://127.0.0.1:8888')
  expect(origin.hostname).toBe('127.0.0.1')
  expect(origin.port).not.toBe('8080')
  const out = resolve('design-captures')
  mkdirSync(out, { recursive: true })
  async function capture(name: string) {
    await page.evaluate(() => document.fonts.ready)
    await expect(page.locator('#app > *').first()).toBeVisible()
    await expect.poll(() => page.locator('#app').innerText()).not.toBe('')
    await page.waitForTimeout(350)
    await page.screenshot({ path: resolve(out, name + '.png'), animations: 'disabled' })
  }
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.goto('/')
  await expect(page.locator('nav .brand').first()).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Digital work, ready to explore.' })).toBeVisible()
  await expect(page.getByTestId('instance-identity')).toHaveText('Self-hosted instance')
  await expect(page.getByTestId('instance-address')).toHaveText(origin.origin)
  await expect(page.locator('.instance-badge')).toHaveCount(0)
  await capture('01-landing')
  await page.locator('.theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await capture('01b-landing-dark')
  await page.locator('.theme-toggle').click()
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.locator('.login-dialog')).toBeVisible()
  await capture('01c-login')
  await page.keyboard.press('Escape')
  await expect(page.locator('.login-dialog')).not.toBeVisible()
  await page.locator('.instance-demo summary').click()
  await page.getByTestId('hero-tab-agent').click()
  await expect(page.getByTestId('hero-agent-json')).toBeVisible()
  await page.getByTestId('hero-tab-human').click()
  await expect(page.getByTestId('copy-mcp-config')).toBeDisabled()
  await page.locator('#instance-mcp-url').fill('http://127.0.0.1:33333/mcp')
  await expect(page.locator('.mcp-snippet-code')).toContainText('http://127.0.0.1:33333/mcp')
  await expect(page.locator('.mcp-snippet-code')).not.toContainText('hub.recteon.com')
  await expect(page.getByTestId('copy-mcp-config')).toBeEnabled()
  await page.getByTestId('mcp-tab-cursor-json').click()
  await expect(page.locator('.mcp-snippet-code')).toContainText('YOUR_INSTANCE_API_KEY')
  await page.locator('#instance-mcp-auth').selectOption('oauth')
  await expect(page.locator('.mcp-snippet-code')).not.toContainText('YOUR_INSTANCE_API_KEY')
  await page.getByTestId('mcp-tab-local-stdio').click()
  await expect(page.locator('.mcp-snippet-code')).toContainText('npx')
  const username = 'design_audit_' + Date.now()
  const registration = await page.request.post('/api/v1/auth/register', { data: { username, password: 'design-audit-12345' } })
  expect(registration.status()).toBe(201)
  const fixtures = [
    { slug: 'design-review', summary: '系统架构与部署评审 / Architecture review', files: [
      { filename: 'README.md', content: '# 系统架构评审\n\n本次评审覆盖服务边界、数据可靠性与部署。\n\n## Overview\n\nA mixed-language report with code, diagrams and linked files.\n\n| Component | Status |\n| --- | --- |\n| API | Ready |\n| Storage | Verified |\n\n## Architecture\n\n```mermaid\ngraph LR\n A[Client] --> B[API]\n B --> C[(Storage)]\n```\n\n## Deployment\n\nSee [configuration](config.json).' },
      { filename: 'config.json', content: JSON.stringify({ server: { host: '127.0.0.1', port: 8080 }, features: ['publish', 'share', 'read'] }, null, 2) },
      { filename: 'metrics.csv', content: 'service,p95_ms,requests\napi,32,1400\nstorage,18,900\nrenderer,85,650' },
      { filename: 'main.py', content: 'def publish(files):\n    return {"files": len(files), "status": "ready"}\n' },
      { filename: 'demo.html', content: '<!doctype html><html><body><h1>Interactive artifact</h1><button onclick="this.textContent=\'Done\'">Try it</button></body></html>' }
    ] },
    { slug: 'design-code', summary: 'Python publishing example', files: [{ filename: 'publish.py', content: 'def publish(files):\n    return {"status": "ready", "files": files}\n' }] },
    { slug: 'design-data', summary: '服务性能指标', files: [{ filename: 'metrics.csv', content: 'service,p95_ms,requests\napi,32,1400\nrenderer,85,650' }] },
    { slug: 'design-tree', summary: 'Runtime configuration', files: [{ filename: 'config.json', content: '{"server":{"port":8080},"features":["share","publish"]}' }] },
    { slug: 'design-html', summary: 'Interactive artifact', files: [{ filename: 'demo.html', content: '<!doctype html><html><body><h1>Interactive artifact</h1><button>Inspect</button></body></html>' }] }
  ]
  for (const fixture of fixtures) {
    const response = await page.request.post('/api/v1/entries', { data: { ...fixture, is_public: true, expires_in: '1h', tags: ['design', 'audit'] } })
    expect(response.status(), fixture.slug).toBe(201)
  }
  await page.goto('/explore')
  await expect(page.locator('.user-menu-trigger')).toBeVisible()
  await expect(page.getByText(fixtures[0].summary, { exact: true }).first()).toBeVisible()
  await capture('02-explore')
  await page.goto('/design-review')
  await expect(page.locator('.markdown-viewer')).toBeVisible()
  if (!(await page.locator('.file-sidebar').isVisible())) await page.getByRole('button', { name: 'Toggle file tree' }).click()
  if (!(await page.locator('.toc-sidebar').isVisible())) await page.getByRole('button', { name: 'Table of Contents' }).click()
  await expect(page.locator('.file-sidebar')).toBeVisible()
  await expect(page.locator('.toc-sidebar')).toBeVisible()
  await expect(page.locator('.diagram-svg-container svg').first()).toBeVisible()
  await expect(page.locator('.diagram-svg-container svg g.node rect').first()).toHaveCSS('fill', 'rgb(231, 237, 243)')
  await capture('03-reader')
  for (const [slug, name, selector] of [
    ['design-code', '04-code', '.code-body'],
    ['design-data', '05-table', 'table'],
    ['design-tree', '06-tree', '.content-area'],
    ['design-html', '07-html', 'iframe']
  ]) {
    await page.goto('/' + slug)
    await expect(page.locator(selector).first()).toBeVisible()
    await capture(name)
  }
  await page.goto('/design-review/f')
  await expect(page.locator('.markdown-viewer')).toBeVisible()
  await capture('08-fullscreen')
  await page.goto('/publish')
  await expect(page.getByTestId('publish-submit')).toBeVisible()
  await capture('09-publish')
  await page.goto('/settings')
  await expect(page.getByTestId('settings-page')).toBeVisible()
  await expect(page.getByTestId('tab-profile')).toBeVisible()
  await capture('10-settings')
  await page.goto('/teams')
  await expect(page.getByTestId('teams-page')).toBeVisible()
  await expect(page.locator('.teams-title')).toBeVisible()
  await capture('11-teams')
  await page.goto('/stars')
  await expect(page.getByTestId('stars-page')).toBeVisible()
  await capture('11b-stars')
  await page.goto('/design-review')
  await expect(page.locator('.markdown-viewer')).toBeVisible()
  await page.locator('.theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await expect.poll(() => page.evaluate(() => localStorage.getItem('recteon-theme'))).toBe('dark')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await expect(page.locator('.diagram-svg-container svg').first()).toBeVisible()
  await expect(page.locator('.diagram-svg-container svg g.node rect').first()).toHaveCSS('fill', 'rgb(41, 59, 76)')
  await capture('12-dark-reader')
  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1 })
  const mp = await mobile.newPage()
  await mp.goto(origin.href + 'design-review')
  await expect(mp.locator('.markdown-viewer')).toBeVisible()
  await expect(mp.locator('.diagram-svg-container svg').first()).toBeVisible()
  await mp.evaluate(() => document.fonts.ready)
  await mp.waitForTimeout(350)
  await mp.screenshot({ path: resolve(out, '13-mobile-reader.png'), animations: 'disabled' })
  await mp.locator('.diagram-svg-container svg').first().scrollIntoViewIfNeeded()
  await mp.screenshot({ path: resolve(out, '14-mobile-diagram.png'), animations: 'disabled' })
  await mp.goto(origin.href)
  await expect(mp.locator('nav .brand')).toBeVisible()
  await mp.waitForTimeout(350)
  await mp.screenshot({ path: resolve(out, '15-mobile-landing.png'), animations: 'disabled' })
  await mobile.close()
})
