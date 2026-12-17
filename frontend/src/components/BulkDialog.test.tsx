// @vitest-environment jsdom

import { act, cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, type BulkPreview, type NoteType, type TablePreview } from '../api'
import { BulkDialog, type BulkSource } from './BulkDialog'

const type: NoteType = {
  id: '123', name: '단어장', css: '', templates: [], notes: [['book', '책', '명사']],
  fields: ['Word', '뜻', '품사'].map((name, order) => ({ name, order })),
  decks: [{ id: '123456789012345678', name: '기본' }, { id: '123456789012345679', name: '영어' }],
}
const table: TablePreview = {
  source_name: '단어.xlsx', source_revision: 'r:1', kind: 'xlsx',
  sheet_names: ['단어', '예문'], selected_sheet: '단어', omitted_empty_columns: 0, row_count: 3,
  column_count: 3, sample_rows: [['뜻', '기타', 'word'], ['도서', '1', 'book'], ['물', '2', 'water']],
}
const result: BulkPreview = {
  token: 'token', total: 2, width: 2, added: 1, updated: 1, skipped: 0, unchanged: 0, card_delta: 1, blank_delta: 0,
  changes: [
    { row: 2, status: 'update', reason: 'book', fields: [{ name: '뜻', before: '책', after: '도서' }] },
    { row: 3, status: 'add', reason: '', fields: [{ name: 'Word', before: '', after: 'water' }] },
  ],
}
const paste = { text: 'book\t도서\r\nwater\t물', column: 0, rows: [0], allow_append: true }

function setup(source: BulkSource = { path: '단어.xlsx', table }, response: BulkPreview = result) {
  const preview = vi.spyOn(api, 'previewBulk').mockResolvedValue(response)
  const apply = vi.fn<(token: string) => Promise<void>>().mockResolvedValue(undefined)
  const cancel = vi.fn()
  const inspect = vi.spyOn(api, 'inspectTable')
  const user = userEvent.setup()
  render(<BulkDialog source={source} noteType={type} onApply={apply} onCancel={cancel} />)
  return { user, preview, inspect, apply, cancel }
}

const compare = () => screen.getByRole('button', { name: '변경 미리보기' }) as HTMLButtonElement
const combo = (name: string) => screen.getByRole('combobox', { name }) as HTMLSelectElement
const checkbox = (name: string) => screen.getByRole('checkbox', { name }) as HTMLInputElement

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('existing deck table mapping', () => {
  it('matches unique names in arbitrary order, protects other fields and keeps pending choices when stepping back', async () => {
    const { user, preview, apply, cancel } = setup()
    expect(checkbox('첫 행을 열 이름으로 사용').checked).toBe(true)
    expect(checkbox('Word 기준').checked).toBe(true)
    expect(combo('품사 가져올 열').value).toBe('')
    expect(checkbox('Word 빈칸만 채우기').disabled).toBe(true)
    await user.click(checkbox('뜻 빈칸만 채우기'))
    await user.click(compare())
    expect(preview).toHaveBeenCalledWith('123', {
      path: '단어.xlsx', source_revision: 'r:1', sheet_name: '단어', first_row_is_header: true,
      mapping: { 0: 2, 1: 0 }, keys: [0], fill_only: [1], clear_blanks: false, allow_update: true, allow_add: true,
    })
    const diff = within(await screen.findByRole('table', { name: '변경 전후 비교' }))
    expect(diff.getByText('책')).toBeTruthy()
    expect(diff.getByText('도서')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '열 연결' }))
    expect(checkbox('뜻 빈칸만 채우기').checked).toBe(true)
    await user.click(screen.getByRole('button', { name: '취소' }))
    expect(cancel).toHaveBeenCalledOnce()
    expect(apply).not.toHaveBeenCalled()
  })

  it('requires explicit choices for duplicate headers, supports composite keys and guards reused columns', async () => {
    const { user, preview } = setup({ path: 'a.xlsx', table: { ...table, sample_rows: [['Word', 'word', '뜻']] } })
    expect(combo('Word 가져올 열').value).toBe('')
    expect(compare().disabled).toBe(true)
    await user.selectOptions(combo('Word 가져올 열'), '2')
    await user.click(checkbox('Word 기준'))
    expect(compare().disabled).toBe(true)
    await user.selectOptions(combo('Word 가져올 열'), '0')
    await user.click(checkbox('뜻 기준'))
    await user.click(checkbox('기존 노트 수정'))
    expect(checkbox('표가 빈칸이면 기존 값 지우기').disabled).toBe(true)
    await user.click(compare())
    expect(preview).toHaveBeenCalledWith('123', expect.objectContaining({
      mapping: { 0: 0, 1: 2 }, keys: [0, 1], allow_update: false,
    }))
  })

  it('rejects unexpected sheet fallback, recomputes mappings on success, and supports positional rows without headers', async () => {
    const sheet = '  예문   2 '
    const { user, inspect, preview } = setup({ path: 'a.xlsx', table: { ...table, sheet_names: ['단어', sheet] } })
    inspect.mockResolvedValueOnce(table).mockResolvedValueOnce({
      ...table, sheet_names: ['단어', sheet], selected_sheet: sheet, source_revision: 'r:2', sample_rows: [['book', '책', '명사']],
    })
    await user.selectOptions(combo('시트'), sheet)
    expect(screen.getByRole('alert').textContent).toContain('시트')
    expect(combo('시트').value).toBe('단어')
    await user.selectOptions(combo('시트'), sheet)
    expect(checkbox('첫 행을 열 이름으로 사용').checked).toBe(false)
    await user.click(checkbox('표가 빈칸이면 기존 값 지우기'))
    await user.click(compare())
    expect(preview).toHaveBeenCalledWith('123', expect.objectContaining({
      mapping: { 0: 0, 1: 1, 2: 2 }, first_row_is_header: false, sheet_name: sheet, source_revision: 'r:2', clear_blanks: true,
    }))
  })

  it('locks linked GUID columns and sheet, keeping update options available', async () => {
    const { user, preview } = setup({ path: 'a.xlsx', table: {
      ...table, sheet_names: ['노트', '__anki_helper_v1'], selected_sheet: '노트',
      sample_rows: [['__guid', 'Word', '뜻', '품사'], ['hidden-id', 'book', '책', '명사']],
    } })
    expect(screen.getByText(/GUID로 노트를/)).toBeTruthy()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(screen.queryByText('hidden-id')).toBeNull()
    await user.click(checkbox('뜻 빈칸만 채우기'))
    await user.click(compare())
    expect(preview).toHaveBeenCalledWith('123', expect.objectContaining({
      mapping: {}, keys: [0], fill_only: [1], sheet_name: '노트', first_row_is_header: true,
    }))
  })
})

