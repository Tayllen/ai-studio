// Read one validated static prototype from stdin. Do not accept URLs or navigate a live project.
import { chromium } from 'playwright-core'
import { readFileSync } from 'node:fs'
const { html, width } = JSON.parse(readFileSync(0, 'utf8'))
const height = new Map([[390, 844], [768, 1024], [1280, 800]]).get(width)
if (!height || typeof html !== 'string' || Buffer.byteLength(html) > 256 * 1024) process.exit(2)
const browser = await chromium.launch({ headless: true, chromiumSandbox: true, timeout: 12000 })
try {
  const ctx = await browser.newContext({ javaScriptEnabled: false, offline: true, serviceWorkers: 'block',
    viewport: { width, height }, reducedMotion: 'reduce', acceptDownloads: false })
  await ctx.route('**/*', route => route.abort('blockedbyclient'))
  const page = await ctx.newPage()
  page.setDefaultTimeout(4500)
  await page.setContent(html, { waitUntil: 'load' })
  const image = await page.screenshot({ type: 'png', animations: 'disabled', fullPage: false })
  process.stdout.write(image)
} finally {
  await browser.close()
}
