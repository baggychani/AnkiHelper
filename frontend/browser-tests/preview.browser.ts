import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer, type Server } from 'node:http'
import { resolve } from 'node:path'
import { test, expect } from '@playwright/test'
import { buildPreviewDocument } from '../src/previewAudio'

const root = resolve(import.meta.dirname, '../..')
const venv = resolve(root, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')
const python = process.env.ANKI_HELPER_PYTHON || (existsSync(venv) ? venv : 'python')
const fixture: {
  front: string; back: string; assetUrl: string; svg: string
  question: string; answer: string; questionUrl: string; answerUrl: string; wav: string
} = JSON.parse(execFileSync(
  python, [resolve(root, 'tests/preview_browser_fixture.py')],
  { encoding: 'utf8', env: { ...process.env, PYTHONPATH: resolve(root, 'src') } },
))

let server: Server
let pageErrors: string[]
test.beforeAll(async () => {
  // Real loopback responses also exercise fetch/CORS from the opaque iframe.
  server = createServer((request, response) => {
    if (request.url === '/test-host') {
      response.setHeader('Content-Type', 'text/html')
      response.end('<iframe title="preview" sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>')
    } else if (request.url === new URL(fixture.assetUrl).pathname) {
      response.setHeader('Content-Type', 'image/svg+xml')
      response.setHeader('Access-Control-Allow-Origin', '*')
      response.end(fixture.svg)
    } else if ([fixture.questionUrl, fixture.answerUrl].some(url => new URL(url).pathname === request.url)) {
      response.setHeader('Content-Type', 'audio/wav')
      response.setHeader('Access-Control-Allow-Origin', '*')
      response.end(Buffer.from(fixture.wav, 'base64'))
    } else {
      response.writeHead(404).end()
    }
  })
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject)
    server.listen(8765, '127.0.0.1', resolve)
  })
})
test.afterAll(async () => {
  if (server?.listening) await new Promise<void>((resolve) => server.close(() => resolve()))
})
test.beforeEach(async ({ page }) => {
  pageErrors = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await page.goto('http://127.0.0.1:8765/test-host')
  await page.locator('iframe').evaluate((iframe: HTMLIFrameElement, html) => { iframe.srcdoc = html }, buildPreviewDocument(fixture.front))
  await expect(page.frameLocator('iframe').locator('#side')).toHaveAttribute('data-fetched', 'true')
})
test.afterEach(() => expect(pageErrors).toEqual([]))