describe('shared comparison and apply', () => {
  it('previews a paste immediately, filters without changing the applied count and refreshes the token for a new deck', async () => {
    const { user, preview, apply } = setup({ paste })
    expect(await screen.findByText(/2행 × 2열/)).toBeTruthy()
    expect(screen.getByText(/빈칸이 있으면/)).toBeTruthy()
    expect(preview).toHaveBeenCalledWith('123', { paste })
    await user.click(screen.getByRole('button', { name: '수정 1' }))
    expect(screen.queryByText('water')).toBeNull()
    expect(screen.getByText('도서')).toBeTruthy()
    preview.mockResolvedValueOnce({ ...result, token: 'next' })
    await user.selectOptions(combo('새 카드의 기본 덱'), '123456789012345679')
    expect(preview).toHaveBeenLastCalledWith('123', { paste, deck_id: '123456789012345679' })
    expect(combo('새 카드의 기본 덱').value).toBe('123456789012345679')
    let finish!: () => void
    apply.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve }))
    await user.dblClick(screen.getByRole('button', { name: '2개 반영' }))
    expect(apply).toHaveBeenCalledOnce()
    expect(apply).toHaveBeenCalledWith('next')
    expect((screen.getByRole('button', { name: '취소' }) as HTMLButtonElement).disabled).toBe(true)
    await act(async () => finish())
  })

  it('disables apply when all rows were skipped, paginates and shows exact conflict text', async () => {
    const { user } = setup({ paste }, {
      ...result, added: 0, updated: 0, skipped: 26, total: 26, changes: Array.from({ length: 26 }, (_, index) => ({
        row: index + 1, status: 'skip', reason: '충돌 ' + (index + 1), fields: [],
      })),
    })
    await screen.findByRole('table', { name: '변경 전후 비교' })
    expect(screen.queryByText('충돌 26')).toBeNull()
    await user.click(screen.getByRole('button', { name: '다음' }))
    expect(screen.getByText('충돌 26')).toBeTruthy()
    expect((screen.getByRole('button', { name: '0개 반영' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('discards stale results on apply failure and requests a fresh comparison to retry', async () => {
    const { user, apply, preview } = setup({ paste })
    apply.mockRejectedValueOnce(new Error('원본 변경'))
    await user.click(await screen.findByRole('button', { name: '2개 반영' }))
    expect(screen.getByRole('alert').textContent).toContain('원본 변경')
    expect(screen.queryByRole('button', { name: '2개 반영' })).toBeNull()
    await user.click(screen.getByRole('button', { name: '다시 비교' }))
    expect(preview).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
