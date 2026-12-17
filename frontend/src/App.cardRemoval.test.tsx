// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { open } from '@tauri-apps/plugin-dialog'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import App from './App'
import { api, configureApiToken, type Workspace } from './api'
import { codeValue, setCode } from '../test-utils/editor'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))

const initial: Workspace = {
  source: 'test.apkg', source_name: 'test.apkg', media_count: 0, requires_save_as: false,
  selected_note_type_id: 'source',
  note_types: [
    {
      id: 'source', name: '양방향', fields: [{ name: 'Front', order: 0 }, { name: 'Back', order: 1 }],
      templates: [{ name: '정방향', front: '{{Front}}', back: '{{Back}}' }, { name: '역방향', front: '{{Back}}', back: '{{Front}}' }],
      css: '', notes: [['Q1', 'A1'], ['Q2', 'A2']], card_count: 4,
    },
    {
      id: 'destination', name: '단방향', fields: [{ name: 'Front', order: 0 }],
      templates: [{ name: '정방향', front: '{{Front}}', back: '{{Front}}' }], css: '', notes: [], card_count: 0,
    },
  ],
}
const recovery = 'C:\\Decks\\작업 전 복구본.apkg'
const inspection = { templates: [], css: '', fields: ['Front'], media: [], conflicts: [], current_fields: ['Front', 'Back'] }
const path = 'test.ankidesign'
const conflict = (token: string, cards = 2) => ({
  ok: false, status: 409,
  json: async () => ({ detail: { code: 'card_removal', token, cards, reviewed_cards: 1, reviews: 14, templates: ['역방향'] } }),
})
const success = (data: unknown) => ({ ok: true, json: async () => data })
const post = vi.fn()
const bodies = () => post.mock.calls.map(([, request]) => JSON.parse(request.body))

beforeEach(() => {
  configureApiToken('')
  vi.stubGlobal('fetch', post.mockReset())
  vi.spyOn(api, 'status').mockResolvedValue(structuredClone(initial))
  vi.spyOn(api, 'media').mockResolvedValue([])
  vi.spyOn(api, 'preview').mockResolvedValue({ html: '', cloze_ordinals: [], cloze_ordinal: 0 })
  vi.spyOn(api, 'inspectAnkiDesign').mockResolvedValue(inspection)
  vi.mocked(open).mockResolvedValue(path)
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }) })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('keeps field loss and card removal separate, retains the mapping on cancel and only resends the approved request', async () => {
  const user = userEvent.setup()
  const moved = structuredClone(initial)
  moved.selected_note_type_id = 'destination'
  moved.recovery_path = recovery
  moved.note_types[0].notes = []
  moved.note_types[1].notes = [['Q1'], ['Q2']]
  post.mockResolvedValueOnce(conflict('cancel')).mockResolvedValueOnce(conflict('approve'))
    .mockResolvedValueOnce(success({ workspace: moved, moved: 2 }))
  render(<App />)
  await user.click((await screen.findAllByTitle('노트 이동'))[0])
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /단방향/ }))
  const request = async () => {
    await user.click(screen.getByRole('button', { name: '노트 2개 이동' }))
    await user.click(screen.getByRole('button', { name: '내용 삭제 후 이동' }))
    return screen.findByRole('dialog', { name: '노트를 옮기면 카드가 삭제됩니다' })
  }
  const prompt = await request()
  expect(screen.queryByRole('dialog', { name: '연결하지 않은 필드의 내용을 삭제할까요?' })).toBeNull()
  for (const label of ['삭제할 카드 2개', '이 중 학습한 카드 1개', '삭제할 복습 기록 14건', '역방향']) {
    expect(within(prompt).getByText(label)).toBeTruthy()
  }
  expect(within(prompt).getByText(/변경 직전의 전체 작업본.*별도 APKG 복구본/)).toBeTruthy()
  await user.click(within(prompt).getByRole('button', { name: '취소' }))
  const body = { destination_id: 'destination', mapping: { 0: 0 } }
  expect(bodies()).toEqual([body])
  expect(screen.getByRole('dialog', { name: '필드 연결' })).toBeTruthy()
  await request()
  await user.click(screen.getByRole('button', { name: '카드 삭제 후 노트 이동' }))
  const saved = await screen.findByRole('dialog', { name: 'APKG 복구본을 저장했습니다' })
  expect(bodies()).toEqual([body, body, { ...body, confirmation_token: 'approve' }])
  expect(post.mock.calls.every(([url, args]) => url.endsWith('/api/note-types/source/move-notes') && args.method === 'POST')).toBe(true)
  expect(within(saved).getByDisplayValue(recovery)).toBeTruthy()
  await user.click(within(saved).getByRole('button', { name: '경로 복사' }))
  expect(await navigator.clipboard.readText()).toBe(recovery)
  await user.click(within(saved).getByRole('button', { name: '확인' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByTitle('단방향')).toBeTruthy()
})

async function openDesign() {
  const user = userEvent.setup()
  render(<App />)
  await screen.findByTitle('test.apkg')
  await user.click(screen.getByRole('button', { name: '카드 디자인' }))
  await screen.findByLabelText('카드 템플릿 코드')
  return user
}

