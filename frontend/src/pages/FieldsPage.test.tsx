// @vitest-environment jsdom

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, type NoteType } from '../api'
import { FieldsPage } from './FieldsPage'

vi.mock('../api', () => ({
  api: {
    fieldContentSummary: vi.fn(),
  },
}))

const noteType: NoteType = {
  id: 'nt-1',
  name: 'Basic',
  fields: [{ name: 'Front', order: 0 }, { name: 'Back', order: 1 }],
  templates: [{ name: 'Card 1', front: '{{Front}}', back: '{{Back}}' }],
  css: '',
  notes: [['q1', 'a1'], ['q2', 'a2']],
}

const noop = {
  onRename: vi.fn(async () => undefined),
  onAdd: vi.fn(async () => undefined),
  onDelete: vi.fn(async () => undefined),
  onReorder: vi.fn(async () => undefined),
  onMove: vi.fn(async () => 0),
  onClone: vi.fn(async () => undefined),
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

it('필드 미리보기에서도 텍스트와 개별 미디어를 구별하고 클릭한 파일로 이동한다', async () => {
  const user = userEvent.setup()
  const navigate = vi.fn()
  window.addEventListener('ankihelper:navigate', navigate)
  try {
    const notes = [['소금', 'salt [sound:word.mp3]<img src="salt.png">'], ['맥주', '[sound:beer.mp3]']]
    render(<FieldsPage noteType={{ ...noteType, notes }} {...noop} />)
    const sample = within(screen.getByRole('table'))
    expect(sample.getByText('salt')).toBeTruthy()
    expect(sample.queryByText(/\[sound:/)).toBeNull()
    for (const name of ['word.mp3', 'salt.png', 'beer.mp3']) {
      await user.click(sample.getByRole('button', { name }))
      expect(sessionStorage.getItem('ankihelper:media-focus')).toBe(name)
      expect(navigate).toHaveBeenLastCalledWith(expect.objectContaining({ detail: 'media' }))
    }
  } finally {
    window.removeEventListener('ankihelper:navigate', navigate)
    sessionStorage.removeItem('ankihelper:media-focus')
  }
})

it('필드별로 같은 행에서 이름과 처음 두 노트의 예시를 확인하고 비어 있는 예시는 대시로 표시한다', () => {
  const { rerender } = render(<FieldsPage noteType={noteType} {...noop} />)
  const table = within(screen.getByRole('table', { name: '필드 구성' }))
  expect(table.getAllByRole('columnheader').map(cell => cell.textContent))
    .toEqual(['순서', '필드 이름', '예시 1', '예시 2', '관리'])
  const [, first, second] = table.getAllByRole('row')
  expect(within(first).getByDisplayValue('Front')).toBeTruthy()
  expect(within(first).getByText('q1')).toBeTruthy()
  expect(within(first).getByText('q2')).toBeTruthy()
  expect(within(second).getByDisplayValue('Back')).toBeTruthy()
  expect(within(second).getByText('a2')).toBeTruthy()
  rerender(<FieldsPage noteType={{ ...noteType, notes: [['q1', '']] }} {...noop} />)
  expect(table.getAllByText('—')).toHaveLength(3)
  rerender(<FieldsPage noteType={{ ...noteType, notes: [] }} {...noop} />)
  expect(table.getAllByText('—')).toHaveLength(4)
})

it('다른 행에 놓을 때만 한 번 이동하고 Esc나 표 밖에 놓으면 취소한다', () => {
  const fields = [...noteType.fields, { order: 2, name: 'Extra' }]
  render(<FieldsPage noteType={{ ...noteType, fields }} {...noop} />)
  const grip = screen.getAllByTitle('드래그해서 순서 변경')[0]
  const hit = vi.fn().mockReturnValue(screen.getByDisplayValue('Extra'))
  Object.defineProperty(document, 'elementFromPoint', { configurable: true, value: hit })
  const capture = vi.fn()
  grip.setPointerCapture = capture
  const pointer = { pointerId: 7, button: 0 }
  try {
    fireEvent.pointerDown(grip, pointer)
    expect(capture).toHaveBeenCalledWith(7)
    fireEvent.pointerMove(grip, pointer)
    fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.pointerUp(grip, pointer)
    hit.mockReturnValueOnce(document.body)
    fireEvent.pointerDown(grip, pointer)
    fireEvent.pointerUp(grip, pointer)
    fireEvent.pointerDown(grip, pointer)
    fireEvent.pointerMove(grip, pointer)
    fireEvent.pointerCancel(grip, pointer)
    fireEvent.pointerUp(grip, pointer)
    expect(noop.onReorder).not.toHaveBeenCalled()
    fireEvent.pointerDown(grip, pointer)
    fireEvent.pointerMove(grip, pointer)
    expect(noop.onReorder).not.toHaveBeenCalled()
    fireEvent.pointerUp(grip, pointer)
    expect(noop.onReorder).toHaveBeenCalledExactlyOnceWith(0, 2)
  } finally {
    Reflect.deleteProperty(document, 'elementFromPoint')
  }
})

it('필드 이름을 Esc로 취소하고 Enter로 적용하며 키보드로도 순서를 바꿀 수 있다', async () => {
  const user = userEvent.setup()
  render(<FieldsPage noteType={noteType} {...noop} />)
  const field = screen.getByDisplayValue('Front')
  await user.type(field, ' extra{Escape}')
  expect(noop.onRename).not.toHaveBeenCalled()
  expect(screen.getByDisplayValue('Front')).toBeTruthy()
  await user.type(field, ' side{Enter}')
  expect(noop.onRename).toHaveBeenCalledExactlyOnceWith(0, 'Front side')
  screen.getByRole('button', { name: 'Back 위로' }).focus()
  await user.keyboard('{Enter}')
  expect(noop.onReorder).toHaveBeenCalledExactlyOnceWith(1, 0)
})

const occupiedSummary = {
  field_order: 0, filled: 2, text_only: 0, media_only: 0, mixed: 2, has_mixed: true,
  destination_filled: { '1': 2 }, sample_text: 'question', sample_media: '[sound:q.mp3]',
}

it('blocks moves until the summary is loaded and then preserves payload and merge confirmation', async () => {
  let finish!: (value: typeof occupiedSummary) => void
  vi.mocked(api.fieldContentSummary).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  const user = userEvent.setup()
  const onMove = vi.fn().mockResolvedValue(2)
  render(<FieldsPage noteType={noteType} {...noop} onMove={onMove} />)
  await user.click(screen.getAllByTitle('내용 이동')[0])
  const destination = screen.getByRole('button', { name: /Back.*확인 필요/ }) as HTMLButtonElement
  expect(destination.disabled).toBe(true)
  await user.click(destination)
  expect(onMove).not.toHaveBeenCalled()
  await act(async () => finish(occupiedSummary))
  await user.click(screen.getByRole('button', { name: /Back.*기존 내용 있음/ }))
  await user.click(screen.getByRole('button', { name: /미디어만/ }))
  expect(onMove).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: '이어 붙이며 이동' }))
  expect(onMove).toHaveBeenCalledWith(0, 1, 'media')
})

