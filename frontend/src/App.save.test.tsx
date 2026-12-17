// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { open, save } from '@tauri-apps/plugin-dialog'
import { writeFile } from '@tauri-apps/plugin-fs'
import App from './App'
import { api, type Workspace } from './api'

const native = vi.hoisted(() => ({
  destroy: vi.fn(),
  closeRequest: vi.fn(),
  onDragDropEvent: vi.fn().mockResolvedValue(() => undefined),
}))
vi.mock('@tauri-apps/api/window', () => ({
  getCurrentWindow: () => ({ ...native, onCloseRequested: native.closeRequest }),
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn().mockResolvedValue(undefined) }))
vi.mock('./api', () => ({ api: {
  ready: vi.fn().mockResolvedValue(undefined), status: vi.fn(), preview: vi.fn(),
  updateNoteField: vi.fn(), savePackage: vi.fn(), open: vi.fn(),
  exportUrl: vi.fn(), copyPackage: vi.fn(),
} }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('@tauri-apps/plugin-fs', () => ({ writeFile: vi.fn() }))

function workspace(text = 'before', firstSave = false): Workspace {
  return {
    source: 'tmp.apkg', source_name: 'words.apkg', media_count: 0,
    selected_note_type_id: 'basic', requires_save_as: firstSave,
    note_types: [{
      id: 'basic', name: 'Basic', fields: [{ name: 'Front', order: 0 }],
      templates: [{ name: 'Card', front: '{{Front}}', back: 'answer' }],
      css: '', notes: [[text]],
    }],
  }
}
const shortcut = () => fireEvent.keyDown(window, { key: 's', ctrlKey: true })

beforeEach(() => {
  vi.mocked(api.status).mockResolvedValue(workspace())
  vi.mocked(api.preview).mockResolvedValue({ html: 'preview', cloze_ordinals: [], cloze_ordinal: 0 })
  vi.mocked(api.updateNoteField).mockResolvedValue(workspace('after'))
  vi.mocked(api.savePackage).mockResolvedValue({ workspace: workspace('after'), saved_to: 'words.apkg', backup: null })
})
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

async function edit() {
  render(<App />)
  await screen.findByTitle('words.apkg')
  fireEvent.click(screen.getByTitle('카드 데이터'))
  fireEvent.doubleClick(screen.getByText('before'))
  const input = screen.getByDisplayValue('before')
  fireEvent.change(input, { target: { value: 'after' } })
  return input
}

it.each(['shortcut', 'button'])('waits for a single field update before saving via %s', async (method) => {
  let finish!: (value: Workspace) => void
  vi.mocked(api.updateNoteField).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  const input = await edit()
  expect(input).toBe(document.activeElement)
  if (method === 'shortcut') shortcut()
  else await userEvent.click(screen.getByText('저장'))
  await waitFor(() => expect(api.updateNoteField).toHaveBeenCalledExactlyOnceWith('basic', 0, 0, 'after'))
  shortcut()
  expect(api.savePackage).not.toHaveBeenCalled()
  await act(async () => finish(workspace('after')))
  await waitFor(() => expect(api.savePackage).toHaveBeenCalledOnce())
  expect(api.updateNoteField).toHaveBeenCalledOnce()
  expect(screen.getByText('저장됨')).toBeTruthy()
})

it('does not persist a stale cell after failure and can retry the original draft', async () => {
  vi.mocked(api.updateNoteField).mockRejectedValueOnce(new Error('PATCH failed'))
  await edit()
  shortcut()
  await screen.findByText('PATCH failed')
  expect(api.savePackage).not.toHaveBeenCalled()
  expect(screen.getByDisplayValue('after')).toBeTruthy()
  fireEvent.click(screen.getByText('확인'))
  shortcut()
  await waitFor(() => expect(api.savePackage).toHaveBeenCalledOnce())
  expect(api.updateNoteField).toHaveBeenCalledTimes(2)
})

it('keeps the current page and draft if a field update fails while leaving', async () => {
  vi.mocked(api.updateNoteField).mockRejectedValueOnce(new Error('cannot leave'))
  await edit()
  fireEvent.click(screen.getByTitle('개요'))
  await screen.findByText('cannot leave')
  expect(screen.getByDisplayValue('after')).toBeTruthy()
})

it('respects IME composition and Escape without leaving a dirty draft', async () => {
  const input = await edit()
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true })
  expect(document.activeElement).toBe(input)
  fireEvent.keyDown(input, { key: 'Escape' })
  expect(api.updateNoteField).not.toHaveBeenCalled()
  expect(screen.getByText('before')).toBeTruthy()
  expect(screen.getByText('저장됨')).toBeTruthy()
})

