// @vitest-environment jsdom

import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { NoteType, Workspace } from '../api'
import { OverviewPage } from './OverviewPage'

afterEach(() => {
  cleanup()
})

const basicType: NoteType = {
  id: 'nt-basic',
  name: 'Basic',
  fields: [{ name: 'Front', order: 0 }, { name: 'Back', order: 1 }],
  templates: [{ name: 'Card 1', front: '{{Front}}', back: '{{Back}}' }],
  css: '',
  notes: [['q1', 'a1'], ['q2', 'a2']],
}

const emptyType: NoteType = {
  id: 'nt-empty',
  name: 'Empty',
  fields: [{ name: 'Front', order: 0 }, { name: 'Back', order: 1 }],
  templates: [{ name: 'Card 1', front: '{{Front}}', back: '{{Back}}' }],
  css: '',
  notes: [],
}

const workspace: Workspace = {
  source: '/tmp/deck.apkg',
  source_name: 'deck.apkg',
  media_count: 3,
  note_types: [basicType, emptyType],
  selected_note_type_id: basicType.id,
  requires_save_as: false,
}

describe('OverviewPage counts and deletion', () => {
  it('shows the projected card count separately from notes and explains retained blank cards', () => {
    const selected: NoteType = { ...basicType, card_count: 7, blank_card_count: 2, is_cloze: true }
    render(<OverviewPage workspace={{ ...workspace, note_types: [selected, emptyType] }} selected={selected} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={vi.fn()} onMoveNotes={vi.fn()} />)
    expect(screen.getByText('노트 2개 · 카드 7개 · 필드 2개 · 빈칸 채우기')).toBeTruthy()
    expect(screen.getByText('저장 후 예상 카드').parentElement?.textContent).toContain('7')
    expect(screen.getByText(/빈 카드가 2개.*자동으로 삭제되지 않으며 기존 학습 기록도 유지/)).toBeTruthy()
  })

  it('shows zero cards without allowing deletion of a type that still has notes', () => {
    const selected = { ...basicType, card_count: 0 }
    render(<OverviewPage workspace={{ ...workspace, note_types: [selected, emptyType] }} selected={selected} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={vi.fn()} onMoveNotes={vi.fn()} />)
    expect(screen.getByText('노트 2개 · 카드 0개 · 필드 2개')).toBeTruthy()
    expect((screen.getAllByTitle('노트 유형 제거')[0] as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText(/빈 카드가/)).toBeNull()
  })

  it('only allows removing a note type with zero notes, and confirms through the app modal', async () => {
    const user = userEvent.setup()
    const onDeleteNoteType = vi.fn().mockResolvedValue(true)
    render(<OverviewPage workspace={workspace} selected={basicType} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={onDeleteNoteType} onMoveNotes={vi.fn()} />)

    const deleteButtons = screen.getAllByTitle('노트 유형 제거') as HTMLButtonElement[]
    expect(deleteButtons[0].disabled).toBe(true) // Basic still has notes
    expect(deleteButtons[1].disabled).toBe(false) // Empty has none
    expect(screen.queryByText('저장 후 예상 카드')).toBeNull()

    await user.click(deleteButtons[1])
    await screen.findByText('‘Empty’ 노트 유형을 제거할까요?')
    await user.click(screen.getByRole('button', { name: '제거' }))

    expect(onDeleteNoteType).toHaveBeenCalledWith('nt-empty')
  })
})

describe('OverviewPage move-notes flow', () => {
  async function preparePartialMove(extra: string) {
    const user = userEvent.setup()
    const onMoveNotes = vi.fn().mockResolvedValue(true)
    const source = {
      ...basicType,
      fields: [...basicType.fields, { name: 'Audio', order: 2 }, { name: 'Empty field', order: 3 }],
      notes: [['q1', 'a1', '', ''], ['q2', 'a2', extra, '']],
    }
    render(<OverviewPage workspace={{ ...workspace, note_types: [source, emptyType] }} selected={source} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={vi.fn()} onMoveNotes={onMoveNotes} />)
    await user.click(screen.getAllByTitle('노트 이동')[0])
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Empty/ }))
    expect(screen.getByText(/Anki에 이미 있는 노트는 다시 가져와도/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '노트 2개 이동' }))
    return { user, onMoveNotes }
  }

  it('lists only populated unmapped fields and waits for explicit consent before discarding them', async () => {
    const { user, onMoveNotes } = await preparePartialMove('[sound:answer.mp3]')
    const warning = screen.getByRole('dialog', { name: '연결하지 않은 필드의 내용을 삭제할까요?' })
    expect(within(warning).getByText('Audio')).toBeTruthy()
    expect(within(warning).queryByText('Empty field')).toBeNull()
    expect(onMoveNotes).not.toHaveBeenCalled()
    await user.click(within(warning).getByRole('button', { name: '취소' }))
    expect(onMoveNotes).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: '필드 연결' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '노트 2개 이동' }))
    await user.click(screen.getByRole('button', { name: '내용 삭제 후 이동' }))
    expect(onMoveNotes).toHaveBeenCalledOnce()
    expect(onMoveNotes).toHaveBeenCalledWith('nt-basic', 'nt-empty', { 0: 0, 1: 1 })
  })

  it('does not prompt for empty unmapped fields', async () => {
    const { onMoveNotes } = await preparePartialMove('')
    expect(onMoveNotes).toHaveBeenCalledOnce()
  })

  it('auto-maps same-named fields and closes the dialog after a successful move', async () => {
    const user = userEvent.setup()
    const onMoveNotes = vi.fn().mockResolvedValue(true)
    const onSelect = vi.fn()
    render(<OverviewPage workspace={workspace} selected={basicType} onPage={vi.fn()} onSelect={onSelect} onDeleteNoteType={vi.fn()} onMoveNotes={onMoveNotes} />)

    // Basic is the first row and has notes, so its move button is the enabled one.
    await user.click(screen.getAllByTitle('노트 이동')[0])
    const destinationModal = (await screen.findByText('‘Basic’ 노트를 어디로 옮길까요?')).closest('div')
    expect(destinationModal).toBeTruthy()

    // Scoped to the destination picker: the underlying note type list behind
    // it also has an "Empty" button (to select it), which would otherwise
    // make this query ambiguous.
    await user.click(within(destinationModal!).getByRole('button', { name: /Empty/ }))
    await screen.findByText('필드를 선으로 이으세요')

    // Front/Back exist on both sides with matching names, so the mapping is
    // pre-filled and the move button is enabled without drawing any lines.
    const moveButton = screen.getByRole('button', { name: '노트 2개 이동' }) as HTMLButtonElement
    expect(moveButton.disabled).toBe(false)
    await user.click(moveButton)

    expect(onMoveNotes).toHaveBeenCalledWith('nt-basic', 'nt-empty', { 0: 0, 1: 1 })
    expect(screen.queryByRole('dialog', { name: '필드 연결' })).toBeNull()
    expect(onSelect).not.toHaveBeenCalled()
  })
})