it('applies pending design changes before renaming a field so stale drafts cannot restore old names', async () => {
  const user = await openDesign()
  const applied = structuredClone(initial)
  applied.note_types[0].templates[0].front = '<b>{{text:Front}}</b>'
  vi.spyOn(api, 'updateTemplate').mockResolvedValue(applied)
  const renamed = structuredClone(applied)
  renamed.note_types[0].fields[0].name = 'Word'
  renamed.note_types[0].templates[0].front = '<b>{{text:Word}}</b>'
  vi.spyOn(api, 'updateField').mockResolvedValue(renamed)
  setCode('<b>{{text:Front}}</b>')
  await user.click(screen.getByRole('button', { name: '필드 관리' }))
  const field = await screen.findByDisplayValue('Front')
  await user.clear(field)
  await user.type(field, 'Word')
  await user.tab()
  await waitFor(() => expect(api.updateField).toHaveBeenCalledWith('source', 0, 'Word'))
  expect(api.updateTemplate).toHaveBeenCalledBefore(vi.mocked(api.updateField))
  await user.click(screen.getByRole('button', { name: '카드 디자인' }))
  await screen.findByLabelText('카드 템플릿 코드')
  expect(codeValue()).toBe('<b>{{text:Word}}</b>')
})

it('requires fresh approval if the direct design import would remove a different number of cards', async () => {
  const user = await openDesign()
  const saved = structuredClone(initial)
  saved.note_types[0].templates[0].front = '현재 작업'
  vi.spyOn(api, 'updateTemplate').mockResolvedValue(saved)
  setCode('현재 작업')
  post.mockResolvedValueOnce(conflict('old')).mockResolvedValueOnce(conflict('new', 3))
  await user.click(screen.getByRole('button', { name: '디자인 가져오기' }))
  await screen.findByText('삭제할 카드 2개')
  expect(api.updateTemplate).toHaveBeenCalledBefore(post)
  await user.click(screen.getByRole('button', { name: '카드 삭제 후 디자인 적용' }))
  await screen.findByText('삭제할 카드 3개')
  await user.click(screen.getByRole('button', { name: '취소' }))
  const body = { path, field_mapping: { Front: 'Front' }, overwrite_media: false }
  expect(bodies()).toEqual([body, { ...body, confirmation_token: 'old' }])
  expect(codeValue()).toBe('현재 작업')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByRole('button', { name: /저장.*Ctrl\+S/ }).matches(':disabled')).toBe(false)
})

it('applies an ordinary field-mapped design once without prompting or showing a previous recovery file', async () => {
  const user = await openDesign()
  vi.mocked(api.inspectAnkiDesign).mockResolvedValueOnce({ ...inspection, fields: ['Word'] })
  const changed = structuredClone(initial)
  changed.recovery_path = recovery
  changed.note_types[0].templates[0].front = '<b>{{Front}}</b>'
  post.mockResolvedValueOnce(success(changed))
  await user.click(screen.getByRole('button', { name: '디자인 가져오기' }))
  const mapping = within(await screen.findByRole('dialog', { name: '디자인 필드 연결' }))
  await user.click(mapping.getByText('Word'))
  await user.click(mapping.getByText('Front'))
  await user.click(mapping.getByText('이 연결로 가져오기'))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(bodies()).toEqual([{ path, field_mapping: { Word: 'Front' }, overwrite_media: false }])
  expect(codeValue()).toBe('<b>{{Front}}</b>')
})

it('keeps design field and media choices on backup failure, discards the old token and supports manual path copying', async () => {
  const user = await openDesign()
  vi.mocked(api.inspectAnkiDesign).mockResolvedValueOnce({ ...inspection, fields: ['Word'], conflicts: ['example.png'] })
  post.mockResolvedValueOnce(conflict('failed'))
    .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({ detail: '복구본을 만들 수 없습니다.' }) })
    .mockResolvedValueOnce(conflict('retry')).mockResolvedValueOnce(success({ ...initial, recovery_path: recovery }))
  await user.click(screen.getByRole('button', { name: '디자인 가져오기' }))
  const mapping = within(await screen.findByRole('dialog', { name: '디자인 필드 연결' }))
  await user.click(mapping.getByText('Word'))
  await user.click(mapping.getByText('Front'))
  await user.click(mapping.getByText('이 연결로 가져오기'))
  const approve = async () => {
    await user.click(screen.getByRole('button', { name: '덮어쓰기' }))
    await user.click(await screen.findByRole('button', { name: '카드 삭제 후 디자인 적용' }))
  }
  await approve()
  await screen.findByText('복구본을 만들 수 없습니다.')
  await user.click(screen.getByRole('button', { name: '확인' }))
  expect(codeValue()).toBe('{{Front}}')
  expect(screen.getByRole('dialog', { name: '같은 이름의 미디어' })).toBeTruthy()
  await approve()
  const input = await screen.findByRole('textbox', { name: 'APKG 복구본 경로' }) as HTMLTextAreaElement
  const body = { path, field_mapping: { Word: 'Front' }, overwrite_media: true }
  expect(bodies()).toEqual([body, { ...body, confirmation_token: 'failed' }, body, { ...body, confirmation_token: 'retry' }])
  expect(post.mock.calls.every(([url, args]) => url.endsWith('/api/note-types/source/ankidesign') && args.method === 'POST')).toBe(true)
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('Clipboard unavailable'))
  await user.click(screen.getByRole('button', { name: '경로 복사' }))
  await waitFor(() => expect(input.value.slice(input.selectionStart, input.selectionEnd)).toBe(recovery))
  expect(screen.getByText(/Ctrl\+C로 복사/)).toBeTruthy()
})
