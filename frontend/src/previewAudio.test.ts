// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from 'vitest'

import { buildPreviewDocument } from './previewAudio'

afterEach(() => document.body.replaceChildren())

const sound = (url: string, auto = true) =>
  '<button class="anki-audio" data-audio="' + url + '" data-autoplay="' + auto + '"><span>play</span></button>'

// Flush both the fetch/blob and play promise chains.
const flush = () => new Promise<void>(resolve => setTimeout(resolve, 0))

function preview(html: string, options: { firstFetch?: Promise<void>; firstPlay?: Promise<void> } = {}) {
  const frame = document.createElement('iframe')
  document.body.appendChild(frame)
  const win = frame.contentWindow as Window & typeof globalThis
  const doc = win.document
  doc.body.innerHTML = new DOMParser().parseFromString(buildPreviewDocument(html), 'text/html').body.innerHTML
  const qa = doc.getElementById('qa')!
  const audios: FakeAudio[] = []
  class FakeAudio {
    paused = true
    onended: (() => void) | null = null
    onerror: (() => void) | null = null
    constructor() { audios.push(this) }
    play = vi.fn(async () => {
      this.paused = false
      if (this === audios[0]) await options.firstPlay
    })
    pause = vi.fn(() => { this.paused = true })
  }
  const requests: string[] = []
  const fetch = vi.fn(async (url: string, _init: RequestInit) => {
    requests.push(url)
    if (requests.length === 1) await options.firstFetch
    return { ok: url !== 'missing', blob: async () => new Blob(['wav']) }
  })
  const urls = {
    createObjectURL: vi.fn(() => 'blob:preview-' + audios.length),
    revokeObjectURL: vi.fn(),
  }
  // Evaluate the generated scripts together so these tests cover the actual
  // iframe message path, including removal of nodes and creation of new ones.
  for (const script of doc.body.querySelectorAll(':scope > script')) {
    const run = new Function('window', 'document', 'Audio', 'fetch', 'URL', 'Event', script.textContent!)
    run(win, doc, FakeAudio, fetch, urls, win.Event)
  }
  const show = (next: string) => win.dispatchEvent(new win.MessageEvent('message', {
    source: win.parent, data: { type: 'ankihelper:content', html: next, templateIndex: 0 },
  }))
  const appearance = () => win.dispatchEvent(new win.MessageEvent('message', {
    source: win.parent, data: { type: 'ankihelper:appearance', platform: 'ankidroid', nightMode: true },
  }))
  const hide = () => win.dispatchEvent(new win.Event('pagehide'))
  return { qa, audios, requests, fetch, urls, show, appearance, hide }
}

