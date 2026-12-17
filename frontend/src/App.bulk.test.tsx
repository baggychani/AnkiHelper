// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { open, save } from '@tauri-apps/plugin-dialog'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { api, CardRemovalError, type Workspace } from './api'

vi.mock('@tauri-apps/api/window', () => ({
  getCurrentWindow: () => ({ onDragDropEvent: vi.fn().mockResolvedValue(() => undefined) }),
}))
vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn(), save: vi.fn() }))
vi.mock('./api', async (importOriginal) => ({ ...await importOriginal<typeof import('./api')>(), api: {
  ready: vi.fn().mockResolvedValue(undefined), status: vi.fn(), preview: vi.fn(),
  inspectTable: vi.fn(), previewBulk: vi.fn(), applyBulk: vi.fn(), bulkHistory: vi.fn(),
  exportLinked: vi.fn(), updateNoteField: vi.fn(), editRows: vi.fn(), savePackage: vi.fn(),
} }))

function workspace(meaning: string, bulk_history?: Workspace['bulk_history']): Workspace {
  return {
    source: 'words.apkg', source_name: 'words.apkg', selected_note_type_id: 'basic',
    media_count: 0, requires_save_as: false, bulk_history,
    note_types: [{
      id: 'basic', name: '단어장', css: '', fields: [{ name: '단어', order: 0 }, { name: '뜻', order: 1 }],
      templates: [{ name: 'Card', front: '{{단어}}', back: '{{뜻}}' }], notes: [['book', meaning]],
    }],
  }
}

async function start() {
  vi.mocked(api.status).mockResolvedValue(workspace('책'))
  vi.mocked(api.preview).mockResolvedValue({ html: '', cloze_ordinals: [], cloze_ordinal: 0 })
  vi.mocked(api.previewBulk).mockResolvedValue({
    token: 'reviewed', total: 1, added: 0, updated: 1, unchanged: 0, skipped: 0, card_delta: 0, blank_delta: 0,
    changes: [{ row: 2, status: 'update', reason: 'book', fields: [{ name: '뜻', before: '책', after: '도서' }] }],
  })
  const user = userEvent.setup()
  render(<App />)
  await screen.findByTitle('words.apkg')
  await user.click(screen.getByTitle('카드 데이터'))
  return user
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  window.localStorage.clear()
})

it('stages a reviewed Excel update, keeps native editor undo, and supports bulk undo/redo before Ctrl+S', async () => {
  const user = await start()
  vi.mocked(open).mockResolvedValueOnce('어휘.xlsx')
  vi.mocked(api.inspectTable).mockResolvedValueOnce({
    source_name: '어휘.xlsx', source_revision: '1:25:99999999999999999', kind: 'xlsx',
    selected_sheet: 'Sheet1', sheet_names: ['Sheet1'], row_count: 2, column_count: 2,
    omitted_empty_columns: 0, sample_rows: [['뜻', '단어'], ['도서', 'book']],
  })
  const staged = workspace('도서', { undo: true, redo: false })
  vi.mocked(api.applyBulk).mockResolvedValueOnce(staged)
  vi.mocked(api.bulkHistory).mockResolvedValueOnce(workspace('책', { undo: false, redo: true })).mockResolvedValueOnce(staged)
  vi.mocked(api.savePackage).mockResolvedValueOnce({ workspace: workspace('도서'), saved_to: 'words.apkg', backup: null })
  await user.click(screen.getByText('엑셀 반영'))
  await user.click(await screen.findByText('변경 미리보기'))
  expect(api.previewBulk).toHaveBeenCalledWith('basic', expect.objectContaining({
    path: '어휘.xlsx', source_revision: '1:25:99999999999999999', sheet_name: 'Sheet1',
    mapping: { 0: 1, 1: 0 }, keys: [0], clear_blanks: false,
  }))
  expect(api.applyBulk).not.toHaveBeenCalled()
  await user.click(await screen.findByText('1개 반영'))
  expect(api.applyBulk).toHaveBeenCalledExactlyOnceWith('basic', 'reviewed')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('저장')).toBeTruthy()
  await user.dblClick(screen.getByText('도서'))
  expect(fireEvent.keyDown(screen.getByDisplayValue('도서'), { key: 'z', ctrlKey: true })).toBe(true)
  expect(api.bulkHistory).not.toHaveBeenCalled()
  await user.keyboard('{Escape}{Control>}z{/Control}')
  await screen.findByText('책')
  expect(api.bulkHistory).toHaveBeenCalledExactlyOnceWith('basic', 'undo')
  await user.keyboard('{Control>}{Shift>}z{/Shift}{/Control}')
  await screen.findByText('도서')
  expect(api.bulkHistory).toHaveBeenLastCalledWith('basic', 'redo')
  expect(api.savePackage).not.toHaveBeenCalled()
  await user.keyboard('{Control>}s{/Control}')
  await screen.findByText('저장됨')
  expect(api.savePackage).toHaveBeenCalledOnce()
  expect((screen.getByLabelText('노트 편집 실행 취소') as HTMLButtonElement).disabled).toBe(true)
})

