// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { open } from '@tauri-apps/plugin-dialog'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type Workspace } from '../api'
import { library, matchReplacementFiles, renamed, sortedFiles, type LibraryItem } from './mediaLibrary'
import { MediaPage } from './MediaPage'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('@tauri-apps/plugin-fs', () => ({ writeFile: vi.fn() }))
vi.mock('../api', () => ({ api: { media: vi.fn(), mediaUrl: vi.fn() } }))

const files: LibraryItem[] = [
  { stored_name: '1', name: 'a.wav', type: 'audio', duration: 0.5, size: 8 },
  { stored_name: '2', name: 'b.wav', type: 'audio', duration: 0.5, size: 8 },
  { stored_name: '3', name: 'c.png', type: 'image', width: 20, height: 40, size: 44 },
]
const workspace: Workspace = {
  source: '', source_name: '', media_count: 2, note_types: [], selected_note_type_id: null, requires_save_as: false,
}
const beforeLibrary = vi.fn()
const notify = vi.fn()

beforeEach(() => {
  beforeLibrary.mockResolvedValue(true)
  vi.mocked(api.media).mockResolvedValue(files)
  vi.spyOn(library, 'inspect').mockResolvedValue({ items: files, groups: [['1', '2']] })
  vi.spyOn(library, 'preview').mockResolvedValue({ token: 'reviewed', changes: [
    { name: 'a.wav', target: 'b.wav', size: 8, new_size: 8, references: 3 },
  ] })
  vi.spyOn(library, 'apply').mockResolvedValue({ workspace, items: files.slice(1) })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

async function start(checked = false) {
  const user = userEvent.setup()
  render(<MediaPage beforeLibrary={beforeLibrary} onExport={vi.fn()} onExportSelected={vi.fn()} notify={notify} />)
  const boxes = await screen.findAllByRole('checkbox')
  if (checked) await user.click(boxes[1])
  await user.click(screen.getByText('파일 정보·일괄 관리'))
  await screen.findByLabelText('파일 정렬')
  return user
}

it('inspects decoded metadata only after flushing edits, then reviews a chosen duplicate before applying', async () => {
  const user = await start()
  expect(beforeLibrary).toHaveBeenCalledBefore(vi.mocked(library.inspect))
  expect(screen.getByText('20 × 40 px')).toBeTruthy()
  expect(screen.getAllByText('0.5초')).toHaveLength(2)
  await user.selectOptions(screen.getByLabelText('파일 정렬'), 'duration')
  await user.click(screen.getByText('중복 통합 (1)'))
  await user.selectOptions(screen.getByLabelText('그룹 1 남길 파일'), 'b.wav')
  await user.click(screen.getByText('변경 미리보기 (1)'))
  const change = { action: 'merge', names: { '1': 'a.wav' }, targets: { '1': 'b.wav' } }
  expect(library.preview).toHaveBeenCalledExactlyOnceWith(change)
  expect(library.apply).not.toHaveBeenCalled()
  expect(await screen.findByText('3곳')).toBeTruthy()
  await user.click(screen.getByText('1개 반영'))
  expect(library.apply).toHaveBeenCalledExactlyOnceWith(change, 'reviewed')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(screen.queryByText('a.wav')).toBeNull()
  expect(notify).toHaveBeenCalledOnce()
})

it('only includes checked files in the rename preview and leaves all names unchanged on cancel', async () => {
  const user = await start(true)
  await user.click(screen.getByRole('button', { name: '이름 변경' }))
  await user.type(screen.getByLabelText('앞에 붙이기'), '힌디어-')
  await user.click(screen.getByText('변경 미리보기 (1)'))
  expect(library.preview).toHaveBeenCalledExactlyOnceWith({
    action: 'rename', names: { '1': 'a.wav' }, targets: { '1': '힌디어-a.wav' },
  })
  await user.click(await screen.findByText('취소'))
  expect(library.apply).not.toHaveBeenCalled()
  expect(screen.getByText('a.wav')).toBeTruthy()
})

it('previews only unambiguous replacements and reports stale files without applying', async () => {
  const user = await start()
  await user.click(screen.getByRole('button', { name: '파일 교체' }))
  vi.mocked(open).mockResolvedValueOnce(['C:/new/a.wav', 'C:/new/x.wav'])
  await user.click(screen.getByText('교체할 원본 선택'))
  expect(await screen.findByText(/교체 제외.*b.wav.*c.png/)).toBeTruthy()
  expect(screen.getByText(/사용하지 않는 원본.*x.wav/)).toBeTruthy()
  await user.click(screen.getByText('변경 미리보기 (1)'))
  expect(library.preview).toHaveBeenCalledExactlyOnceWith({
    action: 'replace', names: { '1': 'a.wav' }, targets: { '1': 'C:/new/a.wav' },
  })
  vi.mocked(library.apply).mockRejectedValueOnce(new Error('원본이 변경되었습니다.'))
  await user.click(await screen.findByText('1개 반영'))
  expect((await screen.findByRole('alert')).textContent).toBe('원본이 변경되었습니다.')
  expect(notify).not.toHaveBeenCalled()
})

it('sorts without mutating the original list, preserves prefixes and rejects ambiguous matches', () => {
  expect(sortedFiles(files, 'size')[0].name).toBe('c.png')
  expect(sortedFiles(files, 'pixels')[0].name).toBe('c.png')
  expect(sortedFiles(files, 'duration')[0].name).toBe('a.wav')
  expect(files[0].name).toBe('a.wav')
  expect(renamed('_old.name.ttf', { find: 'old', replacement: 'new', prefix: 'a', suffix: '-2' })).toBe('_anew.name-2.ttf')
  expect(matchReplacementFiles(files, ['C:\\x\\a.wav', 'D:\\y\\a.wav', 'C:\\x\\B.WAV']).targets)
    .toEqual({ '2': 'C:\\x\\B.WAV' })
})