it.each(['입력 TSV', '다른 이름으로 APKG 저장', '편집 프로젝트 내보내기'])('flushes the field before %s', async (label) => {
  const fetchFile = vi.fn().mockResolvedValue({ ok: true, arrayBuffer: async () => new ArrayBuffer(1) })
  vi.stubGlobal('fetch', fetchFile)
  vi.mocked(save).mockResolvedValueOnce('dest.apkg')
  await edit()
  fireEvent.click(screen.getByTitle(label))
  const copy = label === '다른 이름으로 APKG 저장'
  await waitFor(() => expect(copy ? api.copyPackage : writeFile).toHaveBeenCalledOnce())
  expect(api.updateNoteField).toHaveBeenCalledOnce()
  expect(api.updateNoteField).toHaveBeenCalledBefore(copy ? vi.mocked(api.copyPackage) : fetchFile)
  expect(screen.getByText('저장')).toBeTruthy()
  expect(api.savePackage).not.toHaveBeenCalled()
})

it('offers a first save for an unchanged project, including after cancellation', async () => {
  vi.mocked(api.status).mockResolvedValueOnce(workspace('before', true))
  vi.mocked(save).mockResolvedValueOnce(null).mockResolvedValueOnce('chosen.apkg')
  render(<App />)
  fireEvent.click(await screen.findByText('저장'))
  await waitFor(() => expect(save).toHaveBeenCalledOnce())
  expect(api.savePackage).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('저장'))
  await waitFor(() => expect(api.savePackage).toHaveBeenCalledWith('chosen.apkg'))
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ defaultPath: 'words.apkg' }))
})

it('keeps the original workspace on failed save before opening the next one', async () => {
  vi.mocked(api.savePackage).mockRejectedValueOnce(new Error('disk full'))
  vi.mocked(open).mockResolvedValueOnce('another.apkg')
  vi.mocked(api.open).mockResolvedValueOnce(workspace('new file'))
  await edit()
  fireEvent.click(screen.getByText('새 작업'))
  fireEvent.click(screen.getByText('기존 파일 불러오기'))
  fireEvent.click(screen.getByText('저장 후 계속'))
  await screen.findByText('disk full')
  expect(open).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('확인'))
  fireEvent.click(screen.getByText('저장 후 계속'))
  await waitFor(() => expect(api.open).toHaveBeenCalledWith('another.apkg'))
  expect(api.savePackage).toHaveBeenCalledTimes(2)
  expect(api.updateNoteField).toHaveBeenCalledOnce()
})

it('waits for a successful save before closing a Tauri window', async () => {
  vi.stubGlobal('__TAURI_INTERNALS__', {})
  window.localStorage.setItem('anki-helper:update-last-check', String(Date.now()))
  native.closeRequest.mockResolvedValue(() => undefined)
  vi.mocked(api.savePackage).mockRejectedValueOnce(new Error('write failed'))
  await edit()
  const preventDefault = vi.fn()
  act(() => native.closeRequest.mock.calls[0][0]({ preventDefault }))
  expect(preventDefault).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByText('저장 후 종료'))
  await screen.findByText('write failed')
  expect(native.destroy).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('확인'))
  fireEvent.click(screen.getByText('저장 후 종료'))
  await waitFor(() => expect(native.destroy).toHaveBeenCalledOnce())
  expect(api.savePackage).toHaveBeenCalledTimes(2)
})
