// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { open, save } from '@tauri-apps/plugin-dialog'
import { writeFile } from '@tauri-apps/plugin-fs'
import App from './App'
import { codeValue, setCode } from '../test-utils/editor'
import { api, type Workspace } from './api'

vi.mock('./api', () => ({ api: {
  ready: vi.fn().mockResolvedValue(undefined), status: vi.fn(),
  media: vi.fn().mockResolvedValue([]), preview: vi.fn(), updateTemplate: vi.fn(), updateCss: vi.fn(), savePackage: vi.fn(),
  copyPackage: vi.fn(), exportUrl: vi.fn(),
} }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('@tauri-apps/plugin-fs', () => ({ writeFile: vi.fn() }))

const initial: Workspace = {
  source: 'audit.apkg', source_name: 'audit.apkg', media_count: 1,
  selected_note_type_id: 'basic', requires_save_as: false,
  note_types: [{ id: 'basic', name: 'Basic', fields: [{ name: 'Front', order: 0 }],
    templates: [{ name: 'Card', front: '<img src="old.png">', back: 'answer' }],
    css: '', notes: [['question']],
  }],
}
const draft = '<img src="old.png"><p>UNSAVED WORK</p>'

beforeEach(() => {
  window.localStorage.clear()
  vi.mocked(api.status).mockResolvedValue(structuredClone(initial))
  vi.mocked(api.preview).mockResolvedValue({ html: 'preview', cloze_ordinals: [], cloze_ordinal: 0 })
  Object.defineProperty(window, 'matchMedia', { configurable: true, value: vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }) })
})
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals() })

function navigate(page: string) {
  act(() => window.dispatchEvent(new CustomEvent('ankihelper:navigate', { detail: page })))
}

async function edit() {
  render(<App />)
  await screen.findByRole('button', { name: '실시간 미리보기' })
  navigate('design')
  await screen.findByLabelText('카드 템플릿 코드')
  setCode(draft)
}

it('retains the draft when applying it fails, then supports retry', async () => {
  vi.mocked(api.updateTemplate).mockRejectedValueOnce(new Error('SAVE FAILURE'))
  await edit()
  fireEvent.click(screen.getByText('작업본에 저장'))
  await screen.findByText('SAVE FAILURE')
  expect(codeValue()).toBe(draft)
  fireEvent.click(screen.getByRole('button', { name: '확인' }))
  const saved = structuredClone(initial)
  saved.note_types[0].templates[0].front = draft
  vi.mocked(api.updateTemplate).mockResolvedValueOnce(saved)
  fireEvent.click(screen.getByText('작업본에 저장'))
  await screen.findByText('작업본에 저장됨')
  expect(codeValue()).toBe(draft)
})

it('keeps edits typed while an earlier draft is being applied', async () => {
  let finish!: (workspace: Workspace) => void
  vi.mocked(api.updateTemplate).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  await edit()
  fireEvent.click(screen.getByText('작업본에 저장'))
  await waitFor(() => expect(finish).toBeTypeOf('function'))
  const latest = `${draft}<p>MORE WORK</p>`
  setCode(latest)
  const saved = structuredClone(initial)
  saved.note_types[0].templates[0].front = draft
  await act(async () => finish(saved))
  expect(codeValue()).toBe(latest)
  expect(screen.getByText('작업본에 저장')).toBeTruthy()
})

it.each(['front', 'css'])('full save preserves a newer %s draft while applying its snapshot', async (mode) => {
  let finish!: (workspace: Workspace) => void
  vi.mocked(api.updateTemplate).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  const saved = structuredClone(initial)
  saved.note_types[0].templates[0].front = draft
  vi.mocked(api.savePackage).mockResolvedValueOnce({ workspace: saved, saved_to: 'audit.apkg', backup: null })
  await edit()
  act(() => window.dispatchEvent(new Event('ankihelper:request-save')))
  await waitFor(() => expect(finish).toBeTypeOf('function'))
  if (mode === 'css') fireEvent.click(screen.getByRole('button', { name: '공통 CSS' }))
  const latest = mode === 'css' ? '.card { color: red }' : `${draft}<p>LATE EDIT</p>`
  setCode(latest)
  await act(async () => finish(saved))
  await waitFor(() => expect(api.savePackage).toHaveBeenCalled())
  expect(codeValue()).toBe(latest)
  expect(screen.getByText('작업본에 저장')).toBeTruthy()
})

