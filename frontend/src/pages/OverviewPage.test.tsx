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

describe('OverviewPage note type deletion', () => {
  it('only allows removing a note type with zero cards, and confirms through the app modal', async () => {
    const user = userEvent.setup()
    const onDeleteNoteType = vi.fn().mockResolvedValue(true)
    render(<OverviewPage workspace={workspace} selected={basicType} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={onDeleteNoteType} onMoveNotes={vi.fn()} />)

    const deleteButtons = screen.getAllByTitle('노트 유형 제거') as HTMLButtonElement[]
    expect(deleteButtons[0].disabled).toBe(true) // Basic still has cards
    expect(deleteButtons[1].disabled).toBe(false) // Empty has none

    await user.click(deleteButtons[1])
    await screen.findByText('‘Empty’ 노트 유형을 제거할까요?')
    await user.click(screen.getByRole('button', { name: '제거' }))

    expect(onDeleteNoteType).toHaveBeenCalledWith('nt-empty')
  })
})

describe('OverviewPage move-cards flow', () => {
  async function preparePartialMove(extra: string) {
    const user = userEvent.setup()
    const onMoveNotes = vi.fn().mockResolvedValue(undefined)
    const source = {
      ...basicType,
      fields: [...basicType.fields, { name: 'Audio', order: 2 }, { name: 'Empty field', order: 3 }],
      notes: [['q1', 'a1', '', ''], ['q2', 'a2', extra, '']],
    }
    render(<OverviewPage workspace={{ ...workspace, note_types: [source, emptyType] }} selected={source} onPage={vi.fn()} onSelect={vi.fn()} onDeleteNoteType={vi.fn()} onMoveNotes={onMoveNotes} />)
    await user.click(screen.getAllByTitle('카드 이동')[0])
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: /Empty/ }))
    await user.click(screen.getByRole('button', { name: '2개 카드 이동' }))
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
    await user.click(screen.getByRole('button', { name: '2개 카드 이동' }))
    await user.click(screen.getByRole('button', { name: '내용 삭제 후 이동' }))
    expect(onMoveNotes).toHaveBeenCalledOnce()
    expect(onMoveNotes).toHaveBeenCalledWith('nt-basic', 'nt-empty', { 0: 0, 1: 1 })
  })

  it('does not prompt for empty unmapped fields', async () => {
    const { onMoveNotes } = await preparePartialMove('')
    expect(onMoveNotes).toHaveBeenCalledOnce()
  })

  it('auto-maps same-named fields and moves cards to the chosen destination', async () => {
    const user = userEvent.setup()
    const onMoveNotes = vi.fn().mockResolvedValue(undefined)
    const onSelect = vi.fn()
    render(<OverviewPage workspace={workspace} selected={basicType} onPage={vi.fn()} onSelect={onSelect} onDeleteNoteType={vi.fn()} onMoveNotes={onMoveNotes} />)

    // Basic is the first row and has cards, so its move button is the enabled one.
    await user.click(screen.getAllByTitle('카드 이동')[0])
    const destinationModal = (await screen.findByText('‘Basic’ 카드를 어디로 옮길까요?')).closest('div')
    expect(destinationModal).toBeTruthy()

    // Scoped to the destination picker: the underlying note type list behind
    // it also has an "Empty" button (to select it), which would otherwise
    // make this query ambiguous.
    await user.click(within(destinationModal!).getByRole('button', { name: /Empty/ }))
    await screen.findByText('필드를 선으로 이으세요')

    // Front/Back exist on both sides with matching names, so the mapping is
    // pre-filled and the move button is enabled without drawing any lines.
    const moveButton = screen.getByRole('button', { name: '2개 카드 이동' }) as HTMLButtonElement
    expect(moveButton.disabled).toBe(false)
    await user.click(moveButton)

    expect(onMoveNotes).toHaveBeenCalledWith('nt-basic', 'nt-empty', { 0: 0, 1: 1 })
    expect(onSelect).toHaveBeenCalledWith('nt-empty')
  })
})
