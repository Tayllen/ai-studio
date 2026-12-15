// Playwright's serviceWorkers:'block' injects a navigator.serviceWorker getter in every
// frame; an opaque sandbox correctly throws SecurityError on that getter. Instead,
// prevent workers with browser-enforced CSP, keep the whole context offline, and
// handle only intercepted fixtures. No permissions are granted to the prototype.
export async function designContext(browser, files, options) {
  const entry = files.get('/')
  entry.headers = { ...entry.headers, 'Content-Security-Policy': "worker-src 'none'" }
  const context = await browser.newContext({ ...options, offline: true })
  context.on('serviceworker', () => { throw new Error('unexpected service worker') })
  return context
}