it('enables undo after committing a compact cell edit and supports Ctrl+Y', async () => {
  const user = await start()
  vi.mocked(api.updateNoteField).mockResolvedValueOnce({
    note_type_id: 'basic', note_index: 0, field_order: 1, value: '도서', card_delta: 0, blank_delta: 0,
  })
  vi.mocked(api.bulkHistory).mockResolvedValueOnce(workspace('책', { undo: false, redo: true }))
    .mockResolvedValueOnce(workspace('도서', { undo: true, redo: false }))
  await user.dblClick(screen.getByText('책'))
  fireEvent.change(screen.getByDisplayValue('책'), { target: { value: '도서' } })
  await user.keyboard('{Enter}')
  await screen.findByText('도서')
  await user.keyboard('{Control>}z{/Control}')
  await screen.findByText('책')
  await user.keyboard('{Control>}y{/Control}')
  await screen.findByText('도서')
  expect(api.bulkHistory).toHaveBeenLastCalledWith('basic', 'redo')
})

it('keeps the checked row on cancellation and only confirms the reviewed deletion', async () => {
  const user = await start()
  const prompt = new CardRemovalError({
    code: 'card_removal', token: 'approved', cards: 2, notes: 1, reviews: 9, reviewed_cards: 1, templates: [], backup: true,
  })
  const next = workspace('책', { undo: true, redo: false })
  next.note_types[0].notes = []
  next.recovery_path = 'before.apkg'
  vi.mocked(api.editRows).mockRejectedValueOnce(prompt).mockRejectedValueOnce(prompt).mockResolvedValueOnce(next)
  vi.mocked(api.bulkHistory).mockResolvedValueOnce(workspace('책', { undo: false, redo: true }))
  await user.click(screen.getByLabelText('노트 1 선택'))
  await user.click(screen.getByText('삭제'))
  await screen.findByText('삭제할 복습 기록 9건')
  await user.click(screen.getByText('취소'))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(api.editRows).toHaveBeenCalledTimes(1)
  expect((screen.getByLabelText('노트 1 선택') as HTMLInputElement).checked).toBe(true)
  await user.click(screen.getByText('삭제'))
  await user.click(await screen.findByText('노트 삭제'))
  expect(api.editRows).toHaveBeenLastCalledWith('basic', { action: 'delete', rows: [0] }, 'approved')
  await screen.findByDisplayValue('before.apkg')
  expect(screen.queryByText('book')).toBeNull()
  await user.click(screen.getByText('확인'))
  await user.keyboard('{Control>}z{/Control}')
  await screen.findByText('book')
  expect(api.savePackage).not.toHaveBeenCalled()
})

it('previews a meaning prefix removal, allows revising, and applies only the reviewed plan', async () => {
  const user = await start()
  vi.mocked(api.applyBulk).mockResolvedValueOnce(workspace('도서', { undo: true, redo: false }))
  await user.click(screen.getByText('찾기·바꾸기'))
  await user.selectOptions(screen.getByLabelText('대상 열'), '1')
  await user.selectOptions(screen.getByLabelText('일치 조건'), 'prefix')
  await user.type(screen.getByLabelText('찾을 내용'), '①')
  await user.click(screen.getByText('변경 미리보기'))
  expect(api.previewBulk).toHaveBeenCalledWith('basic', { replace: {
    rows: [0], column: 1, mode: 'prefix', find: '①', replacement: '', case_sensitive: true,
  } })
  await user.click(await screen.findByText('조건 수정'))
  expect(screen.getByDisplayValue('①')).toBeTruthy()
  expect(api.applyBulk).not.toHaveBeenCalled()
  await user.click(screen.getByText('변경 미리보기'))
  await user.click(await screen.findByText('1개 반영'))
  expect(api.applyBulk).toHaveBeenCalledExactlyOnceWith('basic', 'reviewed')
  await screen.findByText('도서')
})

