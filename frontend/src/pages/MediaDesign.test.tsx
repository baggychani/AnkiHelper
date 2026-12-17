// @vitest-environment jsdom

import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { open } from '@tauri-apps/plugin-dialog'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type MediaItem, type Workspace } from '../api'
import { MediaPage } from './MediaPage'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('../api', () => ({ api: {
  media: vi.fn(), mediaUrl: vi.fn(), importMedia: vi.fn(), renameMedia: vi.fn(),
} }))

const image: MediaItem = { name: 'sky.png', stored_name: '0', size: 100, type: 'image' }
const workspace: Workspace = {
  source: '', source_name: '', media_count: 1, note_types: [], selected_note_type_id: null, requires_save_as: false,
}
const beforeLibrary = vi.fn()
const changed = vi.fn()

beforeEach(() => {
  vi.mocked(api.media).mockResolvedValue([image])
  beforeLibrary.mockResolvedValue(true)
  window.addEventListener('ankihelper:media-changed', changed)
})

afterEach(() => {
  window.removeEventListener('ankihelper:media-changed', changed)
  cleanup()
  vi.clearAllMocks()
})

async function start() {
  const user = userEvent.setup()
  render(<MediaPage beforeLibrary={beforeLibrary} onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
  await screen.findByText(image.name)
  return user
}

it('한 번에 여러 파일을 추가할 때 최신 디자인 참조를 반영한 뒤 자동 지정된 이름을 표시한다', async () => {
  const files = ['C:/new/text.ttf', 'C:/new/word.mp3']
  vi.mocked(open).mockResolvedValueOnce(files)
  vi.mocked(api.importMedia).mockResolvedValueOnce({ workspace, items: [
    { name: '_text.ttf', stored_name: '1', size: 10, type: 'font' },
    { name: 'word.mp3', stored_name: '2', size: 20, type: 'audio' },
  ] })
  const user = await start()
  expect(screen.queryByText('디자인용 추가')).toBeNull()
  await user.click(screen.getByRole('button', { name: '파일 추가' }))
  await screen.findByText('_text.ttf')
  expect(screen.getByText('word.mp3')).toBeTruthy()
  expect(beforeLibrary).toHaveBeenCalledBefore(vi.mocked(api.importMedia))
  expect(api.importMedia).toHaveBeenCalledExactlyOnceWith(files, false)
  expect(screen.queryByRole('button', { name: '_text.ttf 디자인용으로 지정' })).toBeNull()
})

it('선택 취소나 디자인 적용 실패 시 추가하지 않고 파일 선택을 다시 허용한다', async () => {
  vi.mocked(open).mockResolvedValueOnce(null).mockResolvedValueOnce(['C:/new/photo.png'])
  beforeLibrary.mockResolvedValueOnce(false)
  const user = await start()
  const add = screen.getByRole('button', { name: '파일 추가' })
  await user.click(add)
  expect(beforeLibrary).not.toHaveBeenCalled()
  await user.click(add)
  expect(beforeLibrary).toHaveBeenCalledTimes(1)
  expect(api.importMedia).not.toHaveBeenCalled()
  expect(add.hasAttribute('disabled')).toBe(false)
})

it('디자인용 지정을 확인한 뒤 기존 참조와 편집 초안에 적용할 이름 변경을 알린다', async () => {
  vi.mocked(api.renameMedia).mockResolvedValueOnce({
    workspace, item: { ...image, name: '_sky.png' }, old_name: 'sky.png', new_name: '_sky.png',
  })
  const user = await start()
  await user.click(screen.getByRole('button', { name: 'sky.png 디자인용으로 지정' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText('sky.png → _sky.png')).toBeTruthy()
  expect(api.renameMedia).not.toHaveBeenCalled()
  await user.click(dialog.getByRole('button', { name: '디자인용으로 지정' }))
  await screen.findByText('_sky.png')
  expect(api.renameMedia).toHaveBeenCalledExactlyOnceWith('0', '_sky.png', 'sky.png')
  expect(changed).toHaveBeenCalledWith(expect.objectContaining({
    detail: { workspace, rename: { old: 'sky.png', new: '_sky.png' } },
  }))
})

it('이름이 충돌하면 기존 미디어와 디자인을 그대로 유지한다', async () => {
  vi.mocked(api.media).mockResolvedValueOnce([image, { ...image, name: '_sky.png', stored_name: '1' }])
  vi.mocked(api.renameMedia).mockRejectedValueOnce(new Error('같은 이름의 미디어가 이미 있습니다.'))
  const user = await start()
  await user.click(screen.getByRole('button', { name: 'sky.png 디자인용으로 지정' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: '디자인용으로 지정' }))
  await screen.findByText('같은 이름의 미디어가 이미 있습니다.')
  expect(screen.getByText('sky.png')).toBeTruthy()
  expect(screen.getByText('_sky.png')).toBeTruthy()
  expect(changed).not.toHaveBeenCalled()
})
