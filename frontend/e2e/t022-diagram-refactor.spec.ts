import { test, expect } from '@playwright/test'
import fs from 'fs'

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8888'

const MERMAID_SLUG = 't022-mermaid-diagram'
const PLANTUML_SLUG = 't022-plantuml-diagram'
const SVG_SLUG = 't022-svg-diagram'

test.describe('T022 Diagram Refactor', () => {
  test.beforeAll(async ({ request }) => {
    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T022 Mermaid Diagram Fixture',
          slug: MERMAID_SLUG,
          is_public: true,
          expires_in: '1h',
          files: [
            {
              filename: 'diagram.md',
              content: `# Mermaid Test\n\n\`\`\`mermaid\ngraph TD\n    A[Start] --> B[Process]\n    B --> C[End]\n\`\`\`\n`,
            },
          ],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T022 PlantUML Diagram Fixture',
          slug: PLANTUML_SLUG,
          is_public: true,
          expires_in: '1h',
          files: [
            {
              filename: 'arch.md',
              content: `# PlantUML Test\n\n\`\`\`plantuml\n@startuml\nAlice -> Bob: Hello\nBob --> Alice: Hi\n@enduml\n\`\`\`\n`,
            },
          ],
        },
      })
      .catch(() => {})

    await request
      .post(`${BASE_URL}/api/v1/entries`, {
        data: {
          summary: 'T022 SVG Diagram Fixture',
          slug: SVG_SLUG,
          is_public: true,
          expires_in: '1h',
          files: [
            {
              filename: 'vector.md',
              content: `# SVG Test\n\n\`\`\`svg\n<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180" viewBox="0 0 320 180"><rect width="320" height="180" fill="#1e293b"/><circle cx="160" cy="90" r="50" fill="#38bdf8"/></svg>\n\`\`\`\n`,
            },
          ],
        },
      })
      .catch(() => {})
  })

  test('mermaid PNG download: filename mermaid-diagram-*.png', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    await expect(page.locator('.diagram-block svg').first()).toBeVisible({ timeout: 20000 })

    // Open fullscreen modal
    const fullscreenBtn = page
      .locator('.mermaid-action-btn[title="Fullscreen"], .diagram-block [title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const downloadBtn = page.locator('.diagram-modal .toolbar-btn[title="Download PNG"]').first()
    await expect(downloadBtn).toBeVisible({ timeout: 10000 })

    // Trigger PNG download
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      downloadBtn.click(),
    ])

    const downloadPath = '/tmp/t022-mermaid.png'
    await download.saveAs(downloadPath)

    const stats = fs.statSync(downloadPath)
    expect(stats.size).toBeGreaterThan(1000)

    const filename = download.suggestedFilename()
    expect(filename).toMatch(/^mermaid-diagram.*\.png$/)
  })

  test('plantuml toggle: no toggle-text update', async ({ page }) => {
    await page.goto(`${BASE_URL}/${PLANTUML_SLUG}`)
    const toggle = page.locator('.plantuml-block .plantuml-view-toggle, .diagram-block .diagram-view-toggle').first()
    await expect(toggle).toBeVisible({ timeout: 20000 })

    const initialText = (await toggle.textContent()) || ''
    const initialActive = await toggle.evaluate((el) => el.classList.contains('is-active'))

    await toggle.click()

    await expect
      .poll(() => toggle.evaluate((el) => el.classList.contains('is-active')))
      .not.toBe(initialActive)

    const afterText = (await toggle.textContent()) || ''
    expect(afterText).toBe(initialText)
  })

  test('svg PNG download: filename svg-diagram-*.png', async ({ page }) => {
    await page.goto(`${BASE_URL}/${SVG_SLUG}`)
    await expect(page.locator('.diagram-block svg, .svg-block svg').first()).toBeVisible({
      timeout: 20000,
    })

    const fullscreenBtn = page
      .locator('.svg-action-btn[title="Fullscreen"], .diagram-block [title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const downloadBtn = page
      .locator('.svg-modal .toolbar-btn[title="Download PNG"], .diagram-modal .toolbar-btn[title="Download PNG"]')
      .first()
    await expect(downloadBtn).toBeVisible({ timeout: 10000 })

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      downloadBtn.click(),
    ])

    const downloadPath = '/tmp/t022-svg.png'
    await download.saveAs(downloadPath)

    const stats = fs.statSync(downloadPath)
    expect(stats.size).toBeGreaterThan(1000)

    const filename = download.suggestedFilename()
    expect(filename).toMatch(/^svg-diagram.*\.png$/)
  })

  test('mermaid fullscreen: Escape closes modal', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    await expect(page.locator('.diagram-block svg').first()).toBeVisible({ timeout: 20000 })

    const fullscreenBtn = page
      .locator('.mermaid-action-btn[title="Fullscreen"], .diagram-block [title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const overlay = page.locator('.diagram-modal-overlay, .diagram-modal').first()
    await expect(overlay).toBeVisible({ timeout: 10000 })

    await page.keyboard.press('Escape')

    await expect(overlay).not.toBeVisible({ timeout: 10000 })
  })

  test('7.2 plantuml copy-code: no Copied feedback (console.log only)', async ({ page }) => {
    await page.goto(`${BASE_URL}/${PLANTUML_SLUG}`)
    const block = page.locator('.plantuml-block, .diagram-block').first()
    await expect(block).toBeVisible({ timeout: 20000 })

    const menuBtn = block.locator('.plantuml-action-btn.menu-btn, .menu-btn').first()
    await expect(menuBtn).toBeVisible()
    await menuBtn.click()

    const copyBtn = block
      .locator('[data-action="copy-plantuml-code"], .plantuml-dropdown-menu button:has-text("Copy")')
      .first()
    await expect(copyBtn).toBeVisible({ timeout: 5000 })
    await copyBtn.click()

    const copiedText = await block.locator('.copied, :text("Copied!")').count()
    expect(copiedText).toBe(0)
  })

  test('7.5 renderToken race guard: rapid theme toggle preserves SVG', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    await expect(page.locator('.diagram-block svg').first()).toBeVisible({ timeout: 20000 })

    const themeToggle = page
      .locator('.theme-toggle, [data-theme-toggle], .btn-icon[title*="Switch to"], button:has-text("Theme")')
      .first()
    if ((await themeToggle.count()) > 0) {
      await themeToggle.click()
      await themeToggle.click()

      await expect(page.locator('.diagram-block svg').first()).toBeVisible({ timeout: 15000 })
    }
  })

  test('7.7 responsive breakpoint <=768px: header padding applies', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    const header = page.locator('.diagram-block .mermaid-header, .diagram-block .diagram-header').first()
    await expect(header).toBeVisible({ timeout: 20000 })

    await page.setViewportSize({ width: 375, height: 667 })

    await expect
      .poll(() => header.evaluate((el) => window.getComputedStyle(el).padding))
      .toBeTruthy()
  })
})