test('executes generated scripts before the card and resolves actual image/fetch requests in an opaque iframe', async ({ page }) => {
  const image = page.frameLocator('iframe').locator('#dynamic')
  await expect(image).toHaveAttribute('src', fixture.assetUrl)
  await expect.poll(() => image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(8)
  const state = await image.evaluate(() => {
    let parentBlocked = false
    try { void window.parent.document.body } catch { parentBlocked = true }
    return { base: document.baseURI, parentBlocked, storage: sessionStorage.getItem('front') }
  })
  expect(state).toEqual({ base: 'https://preview.invalid/', parentBlocked: true, storage: 'remembered' })
})

test('rewrites DOM properties, setAttribute, CSS and linked stylesheet URLs', async ({ page }) => {
  const image = page.frameLocator('iframe').locator('#dynamic')
  const result = await image.evaluate((img: HTMLImageElement) => {
    img.srcset = 'badge.svg 1x, badge.svg 2x'
    img.setAttribute('src', 'badge.svg')
    img.style.setProperty('background-image', 'url(badge.svg)')
    const link = document.createElement('link')
    link.rel = 'stylesheet'; link.href = 'theme.css'; document.head.appendChild(link)
    return { src: img.src, srcset: img.srcset, css: img.style.backgroundImage, stylesheet: link.href }
  })
  expect(result.src).toBe(fixture.assetUrl)
  expect(result.srcset).toBe(`${fixture.assetUrl} 1x, ${fixture.assetUrl} 2x`)
  expect(result.css).toContain(fixture.assetUrl)
  expect(result.stylesheet).toMatch(/^data:text\/css;base64,/)
  expect(Buffer.from(result.stylesheet.split(',')[1], 'base64').toString()).toContain(fixture.assetUrl)
})

test('MutationObserver resolves media and styles inserted with innerHTML', async ({ page }) => {
  const frame = page.frameLocator('iframe')
  await frame.locator('#side').evaluate((element) => {
    element.innerHTML = '<img id="inserted" src="badge.svg" srcset="badge.svg 1x, badge.svg 2x"><style id="inserted-style">.inserted { background: url(badge.svg) }</style>'
  })
  await expect(frame.locator('#inserted')).toHaveAttribute('src', fixture.assetUrl)
  await expect(frame.locator('#inserted')).toHaveAttribute('srcset', `${fixture.assetUrl} 1x, ${fixture.assetUrl} 2x`)
  await expect.poll(() => frame.locator('#inserted-style').textContent()).toContain(fixture.assetUrl)
})

test('real front/back messages preserve storage and keep dynamic media working across repeated flips', async ({ page }) => {
  for (let index = 0; index < 6; index++) {
    const back = index % 2 === 0
    await page.locator('iframe').evaluate((iframe: HTMLIFrameElement, html) => {
      iframe.contentWindow!.postMessage({ type: 'ankihelper:content', html, templateIndex: 0 }, '*')
    }, back ? fixture.back : fixture.front)
    const side = page.frameLocator('iframe').locator('#side')
    await expect(side).toHaveText(back ? 'back' : 'front')
    if (back) {
      await expect(side).toHaveAttribute('data-session', 'remembered')
      await expect(side).toHaveAttribute('data-local', 'retained')
    }
    await expect(page.frameLocator('iframe').locator('#dynamic')).toHaveAttribute('src', fixture.assetUrl)
  }
})

test('100 flips keep one set of media hooks and update assets before each card script', async ({ page }) => {
  const qa = page.frameLocator('iframe').locator('#qa')
  await qa.evaluate(root => {
    const hooks = () => [
      window.fetch, Element.prototype.setAttribute, CSSStyleDeclaration.prototype.setProperty,
      Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src')?.set,
    ]
    const original = hooks()
    const observe = MutationObserver.prototype.observe
    let extraObservers = 0
    MutationObserver.prototype.observe = function (target, options) {
      if (target === document.documentElement) extraObservers++
      return observe.call(this, target, options)
    }
    let flips = 0
    root.addEventListener('ankihelper:after-content', () => {
      const side = root.querySelector<HTMLElement>('#side')
      const image = root.querySelector<HTMLImageElement>('#dynamic')
      if (side?.textContent !== (flips % 2 ? 'front' : 'back') || !image?.src.includes('/api/preview-media/')) {
        throw new Error('Side or dynamic image missing after flip ' + flips)
      }
      if (extraObservers || !hooks().every((hook, i) => hook === original[i])) {
        throw new Error('Stacked media resolver after flip ' + flips)
      }
      root.setAttribute('data-flips', String(++flips))
    })
  })
  await page.locator('iframe').evaluate((iframe: HTMLIFrameElement, sides) => {
    for (let i = 0; i < 100; i++) {
      iframe.contentWindow!.postMessage({ type: 'ankihelper:content', html: sides[i % 2], templateIndex: 0 }, '*')
    }
  }, [fixture.back, fixture.front])
  await expect(qa).toHaveAttribute('data-flips', '100', { timeout: 15000 })
  await expect(qa.locator('#side')).toHaveAttribute('data-fetched', 'true')
  await expect(qa.locator('#dynamic')).toHaveCount(1)
  await qa.evaluate(root => {
    root.insertAdjacentHTML('beforeend', '<div><div><img id="late" src="badge.svg"></div></div>')
  })
  await expect(qa.locator('#late')).toHaveAttribute('src', fixture.assetUrl)
})

test('flipped cards play real WAVs once and FrontSide remains manually replayable', async ({ page }) => {
  const qa = page.frameLocator('iframe').locator('#qa')
  const requests: string[] = []
  page.on('request', request => {
    if ([fixture.questionUrl, fixture.answerUrl].includes(request.url())) requests.push(request.url())
  })
  await qa.evaluate(root => {
    const nativePlay = HTMLMediaElement.prototype.play
    let started = 0
    let ended = 0
    HTMLMediaElement.prototype.play = function () {
      this.muted = true
      this.addEventListener('playing', () => root.setAttribute('data-started', String(++started)), { once: true })
      this.addEventListener('ended', () => root.setAttribute('data-ended', String(++ended)), { once: true })
      return nativePlay.call(this)
    }
  })
  // A real user gesture in the opaque frame lets Chromium grant autoplay.
  await qa.locator('#side').click()
  const show = (html: string) => page.locator('iframe').evaluate((iframe: HTMLIFrameElement, content) => {
    iframe.contentWindow!.postMessage({ type: 'ankihelper:content', html: content, templateIndex: 0 }, '*')
  }, html)
  await show(fixture.question)
  await expect(qa).toHaveAttribute('data-ended', '1')
  await show(fixture.answer)
  await expect(qa).toHaveAttribute('data-ended', '2')
  expect(requests).toEqual([fixture.questionUrl, fixture.answerUrl])
  const replay = qa.locator('.anki-audio[data-autoplay="false"]')
  await replay.locator('svg').click()
  await expect(qa).toHaveAttribute('data-ended', '3')
  await expect(replay).toHaveAttribute('aria-pressed', 'false')
  await show(fixture.question)
  await expect(qa).toHaveAttribute('data-ended', '4')
  await expect(qa).toHaveAttribute('data-started', '4')
  expect(requests).toEqual([fixture.questionUrl, fixture.answerUrl, fixture.questionUrl, fixture.questionUrl])
})