it('confirms subdeck creation and tags for selected notes together, then undoes once', async () => {
  const user = await start()
  vi.mocked(api.previewBulk).mockResolvedValueOnce({
    token: 'organize', total: 1, added: 0, updated: 1, unchanged: 0, skipped: 0, card_delta: 0, blank_delta: 0,
    created_decks: ['힌디어', '힌디어::동사'], moved_cards: 2, changes: [
      { row: 1, status: 'update', reason: 'book', fields: [{ name: '태그', before: '', after: '기말고사' }] },
    ],
  })
  const organized = workspace('책', { undo: true, redo: false })
  organized.note_types[0].tags = [['기말고사']]
  organized.note_types[0].row_decks = [['힌디어::동사']]
  vi.mocked(api.applyBulk).mockResolvedValueOnce(organized)
  vi.mocked(api.bulkHistory).mockResolvedValueOnce(workspace('책', { undo: false, redo: true }))
  await user.click(screen.getByLabelText('노트 1 선택'))
  await user.click(screen.getByText('덱·태그'))
  expect(screen.getByText(/선택한 노트 1개/)).toBeTruthy()
  await user.type(screen.getByLabelText('이동할 덱'), '힌디어::동사')
  await user.type(screen.getByLabelText('추가할 태그'), '기말고사 수업')
  await user.type(screen.getByLabelText('제거할 태그'), '중간고사')
  await user.click(screen.getByText('변경 미리보기'))
  expect(api.previewBulk).toHaveBeenCalledWith('basic', { organize: {
    deck: '힌디어::동사', rows: [0], add_tags: ['기말고사', '수업'], remove_tags: ['중간고사'],
  } })
  expect(await screen.findByText(/새로 만들 덱 · 힌디어, 힌디어::동사/)).toBeTruthy()
  expect(screen.getByText('이동할 카드 2장')).toBeTruthy()
  await user.click(screen.getByText('1개 반영'))
  expect(api.applyBulk).toHaveBeenCalledExactlyOnceWith('basic', 'organize')
  await user.keyboard('{Control>}z{/Control}')
  expect(api.bulkHistory).toHaveBeenCalledExactlyOnceWith('basic', 'undo')
})

it('cancels a grid paste without changing the workspace or saving', async () => {
  const user = await start()
  await user.click(screen.getByText('책'))
  await user.paste('도서')
  await screen.findByRole('table', { name: '변경 전후 비교' })
  expect(api.previewBulk).toHaveBeenCalledWith('basic', { paste: { column: 1, rows: [0], text: '도서', allow_append: true } })
  await user.click(screen.getByText('취소'))
  expect(screen.getByText('책')).toBeTruthy()
  expect(screen.queryByText('도서')).toBeNull()
  expect(screen.getByText('저장됨')).toBeTruthy()
  expect(api.applyBulk).not.toHaveBeenCalled()
  expect(api.savePackage).not.toHaveBeenCalled()
})

it('flushes the current cell before exporting linked Excel without writing the APKG', async () => {
  const user = await start()
  vi.mocked(save).mockResolvedValueOnce('편집용.xlsx')
  vi.mocked(api.updateNoteField).mockResolvedValueOnce(workspace('도서'))
  vi.mocked(api.exportLinked).mockResolvedValueOnce({ saved_to: '편집용.xlsx' })
  await user.dblClick(screen.getByText('책'))
  fireEvent.change(screen.getByDisplayValue('책'), { target: { value: '도서' } })
  await user.click(screen.getByText('편집용 엑셀'))
  await waitFor(() => expect(api.exportLinked).toHaveBeenCalledWith('basic', '편집용.xlsx'))
  expect(api.updateNoteField).toHaveBeenCalledBefore(vi.mocked(api.exportLinked))
  expect(api.savePackage).not.toHaveBeenCalled()
})
