// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { open } from '@tauri-apps/plugin-dialog'
import { request, type NoteType } from '../api'
import { AttachmentDialog } from './AttachmentDialog'

vi.mock('../api', () => ({ request: vi.fn() }))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }))

const item: NoteType = {
  id: 'hi', name: '힌디어', fields: ['단어', '음성', '표기'].map((name, order) => ({ name, order })),
  css: '', templates: [], notes: [['पैसे', '', 'paise']],
}
const preview = {
  token: 'plan', tasks: 1, characters: 4, updated: 1, unused: [],
  entries: [{ status: 'ready', row: 1, text: 'पैसे', name: 'w_hi_m_paise.mp3', reason: '새 음성' }],
}
const restored = { note_types: [item] }
const mock = vi.mocked(request)
function show(kind: 'folder' | 'speech') {
  const change = vi.fn()
  const cancel = vi.fn()
  const user = userEvent.setup()
  render(<AttachmentDialog noteType={item} tool={{ kind, rows: [0], scope: 'selected' }} onChange={change} onCancel={cancel} />)
  return { change, cancel, user }
}
afterEach(() => { cleanup(); vi.resetAllMocks(); localStorage.clear() })

it('only transmits a selected batch after review, retries failures, and applies in a separate step', async () => {
  mock.mockResolvedValueOnce({ configured: false, region: '' })
    .mockResolvedValueOnce({ configured: true, region: 'centralindia' })
    .mockResolvedValueOnce([{ name: 'hi-IN-MadhurNeural', locale: 'hi-IN', display_name: 'Madhur', gender: 'Male' }])
    .mockResolvedValueOnce(preview)
    .mockResolvedValueOnce({ remaining: 0, failed: 1, done: 0, errors: ['오류'] })
    .mockResolvedValueOnce({ remaining: 1, failed: 0, done: 0, errors: [] })
    .mockResolvedValueOnce({ remaining: 0, failed: 0, done: 1, errors: [] })
    .mockResolvedValueOnce(restored)
  const { user, change } = show('speech')
  const keyField = await screen.findByLabelText<HTMLInputElement>('Azure Speech 키')
  await user.click(keyField)
  await user.paste('  fake-secret  ')
  expect(keyField.value).toBe('•'.repeat(11))
  expect(document.body.innerHTML).not.toContain('fake-secret')
  expect(fireEvent.copy(keyField)).toBe(false)
  expect(fireEvent.cut(keyField)).toBe(false)
  expect(fireEvent.contextMenu(keyField)).toBe(false)
  expect(fireEvent.dragStart(keyField)).toBe(false)
  expect(fireEvent.keyDown(keyField, { ctrlKey: true, key: 'c' })).toBe(false)
  expect(fireEvent.keyDown(keyField, { ctrlKey: true, key: 'x' })).toBe(false)
  fireEvent.change(screen.getByLabelText('Azure 리소스 지역'), { target: { value: 'centralindia' } })
  await user.click(screen.getByText('저장하고 음성 목록 받기'))
  await screen.findByText(/Madhur/)
  expect(JSON.parse(mock.mock.calls[1][1]!.body as string)).toEqual({ key: 'fake-secret', region: 'centralindia' })
  expect(screen.queryByLabelText('Azure Speech 키')).toBeNull()
  expect(JSON.stringify(localStorage)).not.toContain('fake-secret')
  await user.selectOptions(screen.getByLabelText('파일명에 쓸 표기'), '2')
  await user.click(screen.getByText('연결 미리보기'))
  await screen.findByText('w_hi_m_paise.mp3')
  expect(mock.mock.calls.map(([url]) => url)).toEqual([
    '/api/speech/settings', '/api/speech/settings', '/api/speech/voices', '/api/note-types/hi/attachments/preview',
  ])
  const payload = JSON.parse(mock.mock.calls[3][1]!.body as string)
  expect(payload).toMatchObject({ source: 0, target: 1, label: 2, group: 'w', gender: 'm', rows: [0], policy: 'empty' })
  expect(payload).not.toHaveProperty('key')
  await user.click(screen.getByText('Azure로 전송하고 음성 생성'))
  await user.click(await screen.findByText('실패한 파일만 재시도'))
  expect(change).not.toHaveBeenCalled()
  await user.click(await screen.findByText('단어장에 반영'))
  expect(change).toHaveBeenCalledWith(restored)
  expect(mock.mock.calls.slice(4).map(([path]) => path.split('/').pop())).toEqual(['step', 'retry', 'step', 'apply'])
})

it('keeps the key masked when typing, replacing a selection, deleting and pasting a different key', async () => {
  mock.mockResolvedValueOnce({ configured: false, region: '' })
    .mockResolvedValueOnce({ configured: true, region: 'centralindia' }).mockResolvedValueOnce([])
  const { user } = show('speech')
  const field = await screen.findByLabelText<HTMLInputElement>('Azure Speech 키')
  await user.type(field, 'secret')
  expect(field.value).toBe('••••••')
  field.setSelectionRange(1, 4)
  await user.keyboard('ab{Backspace}')
  expect(field.value).toBe('••••')
  await user.paste('second')
  await user.paste('final')
  expect(field.value).toBe('•••••')
  await user.type(screen.getByLabelText('Azure 리소스 지역'), 'centralindia')
  await user.click(screen.getByText('저장하고 음성 목록 받기'))
  expect(JSON.parse(mock.mock.calls[1][1]!.body as string).key).toBe('final')
})

it('does not open a speech connection for local files and confirms discard of staged media', async () => {
  vi.mocked(open).mockResolvedValueOnce('C:\\audio')
  mock.mockResolvedValueOnce({ ...preview, unused: ['other.wav'] })
    .mockResolvedValueOnce({ remaining: 0, failed: 0, done: 1, errors: [] })
    .mockResolvedValueOnce({ cancelled: true })
  const { user, change, cancel } = show('folder')
  await user.click(screen.getByText('폴더 선택'))
  await user.click(screen.getByText('연결 미리보기'))
  await user.click(await screen.findByText('미연결 파일 1'))
  expect(screen.getByText('other.wav')).toBeTruthy()
  await user.click(screen.getByText('파일 준비'))
  await screen.findByText('단어장에 반영')
  await user.click(screen.getByText('취소'))
  expect(cancel).not.toHaveBeenCalled()
  await user.click(screen.getByText('버리고 닫기'))
  await waitFor(() => expect(cancel).toHaveBeenCalledOnce())
  expect(change).not.toHaveBeenCalled()
  expect(mock.mock.calls.map(([path]) => path.split('/').pop())).toEqual(['preview', 'step', 'cancel'])
})
