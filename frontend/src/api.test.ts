import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, CardRemovalError, configureApiToken } from './api'


afterEach(() => {
  configureApiToken('')
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('API client', () => {
  it('uses the local backend and parses successful JSON responses', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: vi.fn().mockResolvedValue(null),
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(api.status()).resolves.toBeNull()
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/api/workspace',
      expect.objectContaining({ headers: { 'Content-Type': 'application/json' } }),
    )
  })

  it('sends the desktop API token on JSON and media URLs', async () => {
    configureApiToken('session-token')
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: vi.fn().mockResolvedValue(null),
    })
    vi.stubGlobal('fetch', fetchMock)

    await expect(api.status()).resolves.toBeNull()
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/api/workspace',
      expect.objectContaining({
        headers: { 'Content-Type': 'application/json', 'X-Anki-Helper-Token': 'session-token' },
      }),
    )
    expect(api.mediaUrl('0')).toBe('http://127.0.0.1:8765/api/media/0?access_token=session-token')
    expect(api.exportUrl('media', 'nt-1', 'audio')).toBe(
      'http://127.0.0.1:8765/api/note-types/nt-1/export/media?media_type=audio&access_token=session-token',
    )
  })

  it('serializes package-open requests without losing Windows paths', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: vi.fn().mockResolvedValue({ source: 'C:\\Decks\\Turkish.apkg' }),
    })
    vi.stubGlobal('fetch', fetchMock)

    await api.open('C:\\Decks\\Turkish.apkg')
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/api/packages/open',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ path: 'C:\\Decks\\Turkish.apkg' }),
      }),
    )
  })

  it('surfaces backend error details to the UI', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      json: vi.fn().mockResolvedValue({ detail: 'APKG를 읽지 못했습니다.' }),
    }))

    await expect(api.open('broken.apkg')).rejects.toThrow('APKG를 읽지 못했습니다.')
  })

  it('requests a compact note field response and accepts both deltas and legacy workspaces', async () => {
    const update = { note_type_id: 'basic', note_index: 4, field_order: 2, value: '수정', card_delta: 1, blank_delta: -1 }
    const legacy = { note_types: [], source_name: 'legacy.apkg' }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => update })
      .mockResolvedValueOnce({ ok: true, json: async () => legacy })
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.updateNoteField('basic', 4, 2, '수정')).resolves.toEqual(update)
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/api/note-types/basic/notes/4/fields/2?compact=true',
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ value: '수정' }) }),
    )
    await expect(api.updateNoteField('basic', 4, 2, '기존')).resolves.toEqual(legacy)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('only treats a valid card-removal conflict as a request for consent', async () => {
    const detail = { code: 'card_removal', token: 'check', cards: 3, reviewed_cards: 2, reviews: 7, templates: ['Reverse'] }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 409, json: async () => ({ detail }) })
      .mockResolvedValueOnce({ ok: false, status: 409, json: async () => ({ detail: { ...detail, token: '' } }) })
      .mockResolvedValueOnce({ ok: false, status: 409, json: async () => ({ detail: { ...detail, reviews: -1 } }) })
      .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({ detail }) })
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.moveNotes('from', 'to')).rejects.toBeInstanceOf(CardRemovalError)
    for (let attempt = 0; attempt < 3; attempt++) {
      await expect(api.moveNotes('from', 'to')).rejects.toThrow('요청을 처리하지 못했습니다.')
    }
    expect(fetchMock).toHaveBeenCalledTimes(4)
  })

  it('requests a copy at the chosen path without saving over the active package', async () => {
    const path = 'C:\\Decks\\복사본.apkg'
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ saved_to: path }) })
    vi.stubGlobal('fetch', fetchMock)
    await expect(api.copyPackage(path)).resolves.toEqual({ saved_to: path })
    expect(fetchMock).toHaveBeenCalledWith('http://127.0.0.1:8765/api/packages/copy', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ path }),
    }))
  })

  it('guards field deletion with the confirmed name even when fields are reordered', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    await api.deleteField('nt-1', 1, 'Word & Meaning')
    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:8765/api/note-types/nt-1/fields/1?expected_name=Word%20%26%20Meaning',
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('sends the displayed filename along with renumberable media IDs', async () => {
    configureApiToken('token')
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    const name = 'a&b +.mp3'
    const url = 'http://127.0.0.1:8765/api/media/1'
    expect(api.mediaUrl('1', name)).toBe(url + '?expected_name=a%26b%20%2B.mp3&access_token=token')
    await api.renameMedia('1', 'new.mp3', name)
    await api.deleteMedia('1', true, name)
    await api.deleteMediaFiles(['1', '3'], false, { 1: name, 3: 'image.jpg' })
    expect(fetchMock).toHaveBeenCalledWith(url, expect.objectContaining({
      method: 'PATCH', body: JSON.stringify({ name: 'new.mp3', expected_name: name }),
    }))
    expect(fetchMock).toHaveBeenCalledWith(url + '?force=true&expected_name=a%26b%20%2B.mp3', expect.objectContaining({ method: 'DELETE' }))
    expect(fetchMock).toHaveBeenCalledWith('http://127.0.0.1:8765/api/media/delete', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ stored_names: ['1', '3'], force: false, expected_names: { 1: name, 3: 'image.jpg' } }),
    }))
  })

  it('uses a stable fallback when an error response is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      json: vi.fn().mockRejectedValue(new SyntaxError('not json')),
    }))

    await expect(api.status()).rejects.toThrow('요청을 처리하지 못했습니다.')
  })

  it('appends a media type query when exporting a filtered media zip', () => {
    expect(api.exportUrl('media', 'nt-1', 'audio')).toBe(
      'http://127.0.0.1:8765/api/note-types/nt-1/export/media?media_type=audio',
    )
    expect(api.exportUrl('media', 'nt-1')).toBe(
      'http://127.0.0.1:8765/api/note-types/nt-1/export/media',
    )
  })
})
