// @vitest-environment jsdom

import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { save } from '@tauri-apps/plugin-dialog'
import { writeFile } from '@tauri-apps/plugin-fs'

import { api, type MediaHealth, type MediaItem, type Workspace } from '../api'
import { MediaPage } from './MediaPage'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('@tauri-apps/plugin-fs', () => ({ writeFile: vi.fn() }))
vi.mock('../api', () => ({
  api: {
    media: vi.fn(),
    mediaUrl: vi.fn(),
    mediaHealth: vi.fn(),
    mediaHistory: vi.fn(),
    renameMedia: vi.fn(),
    deleteMedia: vi.fn(),
    deleteMediaFiles: vi.fn(),
  },
}))

const items: MediaItem[] = [
  { name: 'answer.mp3', stored_name: '0', size: 12, type: 'audio' },
  { name: 'notes.pdf', stored_name: '1', size: 24, type: 'other' },
]

const emptyHealth: MediaHealth = {
  missing: [], references: {}, unused: [], static_unreferenced: [], mapped_missing: [], case_collisions: [], unindexed_entries: [],
}

const fakeWorkspace: Workspace = {
  source: '', source_name: '', media_count: 0, note_types: [], selected_note_type_id: null, requires_save_as: false,
}

beforeEach(() => {
  vi.mocked(api.media).mockResolvedValue(items)
})

afterEach(() => {
  cleanup()
  localStorage.removeItem('ankihelper:media-page-size')
  sessionStorage.removeItem('ankihelper:media-focus')
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('MediaPage filtered exports', () => {
  it('does not write an error response to the chosen media path', async () => {
    const user = userEvent.setup()
    vi.mocked(save).mockResolvedValueOnce('audio.mp3')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, arrayBuffer: async () => new ArrayBuffer(1) }))
    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    await screen.findByText('answer.mp3')
    await user.click(screen.getAllByTitle('저장')[0])
    await screen.findByText('미디어를 불러오지 못해 파일을 저장하지 않았습니다.')
    expect(api.mediaUrl).toHaveBeenCalledWith('0', 'answer.mp3')
    expect(writeFile).not.toHaveBeenCalled()
  })

  it('checks the previous filename when renaming', async () => {
    const user = userEvent.setup()
    vi.mocked(api.renameMedia).mockRejectedValueOnce(new Error('미디어 목록이 변경되었습니다.'))
    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    await screen.findByText('answer.mp3')
    await user.click(screen.getAllByTitle('파일명 수정')[0])
    const input = screen.getByDisplayValue('answer.mp3')
    await user.clear(input)
    await user.type(input, 'a.mp3{Enter}')
    await screen.findByText('미디어 목록이 변경되었습니다.')
    expect(api.renameMedia).toHaveBeenCalledWith('0', 'a.mp3', 'answer.mp3')
  })

  it('labels a type-filtered export accurately and forwards the media type', async () => {
    const user = userEvent.setup()
    const onExport = vi.fn()
    render(<MediaPage onExport={onExport} onExportSelected={vi.fn()} notify={vi.fn()} />)

    await screen.findByText('answer.mp3')
    expect(screen.getByRole('button', { name: '전체 추출' })).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '음성 1' }))
    await user.click(screen.getByRole('button', { name: '음성 추출' }))

    expect(onExport).toHaveBeenCalledWith('audio')
  })

  it('exposes the other-media filter and exports that category', async () => {
    const user = userEvent.setup()
    const onExport = vi.fn()
    render(<MediaPage onExport={onExport} onExportSelected={vi.fn()} notify={vi.fn()} />)

    await screen.findByText('notes.pdf')
    await user.click(screen.getByRole('button', { name: '기타 1' }))
    await user.click(screen.getByRole('button', { name: '기타 추출' }))

    expect(screen.getByText('notes.pdf')).toBeTruthy()
    expect(screen.queryByText('answer.mp3')).toBeNull()
    expect(onExport).toHaveBeenCalledWith('other')
  })
})