it('keeps destinations disabled after a summary failure and supports retry', async () => {
  vi.mocked(api.fieldContentSummary).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(occupiedSummary)
  const user = userEvent.setup()
  const onMove = vi.fn()
  render(<FieldsPage noteType={noteType} {...noop} onMove={onMove} />)
  await user.click(screen.getAllByTitle('내용 이동')[0])
  await screen.findByRole('alert')
  expect((screen.getByRole('button', { name: /Back.*확인 필요/ }) as HTMLButtonElement).disabled).toBe(true)
  expect(onMove).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: '다시 시도' }))
  await screen.findByRole('button', { name: /Back.*기존 내용 있음/ })
  expect(screen.queryByRole('alert')).toBeNull()
})

it('ignores a previous summary after cancelling and reopening the move dialog', async () => {
  let finishOld!: (value: typeof occupiedSummary) => void
  let finishNew!: (value: typeof occupiedSummary) => void
  vi.mocked(api.fieldContentSummary)
    .mockImplementationOnce(() => new Promise((resolve) => { finishOld = resolve }))
    .mockImplementationOnce(() => new Promise((resolve) => { finishNew = resolve }))
  const user = userEvent.setup()
  render(<FieldsPage noteType={noteType} {...noop} />)
  await user.click(screen.getAllByTitle('내용 이동')[0])
  await user.click(screen.getByRole('button', { name: '취소' }))
  await user.click(screen.getAllByTitle('내용 이동')[0])
  await act(async () => finishOld(occupiedSummary))
  expect((screen.getByRole('button', { name: /Back.*확인 필요/ }) as HTMLButtonElement).disabled).toBe(true)
  await act(async () => finishNew(occupiedSummary))
  expect((screen.getByRole('button', { name: /Back.*기존 내용 있음/ }) as HTMLButtonElement).disabled).toBe(false)
})

