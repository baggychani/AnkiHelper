// @vitest-environment jsdom

import { act, cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { open } from '@tauri-apps/plugin-dialog'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { SpreadsheetImportWizard } from './SpreadsheetImportWizard'
import { api, type TablePreview } from '../api'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }))

const preview: TablePreview = {
  source_name: '新HSK_1급.xlsx',
  kind: 'xlsx',
  sheet_names: ['Sheet1'],
  selected_sheet: 'Sheet1',
  row_count: 301,
  column_count: 9,
  omitted_empty_columns: 0,
  sample_rows: [Array.from({ length: 9 }, (_, index) => `col-${index}`)],
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('SpreadsheetImportWizard layout', () => {
  it('keeps the source table pane fixed while the field list can scroll', () => {
    render(
      <SpreadsheetImportWizard
        initial={preview}
        onCancel={() => undefined}
        onSheetChange={async () => preview}
        onCreate={async () => undefined}
      />,
    )

    const dialog = screen.getByRole('dialog', { name: 'Excel에서 새 덱 만들기' })
    const source = screen.getByText('원본 데이터').closest('section')
    const config = screen.getByText('덱과 필드 확인').closest('section')
    expect(source?.parentElement?.className).toContain('overflow-hidden')
    expect(source?.parentElement?.className).not.toContain('overflow-y-auto')
    expect(source?.className).toContain('overflow-hidden')
    expect(config?.className).toContain('overflow-y-auto')
    expect(dialog.querySelector('.flex-1.overflow-y-auto')).toBeNull()
  })
})

function sheet(name: string, headers: string[]): TablePreview {
  return {
    ...preview,
    selected_sheet: name,
    source_revision: `revision-${name}`,
    sheet_names: ['단어', '뜻', '빈 시트', '  복습  단어  '],
    column_count: headers.length,
    row_count: headers.length ? 2 : 0,
    sample_rows: headers.length ? [headers, headers.map((_, index) => `값 ${index}`)] : [],
  }
}

function setup(headers = ['Word', 'Meaning']) {
  vi.mocked(open).mockResolvedValue('template.apkg')
  vi.spyOn(api, 'inspectNoteTypeSource').mockResolvedValue({
    source_name: 'template.apkg',
    source_revision: 'template-revision',
    note_types: [{
      id: 'basic', name: '단어장', template_count: 1,
      fields: [{ name: 'Word', order: 0 }, { name: 'Meaning', order: 1 }],
    }],
  })
  const change = vi.fn<(name: string) => Promise<TablePreview>>()
  const create = vi.fn().mockResolvedValue(undefined)
  render(<SpreadsheetImportWizard initial={sheet('단어', headers)} onCancel={vi.fn()} onSheetChange={change} onCreate={create} />)
  const user = userEvent.setup()
  const select = screen.getByRole('combobox', { name: '시트' }) as HTMLSelectElement
  const header = screen.getByRole('checkbox')
  const submit = screen.getByRole('button', { name: '새 덱 초안 만들기' }) as HTMLButtonElement
  const loadTemplate = () => user.click(screen.getByRole('button', { name: '노트 유형 불러오기' }))
  return { change, create, user, select, header, submit, loadTemplate }
}

describe('Excel sheet and field mapping', () => {
  it('locks submission during a switch, clears old links and rematches the new header order', async () => {
    const { change, create, user, select, header, submit, loadTemplate } = setup()
    await user.click(header)
    await loadTemplate()
    expect(screen.getByText('2개 필드 연결됨')).toBeTruthy()

    let finish!: (next: TablePreview) => void
    change.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    await user.selectOptions(select, '뜻')
    expect(select.disabled).toBe(true)
    expect(submit.disabled).toBe(true)
    await user.click(submit)
    expect(create).not.toHaveBeenCalled()
    await act(async () => finish(sheet('뜻', ['Meaning', 'Word'])))
    expect(select.value).toBe('뜻')
    expect(screen.getByText('0개 필드 연결됨')).toBeTruthy()
    expect(submit.disabled).toBe(true)

    await user.click(header)
    await user.click(submit)
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      sheetName: '뜻', firstRowIsHeader: true, fieldNames: ['Meaning', 'Word'], fieldMapping: { 0: 1, 1: 0 },
      sourceRevision: 'revision-뜻', templateSourceRevision: 'template-revision',
    }))
  })

  it('leaves duplicate headings for explicit review and protects a linked target from reassignment', async () => {
    const { user, header, submit, loadTemplate, create } = setup(['Word', 'word', 'Meaning'])
    await user.click(header)
    await loadTemplate()
    expect(screen.getByRole('alert').textContent).toContain('같은 이름')
    expect(screen.getByText('1개 필드 연결됨')).toBeTruthy()
    expect(submit.disabled).toBe(true)

    await user.click(screen.getByRole('button', { name: /엑셀 열 연결/ }))
    const dialog = within(screen.getByRole('dialog', { name: '엑셀 열 연결' }))
    await user.click(dialog.getByRole('button', { name: /열 B · word/ }))
    const occupied = dialog.getByRole('button', { name: 'Meaning 연결됨' }) as HTMLButtonElement
    expect(occupied.disabled).toBe(true)
    await user.click(occupied)
    await user.click(dialog.getByRole('button', { name: 'Word' }))
    await user.click(dialog.getByRole('button', { name: '완료' }))
    await user.click(submit)
    expect(create).toHaveBeenCalledWith(expect.objectContaining({
      fieldNames: ['Word', 'word', 'Meaning'], fieldMapping: { 1: 0, 2: 1 },
    }))
  })

  it('discards cancelled links and does not confirm duplicate headings on cancel', async () => {
    const { user, header, submit, loadTemplate } = setup(['Word', 'Word', 'Meaning'])
    await user.click(header)
    await loadTemplate()
    await user.click(screen.getByRole('button', { name: /엑셀 열 연결/ }))
    const dialog = within(screen.getByRole('dialog', { name: '엑셀 열 연결' }))
    await user.click(dialog.getByRole('button', { name: /열 A · Word/ }))
    await user.click(dialog.getByRole('button', { name: 'Word' }))
    await user.click(dialog.getByRole('button', { name: '취소' }))
    expect(screen.getByText('1개 필드 연결됨')).toBeTruthy()
    expect(submit.disabled).toBe(true)
  })

  it('retains the old preview on load failure and blocks empty and header-only sheets', async () => {
    const { change, user, select, submit, header } = setup()
    change.mockRejectedValueOnce(new Error('시트 오류'))
    await user.selectOptions(select, '뜻')
    expect(screen.getByRole('alert').textContent).toBe('시트 오류')
    expect(select.value).toBe('단어')
    change.mockResolvedValueOnce(sheet('빈 시트', []))
    await user.selectOptions(select, '빈 시트')
    expect(screen.queryByRole('alert')).toBeNull()
    expect(submit.disabled).toBe(true)
    change.mockResolvedValueOnce({ ...sheet('뜻', ['Meaning']), row_count: 1, sample_rows: [['Meaning']] })
    await user.selectOptions(select, '뜻')
    expect(submit.disabled).toBe(false)
    await user.click(header)
    expect(submit.disabled).toBe(true)
  })

  it('honors excluded columns on template selection and blocks a second create request', async () => {
    const { user, select, submit, header, loadTemplate, create } = setup()
    await user.click(header)
    await user.click(screen.getByRole('switch', { name: /열 B 사용함/ }))
    await loadTemplate()
    let finish!: () => void
    create.mockReturnValue(new Promise<void>((resolve) => { finish = resolve }))
    await user.dblClick(submit)
    expect(create).toHaveBeenCalledTimes(1)
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ fieldMapping: { 0: 0 } }))
    expect(select.disabled).toBe(true)
    await act(async () => finish())
    expect(select.disabled).toBe(false)
  })

  it('keeps the exact sheet name, rejects a fallback and allows a retry after creation fails', async () => {
    const { change, create, user, select, submit } = setup()
    const sheetName = '  복습  단어  '
    change.mockResolvedValueOnce(sheet('단어', ['Word']))
    await user.selectOptions(select, sheetName)
    expect(change).toHaveBeenCalledWith(sheetName)
    expect(screen.getByRole('alert').textContent).toContain('선택한 시트')
    expect(select.value).toBe('단어')

    change.mockResolvedValueOnce(sheet(sheetName, ['Word']))
    await user.selectOptions(select, sheetName)
    create.mockRejectedValueOnce(new Error('원본이 변경되었습니다.'))
    await user.click(submit)
    expect(screen.getByRole('alert').textContent).toBe('원본이 변경되었습니다.')
    expect(submit.disabled).toBe(false)
    await user.click(submit)
    expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ sheetName, includedColumns: [0], frontField: 0, backField: 0 }))
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