describe('MediaPage delete confirmation', () => {
  it('confirms deletion through the app modal instead of a native window.confirm', async () => {
    const user = userEvent.setup()
    const confirmSpy = vi.spyOn(window, 'confirm')
    vi.mocked(api.mediaHealth).mockResolvedValue(emptyHealth)
    vi.mocked(api.deleteMedia).mockResolvedValue({ workspace: fakeWorkspace })

    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    await screen.findByText('answer.mp3')

    await user.click(screen.getByRole('button', { name: 'answer.mp3 삭제' }))

    const modalCard = (await screen.findByText("'answer.mp3'을(를) 제거할까요?")).closest('div')
    expect(modalCard).toBeTruthy()
    expect(confirmSpy).not.toHaveBeenCalled()

    await user.click(within(modalCard!).getByRole('button', { name: '삭제' }))

    expect(api.deleteMedia).toHaveBeenCalledWith('0', false, 'answer.mp3')
    expect(confirmSpy).not.toHaveBeenCalled()
    await screen.findByText('notes.pdf')
    expect(screen.queryByText('answer.mp3')).toBeNull()
  })

  it('미디어 삭제 이력은 입력창과 확인창을 제외하고 단축키와 버튼으로 동작한다', async () => {
    const user = userEvent.setup()
    const entry = { token: 'one', count: 2 }
    const history = { undo: entry, redo: null }
    const afterUndo = { undo: null, redo: { ...entry, token: 'two' } }
    const props = { onExport: vi.fn(), onExportSelected: vi.fn(), notify: vi.fn() }
    vi.mocked(api.media).mockResolvedValueOnce([])
    vi.mocked(api.mediaHealth).mockResolvedValue(emptyHealth)
    vi.mocked(api.mediaHistory)
      .mockResolvedValueOnce({ workspace: { ...fakeWorkspace, media_history: afterUndo }, items })
      .mockResolvedValueOnce({ workspace: { ...fakeWorkspace, media_history: history }, items: [] })
    const view = render(<MediaPage {...props} history={history} />)
    const undo = await screen.findByRole('button', { name: '미디어 삭제 취소' })
    await user.click(screen.getByLabelText('파일명 검색'))
    await user.keyboard('{Control>}z{/Control}')
    expect(api.mediaHistory).not.toHaveBeenCalled()
    undo.focus()
    await user.keyboard('{Control>}z{/Control}')
    await screen.findByText('answer.mp3')
    expect(api.mediaHistory).toHaveBeenCalledWith('undo', 'one')
    view.rerender(<MediaPage {...props} history={afterUndo} />)
    await user.click(screen.getByRole('button', { name: 'answer.mp3 삭제' }))
    await screen.findByRole('dialog')
    await user.keyboard('{Control>}y{/Control}')
    expect(api.mediaHistory).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: '취소' }))
    await user.click(screen.getByRole('button', { name: '미디어 삭제 다시 실행' }))
    expect(api.mediaHistory).toHaveBeenLastCalledWith('redo', 'two')
    expect(screen.queryByText('answer.mp3')).toBeNull()
    expect(screen.queryByText('notes.pdf')).toBeNull()
  })

  it('warns before a forced delete when the file is still referenced', async () => {
    const user = userEvent.setup()
    vi.mocked(api.mediaHealth).mockResolvedValue({
      ...emptyHealth,
      references: { 'answer.mp3': [{ filename: 'answer.mp3', location: '카드 1 앞면', source: 'field', card: '카드 1', side: 'front' }] },
    })
    vi.mocked(api.deleteMedia).mockResolvedValue({ workspace: fakeWorkspace })

    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    await screen.findByText('answer.mp3')

    await user.click(screen.getByRole('button', { name: 'answer.mp3 삭제' }))
    await screen.findByText(/카드 1 앞면/)

    const modalCard = (await screen.findByText("'answer.mp3'을(를) 제거할까요?")).closest('div')
    await user.click(within(modalCard!).getByRole('button', { name: '삭제' }))

    expect(api.deleteMedia).toHaveBeenCalledWith('0', true, 'answer.mp3')
  })

  it('identifies each selected file by the ID and displayed name', async () => {
    const user = userEvent.setup()
    vi.mocked(api.mediaHealth).mockResolvedValue(emptyHealth)
    vi.mocked(api.deleteMediaFiles).mockResolvedValue({ workspace: fakeWorkspace })
    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    await user.click(await screen.findByRole('checkbox', { name: '전체 선택' }))
    await user.click(screen.getByRole('button', { name: '선택 항목 삭제' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '삭제' }))
    expect(api.deleteMediaFiles).toHaveBeenCalledWith(['0', '1'], false, { 0: 'answer.mp3', 1: 'notes.pdf' })
  })

  it('releases the selection after cancelling or deleting one selected file', async () => {
    const user = userEvent.setup()
    const exportSelection = vi.fn()
    vi.mocked(api.mediaHealth).mockResolvedValue(emptyHealth)
    vi.mocked(api.deleteMedia).mockResolvedValue({ workspace: fakeWorkspace })
    render(<MediaPage onExport={vi.fn()} onExportSelected={exportSelection} notify={vi.fn()} />)
    const file = await screen.findByRole('checkbox', { name: 'answer.mp3 선택' })
    file.focus()
    await user.keyboard(' ')
    expect((screen.getByRole('checkbox', { name: '전체 선택' }) as HTMLInputElement).indeterminate).toBe(true)
    await user.click(screen.getByRole('button', { name: '선택 항목 삭제' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '취소' }))
    await user.click(screen.getByRole('button', { name: '선택 항목 추출' }))
    expect(exportSelection).toHaveBeenCalledWith(['0'])
    expect(api.deleteMedia).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '선택 항목 삭제' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '삭제' }))
    await user.click(screen.getByRole('checkbox', { name: 'notes.pdf 선택' }))
    await user.click(screen.getByRole('button', { name: '선택 항목 추출' }))
    expect(exportSelection).toHaveBeenLastCalledWith(['1'])
  })

  it('names controls by file, restores focus on Escape and explains each side without color', async () => {
    const user = userEvent.setup()
    vi.mocked(api.mediaHealth).mockResolvedValue({
      ...emptyHealth,
      references: { 'answer.mp3': [{ filename: 'answer.mp3', location: '카드 1 앞면', source: 'template', card: '카드 1', side: 'front' }] },
    })
    render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    const rename = await screen.findByRole('button', { name: 'answer.mp3 파일명 수정' })
    rename.focus()
    await user.keyboard('{Enter}')
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'answer.mp3 새 파일명' }))
    await user.keyboard('test{Escape}')
    expect(document.activeElement).toBe(rename)
    expect(api.renameMedia).not.toHaveBeenCalled()
    screen.getByRole('button', { name: 'answer.mp3 사용처 보기' }).focus()
    await user.keyboard('{Enter}')
    const dialog = within(await screen.findByRole('dialog', { name: 'answer.mp3 사용처' }))
    expect(dialog.getByText('앞면 사용')).toBeTruthy()
    expect(dialog.getByText('뒷면 미사용')).toBeTruthy()
  })

  it('pages by number, remembers the page size and opens a linked file on its own page', async () => {
    const user = userEvent.setup()
    const many = Array.from({ length: 201 }, (_, i) => ({ ...items[1], name: `file-${i}.pdf`, stored_name: String(i) }))
    vi.mocked(api.media).mockResolvedValue(many)
    const open = () => render(<MediaPage onExport={vi.fn()} onExportSelected={vi.fn()} notify={vi.fn()} />)
    const first = open()
    const size = await screen.findByLabelText('페이지당 표시 수') as HTMLSelectElement
    expect(size.value).toBe('80')
    await user.selectOptions(size, '20')
    expect(screen.queryByText('file-20.pdf')).toBeNull()
    const nav = within(screen.getByRole('navigation', { name: '미디어 목록 페이지' }))
    const list = screen.getByText('file-0.pdf').closest('.overflow-y-auto')!
    list.scrollTop = 200
    await user.click(nav.getByRole('button', { name: '5페이지' }))
    expect(list.scrollTop).toBe(0)
    expect(screen.getByText('file-80.pdf')).toBeTruthy()
    expect(nav.getByRole('button', { current: 'page' }).textContent).toBe('5')
    await user.click(nav.getByRole('button', { name: '11페이지' }))
    expect(screen.getByText('file-200.pdf')).toBeTruthy()
    expect((nav.getByRole('button', { name: '다음' }) as HTMLButtonElement).disabled).toBe(true)
    expect(api.media).toHaveBeenCalledTimes(1)
    first.unmount()

    sessionStorage.setItem('ankihelper:media-focus', 'file-49.pdf')
    open()
    await screen.findByText('file-49.pdf')
    expect((screen.getByLabelText('페이지당 표시 수') as HTMLSelectElement).value).toBe('20')
    expect(screen.getByLabelText('3페이지').getAttribute('aria-current')).toBe('page')
  })

  it('limits rendered rows while retaining selection across pages and filters', async () => {
    const user = userEvent.setup()
    const onExportSelected = vi.fn()
    const many = Array.from({ length: 85 }, (_, i) => ({ ...items[1], name: `file-${i}.pdf`, stored_name: String(i) }))
    vi.mocked(api.media).mockResolvedValueOnce(many)
    render(<MediaPage onExport={vi.fn()} onExportSelected={onExportSelected} notify={vi.fn()} />)
    await screen.findByText('file-0.pdf')
    expect(screen.queryByText('file-84.pdf')).toBeNull()
    await user.click(screen.getByRole('checkbox', { name: '전체 선택' }))
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect((screen.getByRole('checkbox', { name: 'file-84.pdf 선택' }) as HTMLInputElement).checked).toBe(true)
    await user.type(screen.getByRole('textbox', { name: '파일명 검색' }), '84')
    expect(screen.getByText(/숨겨진 선택 84개/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '선택 항목 추출' }))
    expect(onExportSelected).toHaveBeenCalledWith(many.map((item) => item.stored_name))
  })
})