it('full save keeps its drafts and does not write the file if applying a draft fails', async () => {
  vi.mocked(api.updateTemplate).mockRejectedValueOnce(new Error('FULL SAVE FAILURE'))
  await edit()
  act(() => window.dispatchEvent(new Event('ankihelper:request-save')))
  await screen.findByRole('dialog', { name: '작업을 완료하지 못했습니다' })
  expect(codeValue()).toBe(draft)
  expect(api.savePackage).not.toHaveBeenCalled()
})

it('persists only the latest common CSS after switching cards 1 → 2 → 1', async () => {
  const file = structuredClone(initial)
  file.note_types[0].templates.push({ name: 'Reverse', front: 'x', back: 'y' })
  vi.mocked(api.status).mockResolvedValueOnce(file)
  render(<App />)
  await screen.findByTitle('audit.apkg')
  navigate('design')
  await screen.findByLabelText('카드 템플릿 코드')
  fireEvent.click(screen.getByText('공통 CSS'))
  setCode('first')
  fireEvent.click(screen.getByText('Reverse'))
  setCode('second')
  fireEvent.click(screen.getByText('Card'))
  setCode('latest')
  const saved = structuredClone(file)
  saved.note_types[0].css = 'latest'
  vi.mocked(api.updateCss).mockResolvedValueOnce(saved)
  vi.mocked(api.savePackage).mockResolvedValueOnce({ workspace: saved, saved_to: 'audit.apkg', backup: null })
  fireEvent.click(screen.getByText('저장'))
  await waitFor(() => expect(api.savePackage).toHaveBeenCalledOnce())
  expect(api.updateCss).toHaveBeenCalledExactlyOnceWith('basic', 'latest')
  expect(api.updateCss).toHaveBeenCalledBefore(vi.mocked(api.savePackage))
  expect(codeValue()).toBe('latest')
})

it('keeps the current draft if the replacement picker is cancelled after choosing discard', async () => {
  vi.mocked(open).mockResolvedValueOnce(null)
  await edit()
  fireEvent.click(screen.getByText('새 작업'))
  fireEvent.click(screen.getByText('기존 파일 불러오기'))
  fireEvent.click(screen.getByText('저장하지 않고 계속'))
  await waitFor(() => expect(open).toHaveBeenCalled())
  expect(codeValue()).toBe(draft)
  expect(api.updateTemplate).not.toHaveBeenCalled()
  expect(screen.getByText('저장')).toBeTruthy()
})

it('applies drafts to a backend APKG copy while keeping the source dirty', async () => {
  const applied = structuredClone(initial)
  applied.note_types[0].templates[0].front = draft
  vi.mocked(api.updateTemplate).mockResolvedValueOnce(applied)
  vi.mocked(save).mockResolvedValueOnce('other.apkg')
  vi.mocked(api.copyPackage).mockResolvedValueOnce({ saved_to: 'other.apkg' })
  await edit()
  fireEvent.click(screen.getByTitle('다른 이름으로 APKG 저장'))
  await waitFor(() => expect(api.copyPackage).toHaveBeenCalledWith('other.apkg'))
  expect(api.updateTemplate).toHaveBeenCalledWith('basic', 0, { front: draft })
  expect(api.updateTemplate).toHaveBeenCalledBefore(vi.mocked(api.copyPackage))
  expect(writeFile).not.toHaveBeenCalled()
  expect(api.savePackage).not.toHaveBeenCalled()
  expect(screen.getByTitle('audit.apkg')).toBeTruthy()
  expect(screen.getByRole('button', { name: /저장.*Ctrl\+S/ }).hasAttribute('disabled')).toBe(false)
})

it('retains the draft when the destination picker is cancelled', async () => {
  vi.mocked(save).mockResolvedValueOnce(null)
  await edit()
  await act(async () => { fireEvent.click(screen.getByTitle('다른 이름으로 APKG 저장')) })
  expect(api.updateTemplate).not.toHaveBeenCalled()
  expect(api.copyPackage).not.toHaveBeenCalled()
  expect(codeValue()).toBe(draft)
})