describe('FieldsPage field editing', () => {
  it('renames a field on blur', async () => {
    const user = userEvent.setup()
    const onRename = vi.fn().mockResolvedValue(undefined)
    render(<FieldsPage noteType={noteType} {...noop} onRename={onRename} />)

    const input = screen.getByDisplayValue('Front')
    await user.clear(input)
    await user.type(input, 'Question')
    await user.tab()

    expect(onRename).toHaveBeenCalledWith(0, 'Question')
  })

  it('adds a new field from the form', async () => {
    const user = userEvent.setup()
    const onAdd = vi.fn().mockResolvedValue(undefined)
    render(<FieldsPage noteType={noteType} {...noop} onAdd={onAdd} />)

    await user.type(screen.getByPlaceholderText('새 필드 이름'), 'Extra')
    await user.click(screen.getByRole('button', { name: '필드 추가' }))

    expect(onAdd).toHaveBeenCalledWith('Extra')
  })

  it('reorders fields and disables the boundary buttons', async () => {
    const user = userEvent.setup()
    const onReorder = vi.fn().mockResolvedValue(undefined)
    render(<FieldsPage noteType={noteType} {...noop} onReorder={onReorder} />)

    const upButtons = screen.getAllByTitle('위로') as HTMLButtonElement[]
    const downButtons = screen.getAllByTitle('아래로') as HTMLButtonElement[]
    expect(upButtons[0].disabled).toBe(true) // first field can't move up
    expect(downButtons[1].disabled).toBe(true) // last field can't move down

    await user.click(downButtons[0])
    expect(onReorder).toHaveBeenCalledWith(0, 1)
  })

  it('warns how many notes are affected before deleting a field with content', async () => {
    const user = userEvent.setup()
    const onDelete = vi.fn().mockResolvedValue(undefined)
    render(<FieldsPage noteType={noteType} {...noop} onDelete={onDelete} />)

    await user.click(screen.getAllByTitle('필드 삭제')[0])
    const modalCard = (await screen.findByText('‘Front’ 필드를 삭제할까요?')).closest('div')
    expect(modalCard).toBeTruthy()
    expect(within(modalCard!).getByText(/2개 노트에 내용이 있습니다/)).toBeTruthy()

    await user.click(within(modalCard!).getByRole('button', { name: '필드 삭제' }))
    expect(onDelete).toHaveBeenCalledWith(0, 'Front')
  })

  it('does not issue a second positional delete while the first confirmation is pending', async () => {
    const user = userEvent.setup()
    let finish!: () => void
    const onDelete = vi.fn(() => new Promise<void>((resolve) => { finish = resolve }))
    render(<FieldsPage noteType={noteType} {...noop} onDelete={onDelete} />)
    await user.click(screen.getAllByTitle('필드 삭제')[0])
    const dialog = screen.getByRole('dialog')
    await user.dblClick(within(dialog).getByRole('button', { name: '필드 삭제' }))
    await user.click(within(dialog).getByRole('button', { name: '삭제 중…' }))
    expect(onDelete).toHaveBeenCalledOnce()
    expect(onDelete).toHaveBeenCalledWith(0, 'Front')
    await act(async () => finish())
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('clones the note type under the entered name', async () => {
    const user = userEvent.setup()
    const onClone = vi.fn().mockResolvedValue(undefined)
    render(<FieldsPage noteType={noteType} {...noop} onClone={onClone} />)

    await user.type(screen.getByPlaceholderText('새 노트 유형 이름'), 'Reversed')
    await user.click(screen.getByRole('button', { name: '저장' }))

    expect(onClone).toHaveBeenCalledWith('Reversed')
  })

  it('moves an empty destination\'s content immediately without an extra confirmation step', async () => {
    const user = userEvent.setup()
    vi.mocked(api.fieldContentSummary).mockResolvedValue({
      field_order: 0, filled: 2, text_only: 2, media_only: 0, mixed: 0, has_mixed: false,
      destination_filled: { '1': 0 }, sample_text: '', sample_media: '',
    })
    const onMove = vi.fn().mockResolvedValue(2)
    render(<FieldsPage noteType={noteType} {...noop} onMove={onMove} />)

    await user.click(screen.getAllByTitle('내용 이동')[0])
    await screen.findByText('‘Front’ 내용을 어디로 옮길까요?')
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Back/ }))

    await waitFor(() => expect(onMove).toHaveBeenCalledWith(0, 1, 'all'))
  })
})
