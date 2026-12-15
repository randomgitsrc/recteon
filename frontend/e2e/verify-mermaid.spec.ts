import { test, expect } from '@playwright/test'

test('mermaid renders correctly', async ({ page, request }) => {
  const slug = `e2e-verify-mermaid-${Date.now()}`
  const createResp = await request.post('/api/v1/entries', {
    data: {
      summary: 'Verify Mermaid Render',
      slug,
      is_public: true,
      expires_in: '1h',
      files: [
        {
          filename: 'diagram.md',
          content: `# Mermaid Verification

\`\`\`mermaid
graph TD
    A[Start] --> B{Decision}
    B -->|Yes| C[Process]
    C --> D[Verify]
    D --> E[Done]
    B -->|No| E
\`\`\`
`,
        },
      ],
    },
  })
  expect(createResp.status()).toBe(201)

  await page.goto(`/${slug}`)

  const diagramBlock = page.locator('.diagram-block').first()
  await expect(diagramBlock).toBeVisible({ timeout: 20000 })

  const svg = page.locator('.diagram-viewer svg').first()
  await expect(svg).toBeVisible({ timeout: 20000 })

  await page.screenshot({ path: '/tmp/mermaid-test.png', fullPage: true })

  const count = await page.locator('.diagram-block').count()
  expect(count).toBeGreaterThan(0)

  const box = await page.locator('.diagram-viewer').first().boundingBox()
  expect(box?.height).toBeGreaterThan(100)

  const svgBox = await svg.boundingBox()
  expect(svgBox?.height).toBeGreaterThan(80)
})