it('applies drafts before creating a project ZIP', async () => {
  const applied = structuredClone(initial)
  applied.note_types[0].templates[0].front = draft
  vi.mocked(api.updateTemplate).mockResolvedValueOnce(applied)
  vi.mocked(save).mockResolvedValueOnce('other.zip')
  vi.mocked(api.exportUrl).mockReturnValueOnce('project-url')
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, arrayBuffer: async () => new ArrayBuffer(2) }))
  await edit()
  fireEvent.click(screen.getByTitle('편집 프로젝트 내보내기'))
  await waitFor(() => expect(writeFile).toHaveBeenCalledWith('other.zip', new Uint8Array(2)))
  expect(api.updateTemplate).toHaveBeenCalledBefore(vi.mocked(api.exportUrl))
})

it.each(['다른 이름으로 APKG 저장', '편집 프로젝트 내보내기'])('stops %s if applying a draft fails', async (button) => {
  vi.mocked(save).mockResolvedValueOnce('other.apkg')
  vi.mocked(api.updateTemplate).mockRejectedValueOnce(new Error('DRAFT FAILURE'))
  await edit()
  fireEvent.click(screen.getByTitle(button))
  await screen.findByText('DRAFT FAILURE')
  expect(api.copyPackage).not.toHaveBeenCalled()
  expect(api.exportUrl).not.toHaveBeenCalled()
  expect(codeValue()).toBe(draft)
})

it('locks media during save and refreshes renumbered media and selections on success', async () => {
  const media = { name: 'B.mp3', stored_name: '1', size: 2, type: 'audio' } as const
  vi.mocked(api.media).mockResolvedValueOnce([media]).mockResolvedValueOnce([{ ...media, stored_name: '0' }])
  let finish!: () => void
  vi.mocked(api.savePackage).mockImplementationOnce(() => new Promise((resolve) => {
    finish = () => resolve({ workspace: initial, saved_to: initial.source, backup: null })
  }))
  render(<App />)
  await screen.findByTitle('audit.apkg')
  navigate('media')
  await screen.findByText('B.mp3')
  fireEvent.click(screen.getByRole('checkbox', { name: '전체 선택' }))
  expect(screen.getByText('1개 선택됨')).toBeTruthy()
  act(() => window.dispatchEvent(new Event('ankihelper:request-save')))
  await waitFor(() => expect(screen.getByRole('button', { name: 'B.mp3 삭제' }).matches(':disabled')).toBe(true))
  await act(async () => finish())
  await waitFor(() => expect(document.getElementById('media-0')?.textContent).toContain('B.mp3'))
  expect(document.getElementById('media-1')).toBeNull()
  expect(screen.queryByText('1개 선택됨')).toBeNull()
  expect(screen.getByRole('button', { name: 'B.mp3 삭제' }).matches(':disabled')).toBe(false)
})

it('renames a pending draft after leaving the design page, and saves the updated reference', async () => {
  await edit()
  // MediaPage is the only rename UI and replaces DesignPage in the router.
  navigate('media')
  await waitFor(() => expect(screen.queryByLabelText('카드 템플릿 코드')).toBeNull())
  const renamed = structuredClone(initial)
  renamed.note_types[0].templates[0].front = '<img src="new.png">'
  act(() => window.dispatchEvent(new CustomEvent('ankihelper:media-changed', {
    detail: { workspace: renamed, rename: { old: 'old.png', new: 'new.png' } },
  })))
  navigate('design')
  const expected = draft.replace('old.png', 'new.png')
  await screen.findByLabelText('카드 템플릿 코드')
  expect(codeValue()).toBe(expected)
  renamed.note_types[0].templates[0].front = expected
  vi.mocked(api.updateTemplate).mockResolvedValueOnce(renamed)
  fireEvent.click(screen.getByText('작업본에 저장'))
  await waitFor(() => expect(api.updateTemplate).toHaveBeenCalledWith('basic', 0, { front: expected }))
})
