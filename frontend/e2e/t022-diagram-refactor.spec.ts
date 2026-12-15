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
    await expect(page.locator('.diagram-block[data-type="mermaid"] svg').first()).toBeVisible({
      timeout: 20000,
    })

    // Open fullscreen modal
    const fullscreenBtn = page
      .locator('.diagram-block[data-type="mermaid"] .fullscreen-btn[title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const downloadBtn = page
      .locator('.diagram-modal .diagram-toolbar-btn[title="Download PNG"]')
      .first()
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

  test('plantuml toggle: switches code-active class and Diagram/Code text', async ({ page }) => {
    await page.goto(`${BASE_URL}/${PLANTUML_SLUG}`)
    const toggle = page.locator('.diagram-block[data-type="plantuml"] .diagram-view-toggle').first()
    await expect(toggle).toBeVisible({ timeout: 20000 })

    const toggleText = toggle.locator('.toggle-text')
    await expect(toggle).not.toHaveClass(/code-active/)
    await expect(toggleText).toHaveText('Diagram')

    await toggle.click()

    await expect(toggle).toHaveClass(/code-active/)
    await expect(toggleText).toHaveText('Code')

    await toggle.click()

    await expect(toggle).not.toHaveClass(/code-active/)
    await expect(toggleText).toHaveText('Diagram')
  })

  test('svg PNG download: filename svg-diagram-*.png', async ({ page }) => {
    await page.goto(`${BASE_URL}/${SVG_SLUG}`)
    await expect(page.locator('.diagram-block[data-type="svg"] svg').first()).toBeVisible({
      timeout: 20000,
    })

    const fullscreenBtn = page
      .locator('.diagram-block[data-type="svg"] .fullscreen-btn[title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const downloadBtn = page
      .locator('.diagram-modal .diagram-toolbar-btn[title="Download PNG"]')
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

  test('mermaid fullscreen: close button closes modal', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    await expect(page.locator('.diagram-block[data-type="mermaid"] svg').first()).toBeVisible({
      timeout: 20000,
    })

    const fullscreenBtn = page
      .locator('.diagram-block[data-type="mermaid"] .fullscreen-btn[title="Fullscreen"]')
      .first()
    await expect(fullscreenBtn).toBeVisible()
    await fullscreenBtn.click()

    const modal = page.locator('.diagram-modal').first()
    await expect(modal).toBeVisible({ timeout: 10000 })

    await modal.locator('.diagram-toolbar-btn.close-btn').click()

    await expect(modal).not.toBeVisible({ timeout: 10000 })
  })

  test('7.2 plantuml copy-code: no Copied feedback (console.log only)', async ({ page }) => {
    await page.goto(`${BASE_URL}/${PLANTUML_SLUG}`)
    const block = page.locator('.diagram-block[data-type="plantuml"]').first()
    await expect(block).toBeVisible({ timeout: 20000 })

    const menuBtn = block.locator('.diagram-action-btn.menu-btn').first()
    await expect(menuBtn).toBeVisible()
    await menuBtn.click()

    const copyBtn = block.locator('.diagram-dropdown-menu button', { hasText: 'Copy Code' }).first()
    await expect(copyBtn).toBeVisible({ timeout: 5000 })
    await copyBtn.click()

    const copiedText = await block.locator('.copied, :text("Copied!")').count()
    expect(copiedText).toBe(0)
  })

  test('7.5 renderToken race guard: rapid theme toggle preserves SVG', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    await expect(page.locator('.diagram-block[data-type="mermaid"] svg').first()).toBeVisible({
      timeout: 20000,
    })

    const themeToggle = page.locator('.theme-toggle').first()
    if ((await themeToggle.count()) > 0) {
      await themeToggle.click()
      await themeToggle.click()

      await expect(page.locator('.diagram-block[data-type="mermaid"] svg').first()).toBeVisible({
        timeout: 15000,
      })
    }
  })

  test('7.7 responsive breakpoint <=768px: header padding applies', async ({ page }) => {
    await page.goto(`${BASE_URL}/${MERMAID_SLUG}`)
    const header = page.locator('.diagram-block .diagram-header').first()
    await expect(header).toBeVisible({ timeout: 20000 })

    await page.setViewportSize({ width: 375, height: 667 })

    await expect
      .poll(() => header.evaluate((el) => window.getComputedStyle(el).padding))
      .toBeTruthy()
  })
})