describe('preview audio script', () => {
  it('stops the question queue on reveal and keeps FrontSide available for manual replay', async () => {
    const { qa, audios, requests, fetch, urls, show } = preview(sound('question') + sound('second'))
    await flush()
    expect(requests).toEqual(['question'])
    expect(fetch.mock.calls[0][1].cache).toBe('no-store')
    const front = qa.querySelector('button')!
    expect(front.getAttribute('aria-pressed')).toBe('true')
    show(sound('question', false) + sound('answer') + sound('extra'))
    await flush()
    expect(audios[0].pause).toHaveBeenCalledOnce()
    expect(audios[0].onended).toBeNull()
    expect(front.getAttribute('aria-pressed')).toBe('false')
    expect(requests).toEqual(['question', 'answer'])
    const replay = qa.querySelector('button')!
    replay.querySelector('span')!.click()
    await flush()
    expect(audios[1].pause).toHaveBeenCalledOnce()
    expect(requests).toEqual(['question', 'answer', 'question'])
    expect(replay.classList.contains('playing')).toBe(true)
    replay.click()
    await flush()
    expect(audios[2].pause).toHaveBeenCalledOnce()
    expect(replay.classList.contains('playing')).toBe(false)
    expect(urls.revokeObjectURL).toHaveBeenCalledTimes(3)
  })

  it('ignores stale responses even when the network ignores abort', async () => {
    let complete!: () => void
    const firstFetch = new Promise<void>(resolve => { complete = resolve })
    const { requests, fetch, audios, urls, show, hide } = preview(sound('slow') + sound('queued'), { firstFetch })
    show(sound('next'))
    complete()
    await flush()
    expect(fetch.mock.calls[0][1].signal?.aborted).toBe(true)
    expect(requests).toEqual(['slow', 'next'])
    expect(audios).toHaveLength(1)
    hide()
    await flush()
    expect(audios[0].pause).toHaveBeenCalledOnce()
    expect(urls.revokeObjectURL).toHaveBeenCalledOnce()
  })

  it('ignores late play resolution and advances once after a missing or failed sound', async () => {
    let complete!: () => void
    const firstPlay = new Promise<void>(resolve => { complete = resolve })
    const { qa, requests, audios, urls, show } = preview(sound('old'), { firstPlay })
    const old = qa.querySelector('button')!
    await flush()
    show(sound('missing') + sound('bad') + sound('next') + sound('last'))
    complete()
    await flush()
    expect(old.classList.contains('playing')).toBe(false)
    expect(requests).toEqual(['old', 'missing', 'bad'])
    audios[1].onerror!()
    await flush()
    audios[2].onended!()
    await flush()
    expect(requests).toEqual(['old', 'missing', 'bad', 'next', 'last'])
    audios[3].onended!()
    await flush()
    expect(urls.revokeObjectURL).toHaveBeenCalledTimes(4)
  })

  it('accepts a single click on a dynamically inserted sound after 100 live updates', async () => {
    const { qa, requests, show } = preview('')
    for (let i = 0; i < 100; i++) show(sound(String(i), false))
    qa.insertAdjacentHTML('beforeend', sound('dynamic', false))
    qa.querySelectorAll('button')[1].click()
    await flush()
    expect(requests).toEqual(['dynamic'])
    expect(qa.querySelectorAll('.playing')).toHaveLength(1)
  })

  it('keeps playing across appearance changes without restarting the queue', async () => {
    const { qa, requests, audios, appearance, hide } = preview(sound('front'))
    await flush()
    appearance()
    await flush()
    expect(qa.ownerDocument.body.classList.contains('ankidroid_dark_mode')).toBe(true)
    expect(requests).toEqual(['front'])
    expect(audios[0].pause).not.toHaveBeenCalled()
    hide()
  })

  it('mirrors the Anki desktop reviewer document', () => {
    const doc = buildPreviewDocument('<div class="content">front</div>', { templateIndex: 1 })

    // css_browser_selector writes platform classes on <html>; body gets isWin.
    expect(doc).toContain('<html class="js webkit chrome win">')
    expect(doc).toContain('<body class="card card2 isWin"><div id="qa"><div class="content">front</div></div>')
    expect(doc).toContain('globalThis.ankiPlatform="desktop"')
    expect(doc).not.toContain('id="anki-card"')
    expect(doc).toContain('ankihelper:after-content')
    expect(doc).toContain("default-src 'none'")
    expect(doc).toContain("form-action 'none'")
    expect(doc).toContain("navigate-to 'none'")
    expect(doc).toContain('connect-src http://127.0.0.1:8765')
    expect(doc).toContain('width=1280,initial-scale=1')
    expect(doc).not.toContain('width=device-width')
    expect(doc).not.toContain('transform:none!important')
  })

  it('ships the Anki reviewer stylesheet defaults', () => {
    const doc = buildPreviewDocument('front')

    expect(doc).toContain('img{max-width:100%;max-height:95vh}')
    expect(doc).toContain('body{margin:20px;')
    expect(doc).toContain('hr{background-color:#a0a0a0;margin:1em 0;border:none;height:1px}')
    expect(doc).toContain('#typeans{width:100%;box-sizing:border-box;line-height:1.75}')
    expect(doc).toContain('.typeGood{background:#afa;color:black}')
    expect(doc).toContain('li{text-align:start}')
  })

  it('exposes AnkiDroid and night-mode CSS classes', () => {
    const doc = buildPreviewDocument('back', { platform: 'ankidroid', nightMode: true })

    expect(doc).toContain('<html class="js webkit chrome mobile android linux night_mode nightMode ankidroid_dark_mode">')
    expect(doc).toContain('<meta name="viewport" content="width=360,initial-scale=1">')
    expect(doc).toContain('<body class="card card1 night_mode nightMode ankidroid_dark_mode">')
    // AnkiDroid does not define ankiPlatform; templates feature-detect AnkiDroidJS.
    expect(doc).not.toContain('globalThis.ankiPlatform="')
  })
})
