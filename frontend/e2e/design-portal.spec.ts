import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const portal = pathToFileURL(resolve('../portal/index.html')).href

test('portal gateway: desktop, dark, mobile, local examples and service handoff', async ({ page }) => {
  const out = resolve('design-captures')
  mkdirSync(out, { recursive: true })
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.goto(portal)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expect(page.locator('#hub-primary')).toHaveAttribute('href', 'https://hub.recteon.com/')
  await expect(page.locator('html')).toHaveAttribute('data-mode', 'light')
  await page.screenshot({ path: resolve(out,'16-portal-light.png'), fullPage: true })
  await page.getByRole('tab', { name: /Metrics.csv/ }).click()
  await expect(page.getByRole('table')).toBeVisible()
  await page.getByRole('tab', { name: /Interactive/ }).click()
  await page.locator('#value').fill('70')
  await expect(page.locator('#number')).toHaveText('70')
  await expect(page.locator('#bar')).toHaveAttribute('width','210')
  await page.getByRole('tab', { name: /Agent JSON/ }).click()
  await expect(page.locator('#sample pre')).toContainText('sample-report')
  await page.getByRole('tab', { name: /Report.md/ }).click()
  await page.getByRole('button', { name: 'Switch appearance' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-mode', 'dark')
  await page.screenshot({ path: resolve(out,'17-portal-dark.png'), fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.screenshot({ path: resolve(out,'18-portal-mobile.png'), fullPage: true })
  await page.getByRole('link', { name: 'Get started', exact: true }).first().click()
  await expect(page).toHaveURL(/#start$/)
})

test('public feed contract: public entries only, safe text and graceful failure', async ({ page }) => {
  const endpoint = 'https://hub.recteon.com/api/v1/entries?**'
  await page.route(endpoint, async route => {
    expect(route.request().headers()['cookie']).toBeUndefined()
    await route.fulfill({json:{items:[{slug:'public-example',summary:'Public example <b>text</b>',is_public:true},{slug:'private-example',summary:'Private',is_public:false}]},headers:{'access-control-allow-origin':'*'}})
  })
  await page.goto(portal)
  await page.getByRole('button',{name:'Load public entries'}).click()
  await expect(page.locator('#entries a')).toHaveCount(1)
  await expect(page.locator('#entries a')).toHaveText('Public example <b>text</b>')
  await expect(page.locator('#entries a')).toHaveAttribute('href','https://hub.recteon.com/public-example')
  await page.unroute(endpoint)
  await page.route(endpoint,route=>route.abort())
  await page.getByRole('button',{name:'Load public entries'}).click()
  await expect(page.locator('#feed-status')).toContainText('unavailable')
  await expect(page.locator('#entries a')).toHaveCount(0)
})
