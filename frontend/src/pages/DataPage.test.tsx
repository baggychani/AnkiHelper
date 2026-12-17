// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { NoteType } from '../api'
import { createRowSearch, matchRanges, normalizeSearch } from './dataSearch'
import { DataPage } from './DataPage'

afterEach(() => {
  cleanup()
})

const noteType: NoteType = {
  id: 'hsk',
  name: 'HSK_단어장',
  fields: [
    { name: '단어', order: 0 },
    { name: '병음', order: 1 },
    { name: '뜻', order: 2 },
  ],
  templates: [],
  css: '',
  notes: [
    ['啊', 'a', '조사'],
    ['爱好', 'àihào', '좋아하다, 취미'],
    ['白色', 'báisè', '흰색'],
  ],
}

function renderPage(onUpdate = vi.fn().mockResolvedValue(undefined)) {
  render(<DataPage noteType={noteType} onUpdate={onUpdate} />)
  return onUpdate
}

// userEvent.copy only dispatches when the browser has a text selection.
function expectCopy(text: string) {
  const setData = vi.fn()
  fireEvent.copy(document.activeElement!, { clipboardData: { setData } })
  expect(setData).toHaveBeenCalledExactlyOnceWith('text/plain', text)
}

describe('열 필터', () => {
  it('열 필터와 편집 도구를 같은 도구 모음에서 사용한다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValue(false)
    render(<DataPage noteType={noteType} onUpdate={vi.fn()} onRows={onRows} onTools={vi.fn()}
      onPasteRange={vi.fn()} actions={<button>엑셀 반영</button>} />)
    const toolbar = within(screen.getByRole('toolbar', { name: '카드 데이터 도구' }))
    for (const name of ['찾기·바꾸기', '엑셀 반영', '새 노트로 붙여넣기']) {
      expect(toolbar.getByRole('button', { name })).toBeTruthy()
    }
    await user.click(toolbar.getByRole('button', { name: '열 필터' }))
    expect(screen.getByRole('form', { name: '열 필터 추가' })).toBeTruthy()
    await user.keyboard('{Escape}')
    await user.click(screen.getByLabelText('노트 2 선택'))
    await user.click(toolbar.getByRole('button', { name: '복제' }))
    expect(onRows).toHaveBeenCalledWith({ action: 'duplicate', rows: [1] })
  })

  async function addFilter(user: ReturnType<typeof userEvent.setup>, column: string, operator: string, value?: string) {
    await user.click(screen.getByRole('button', { name: '열 필터' }))
    await user.selectOptions(screen.getByLabelText('필터 열'), column)
    await user.selectOptions(screen.getByLabelText('필터 조건'), operator)
    if (value !== undefined) await user.type(screen.getByLabelText('필터 값'), value)
    await user.click(screen.getByRole('button', { name: '필터 적용' }))
  }

  it('검색과 여러 조건을 함께 적용하고 선택, 복사, 붙여넣기를 보이는 원본 행으로 한정한다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValue(false)
    const onPasteRange = vi.fn()
    const notes = [['word1', '동사', '① 읽다'], ['word2', '명사', '① 책'], ['word3', '동사', '① 쓰다'], ['word4', '동사', '걷다']]
    render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} onRows={onRows} onPasteRange={onPasteRange} />)
    await user.click(screen.getByLabelText('노트 2 선택'))
    await addFilter(user, '1', 'exact', '동사')
    expect(screen.getByText('복제').hasAttribute('disabled')).toBe(true)
    await addFilter(user, '2', 'prefix', '①')
    expect(screen.getByText('노트 2 / 4개')).toBeTruthy()
    await user.click(screen.getByLabelText('검색 결과 노트 전체 선택'))
    await user.click(screen.getByText('복제'))
    expect(onRows).toHaveBeenCalledExactlyOnceWith({ action: 'duplicate', rows: [0, 2] })
    await user.click(screen.getByText('① 읽다'))
    await user.keyboard('{Shift>}{ArrowDown}{/Shift}')
    expectCopy('① 읽다\r\n① 쓰다')
    await user.paste('A\nB\nC')
    expect(onPasteRange).toHaveBeenCalledExactlyOnceWith({ text: 'A\nB\nC', rows: [0, 2], column: 2, allow_append: false })
    expect(screen.queryByText('새 노트로 붙여넣기')).toBeNull()
    await user.type(screen.getByLabelText('카드 내용 검색'), 'word3')
    expect(screen.getByText('노트 1 / 4개')).toBeTruthy()
    expect(screen.queryByText('선택 해제')).toBeNull()
    await user.click(screen.getByLabelText('검색어 지우기'))
    await user.click(screen.getByLabelText('뜻 · 시작 문자 · ① 필터 해제'))
    expect(screen.getByText('노트 3 / 4개')).toBeTruthy()
    await user.click(screen.getByText('필터 전체 해제'))
    expect(screen.getByText('새 노트로 붙여넣기')).toBeTruthy()
  })

  it('정확히 일치는 원문의 악센트와 모음 기호를 구별하며 필터가 걸린 상태로 새 데이터를 반영한다', async () => {
    const user = userEvent.setup()
    const notes = [['kal', 'कल', ''], ['kal', 'काल', ' '], ['kál', 'कुल', '[sound:test.mp3]']]
    const view = render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} />)
    await addFilter(user, '0', 'exact', 'kal')
    expect(screen.getByText('노트 2 / 3개')).toBeTruthy()
    await addFilter(user, '1', 'contains', 'कल')
    expect(screen.getByText('노트 1 / 3개')).toBeTruthy()
    view.rerender(<DataPage noteType={{ ...noteType, notes: notes.slice(1) }} onUpdate={vi.fn()} />)
    expect(screen.getByText('조건에 맞는 노트가 없습니다.')).toBeTruthy()
    await user.click(screen.getByText('전체 노트 보기'))
    await addFilter(user, '2', 'empty')
    expect(screen.getByText('काल')).toBeTruthy()
    expect(screen.queryByText('कुल')).toBeNull()
    await user.click(screen.getByText('필터 전체 해제'))
    await addFilter(user, '2', 'filled')
    expect(screen.getByText('कुल')).toBeTruthy()
    expect(screen.queryByText('काल')).toBeNull()
  })

  it('찾기·바꾸기와 덱·태그는 전체, 필터 결과, 선택 노트 순으로 범위를 좁힌다', async () => {
    const user = userEvent.setup()
    const onTools = vi.fn().mockResolvedValue(false)
    const notes = Array.from({ length: 2000 }, (_, row) => [String(row), row % 2 ? '동사' : '명사', '① 의미'])
    render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} onRows={vi.fn()} onTools={onTools} />)
    await user.click(screen.getByText('찾기·바꾸기'))
    expect(onTools).toHaveBeenLastCalledWith({ kind: 'replace', rows: notes.map((_, row) => row), scope: 'all' })
    await addFilter(user, '1', 'exact', '동사')
    await user.click(screen.getByText('덱·태그'))
    const filtered = Array.from({ length: 1000 }, (_, row) => row * 2 + 1)
    expect(onTools).toHaveBeenLastCalledWith({ kind: 'organize', rows: filtered, scope: 'filtered' })
    await user.click(screen.getByLabelText('노트 6 선택'))
    await user.click(screen.getByLabelText('노트 2 선택'))
    await user.click(screen.getByText('찾기·바꾸기'))
    expect(onTools).toHaveBeenLastCalledWith({ kind: 'replace', rows: [1, 5], scope: 'selected' })
  })

  it('여러 카드의 덱 이름과 태그를 각각 비교하고 현재 노트 정보를 제공한다', async () => {
    const user = userEvent.setup()
    const row_decks = [['기본', '힌디어::동사'], ['힌디어::동사::과거형'], ['영어']]
    const tags = [['수업', '기말고사'], ['기말고사2'], []]
    render(<DataPage noteType={{ ...noteType, row_decks, tags }} onUpdate={vi.fn()} onRows={vi.fn()} />)
    await addFilter(user, 'row_decks', 'prefix', '힌디어::동사')
    expect(screen.getByText('노트 2 / 3개')).toBeTruthy()
    await user.click(screen.getByText('爱好'))
    expect(screen.getByText('덱 힌디어::동사::과거형 · 태그 기말고사2')).toBeTruthy()
    await addFilter(user, 'tags', 'exact', '기말고사')
    expect(screen.getByText('노트 1 / 3개')).toBeTruthy()
    expect(screen.getByLabelText('노트 1 선택').getAttribute('aria-description')).toContain('태그 수업, 기말고사')
    await user.click(screen.getByText('필터 전체 해제'))
    await addFilter(user, 'tags', 'empty')
    expect(screen.getByText('白色')).toBeTruthy()
    expect(screen.getByText('노트 1 / 3개')).toBeTruthy()
  })
})

describe('노트 추가·복제·삭제', () => {
  it('빈 표에서 덱과 여러 줄의 내용을 입력하고 실패하면 초안을 유지한다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    const onAddOpenChange = vi.fn()
    const decks = [{ id: '1', name: '기본' }, { id: '987654321012345678', name: '중국어' }]
    render(<DataPage noteType={{ ...noteType, notes: [], decks }} onUpdate={vi.fn()} onRows={onRows} onAddOpenChange={onAddOpenChange} />)
    await user.click(screen.getByRole('button', { name: '노트 추가' }))
    const dialog = within(screen.getByRole('dialog', { name: '노트 추가' }))
    expect(onAddOpenChange).toHaveBeenCalledWith(true)
    const add = dialog.getByRole('button', { name: '추가' })
    expect(add.hasAttribute('disabled')).toBe(true)
    await user.type(dialog.getByRole('textbox', { name: '단어' }), '书')
    await user.type(dialog.getByRole('textbox', { name: '뜻' }), '책{Enter}도서')
    await user.selectOptions(dialog.getByRole('combobox'), '중국어')
    await user.click(add)
    expect(onRows).toHaveBeenCalledExactlyOnceWith({ action: 'add', rows: [], values: ['书', '', '책\n도서'], deck_id: decks[1].id })
    expect(dialog.getByDisplayValue('书')).toBeTruthy()
    await user.click(dialog.getByRole('textbox', { name: '뜻' }))
    await user.keyboard('{Control>}{Enter}{/Control}')
    expect(onRows).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(onAddOpenChange).toHaveBeenLastCalledWith(false)
  })

  it('검색 결과에서만 원래 행 번호로 삭제하고 취소한 선택은 유지한다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValue(false)
    render(<DataPage noteType={noteType} onRows={onRows} onUpdate={vi.fn()} />)
    const remove = screen.getByRole('button', { name: '삭제' })
    await user.click(screen.getByRole('button', { name: '啊' }))
    await user.keyboard('{ArrowLeft}{ArrowDown} ')
    expect(document.activeElement).toBe(screen.getByRole('checkbox', { name: '노트 2 선택' }))
    expect(remove.hasAttribute('disabled')).toBe(false)
    await user.type(screen.getByRole('textbox', { name: '카드 내용 검색' }), '흰색')
    expect(remove.hasAttribute('disabled')).toBe(true)
    await user.click(screen.getByRole('checkbox', { name: '검색 결과 노트 전체 선택' }))
    await user.click(remove)
    expect(onRows).toHaveBeenCalledExactlyOnceWith({ action: 'delete', rows: [2] })
    expect(screen.getByText('노트 1개 선택', { exact: false })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '검색어 지우기' }))
    expect(remove.hasAttribute('disabled')).toBe(true)
  })

  it('키보드와 Shift 클릭으로 선택한 노트를 한 번에 복제하고 첫 복제본에 포커스를 둔다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValue(true)
    const props = { onUpdate: vi.fn(), onRows }
    const { rerender } = render(<DataPage noteType={noteType} {...props} />)
    await user.click(screen.getByRole('button', { name: '啊' }))
    await user.keyboard('{Control>} {/Control}')
    const all = screen.getByRole('checkbox', { name: '노트 전체 선택' }) as HTMLInputElement
    expect(all.indeterminate).toBe(true)
    await user.keyboard('{Shift>}')
    await user.click(screen.getByRole('checkbox', { name: '노트 3 선택' }))
    await user.keyboard('{/Shift}')
    expect(all.checked).toBe(true)
    await user.click(screen.getByRole('checkbox', { name: '노트 2 선택' }))
    const notes = [['수정됨', 'a', '조사'], ...noteType.notes.slice(1)]
    rerender(<DataPage noteType={{ ...noteType, notes }} {...props} />)
    onRows.mockImplementationOnce(async () => {
      rerender(<DataPage noteType={{ ...noteType, notes: [...notes, notes[0], notes[2]] }} {...props} />)
      return true
    })
    await user.click(screen.getByRole('button', { name: '복제' }))
    expect(onRows).toHaveBeenCalledExactlyOnceWith({ action: 'duplicate', rows: [0, 2] })
    expect(screen.getByRole('button', { name: '삭제' }).hasAttribute('disabled')).toBe(true)
    expect(document.activeElement).toBe(screen.getAllByRole('button', { name: '수정됨' })[1])
  })

  it('가상화된 표의 전체 선택에 화면 밖 노트도 포함한다', async () => {
    const user = userEvent.setup()
    const onRows = vi.fn().mockResolvedValue(true)
    const notes = Array.from({ length: 300 }, (_, i) => [String(i), '', ''])
    render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} onRows={onRows} />)
    await user.click(screen.getByRole('checkbox', { name: '노트 전체 선택' }))
    expect(screen.getAllByRole('row').length).toBeLessThan(40)
    await user.click(screen.getByRole('button', { name: '삭제' }))
    expect(onRows).toHaveBeenCalledExactlyOnceWith({ action: 'delete', rows: notes.map((_, i) => i) })
  })
})

describe('카드 데이터 검색', () => {
  it('노트 수와 실제 카드 수를 구별한다', () => {
    render(<DataPage noteType={{ ...noteType, card_count: 5 }} onUpdate={vi.fn()} />)
    expect(screen.getByRole('status').textContent).toBe('노트 3개 · 카드 5개')
  })

  it('어느 칸이든 찾고, 맞는 글자만 표시한다', async () => {
    const user = userEvent.setup()
    renderPage()
    expect(screen.getByRole('status').textContent).toBe('노트 3개')

    await user.type(screen.getByRole('textbox', { name: '카드 내용 검색' }), '취미')

    expect(screen.getByRole('status').textContent).toBe('노트 1 / 3개')
    expect(screen.getByText('爱好')).toBeTruthy()
    expect(screen.queryByText('白色')).toBeNull()
    expect(screen.getByText('취미').tagName).toBe('MARK')
  })

  it('성조 없이 친 병음도 찾는다', async () => {
    const user = userEvent.setup()
    renderPage()
    await user.type(screen.getByRole('textbox', { name: '카드 내용 검색' }), 'aihao')
    expect(screen.getByRole('status').textContent).toBe('노트 1 / 3개')
    expect(screen.getByText('àihào').tagName).toBe('MARK')
  })

  it('거른 뒤에도 원래 노트 번호를 수정한다', async () => {
    const user = userEvent.setup()
    const onUpdate = renderPage()
    await user.type(screen.getByRole('textbox', { name: '카드 내용 검색' }), '흰색')
    await user.dblClick(screen.getByText('白色'))
    const editor = screen.getByDisplayValue('白色')
    await user.clear(editor)
    await user.type(editor, '하얀색')
    await user.keyboard('{Enter}')
    expect(onUpdate).toHaveBeenCalledWith(2, 0, '하얀색')
  })

  it('없는 검색어는 빈 상태를 보여주고 지우면 전체가 돌아온다', async () => {
    const user = userEvent.setup()
    renderPage()
    const search = screen.getByRole('textbox', { name: '카드 내용 검색' })
    await user.type(search, '없는말')
    expect(screen.getByText('‘없는말’이 들어간 노트가 없습니다.')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '전체 노트 보기' }))
    expect(screen.getByRole('status').textContent).toBe('노트 3개')
    expect(screen.getByText('啊')).toBeTruthy()
  })
})

describe('문자별 검색과 강조', () => {
  it('수정한 행만 다시 정규화하고 이전 검색 방식과 섞지 않는다', () => {
    const read = vi.fn(() => 'àihào')
    const unchanged = Object.defineProperty([''], '0', { get: read })
    const first = createRowSearch([unchanged, ['처음']], 'latin')
    expect(first('aihao')).toEqual([0])
    const second = createRowSearch([unchanged, ['수정']], 'latin')
    expect(second('처음')).toEqual([])
    expect(second('수정')).toEqual([1])
    expect(second('aihao')).toEqual([0])
    expect(read).toHaveBeenCalledOnce()
    expect(createRowSearch([unchanged], 'plain')('aihao')).toEqual([])
    expect(read).toHaveBeenCalledTimes(2)
  })

  it('힌디어의 단모음과 장모음을 다른 검색 결과로 구분한다', () => {
    const find = createRowSearch([['कल'], ['काल'], ['कुल']], 'latin')
    expect(find('कल')).toEqual([0])
    expect(find('काल')).toEqual([1])
    expect(find('कुल')).toEqual([2])
  })

  it.each([
    ['हिंदी', 'हिंदी', 'हिंदि'],
    ['किताब', 'किताब', 'कीताब'],
    ['කිරි', 'කිරි', 'කර'],
    ['කොළ', 'කොළ', 'කළ'],
  ])('%s 검색에서 모음 기호를 보존한다', (query, match, different) => {
    for (const mode of ['plain', 'latin'] as const) {
      const find = createRowSearch([[match], [different]], mode)
      const needle = normalizeSearch(query, mode)
      expect(find(needle)).toEqual([0])
      expect(matchRanges(match, { mode, needle })).toEqual([[0, match.length]])
    }
  })

  it.each([
    ['Český', 'cesky'], ['Español', 'espanol'], ['München', 'munchen'], ['français', 'francais'],
    ['a\u0300iha\u0300o', 'aihao'], ['lǜ', 'lu'],
  ])('%s의 라틴 부호만 선택적으로 무시하고 결합부호까지 강조한다', (text, needle) => {
    expect(normalizeSearch(text, 'latin')).toBe(needle)
    expect(normalizeSearch(text, 'plain')).not.toBe(needle)
    expect(matchRanges('👋 ' + text + '!', { mode: 'latin', needle })).toEqual([[3, 3 + text.length]])
  })

  it('검색 방식을 바꾸면 같은 검색어로 결과를 다시 보여 준다', async () => {
    const user = userEvent.setup()
    renderPage()
    const input = screen.getByRole('textbox', { name: '카드 내용 검색' })
    await user.keyboard('{Control>}f{/Control}')
    expect(document.activeElement).toBe(input)
    await user.type(input, 'aihao')
    const mode = (checked: boolean) => screen.getByRole('switch', { name: '라틴 부호 무시', checked })
    await user.click(mode(true))
    expect(screen.getByRole('status').textContent).toBe('노트 0 / 3개')
    await user.click(mode(false))
    expect(mode(true)).toBeTruthy()
    expect(screen.getByText('àihào').tagName).toBe('MARK')
    await user.click(input)
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: '爱好' }))
  })
})

describe('키보드로 데이터 편집', () => {
  it('방향키와 F2로 이동하고, Escape로 취소하거나 Enter로 저장한 뒤 포커스를 유지한다', async () => {
    const user = userEvent.setup()
    const onUpdate = renderPage()
    await user.click(screen.getByRole('button', { name: '啊' }))
    await user.keyboard('{ArrowRight}{ArrowDown}{F2}')
    const editor = screen.getByRole('textbox', { name: '노트 2 병음 편집' })
    expect(document.activeElement).toBe(editor)
    await user.clear(editor)
    await user.keyboard('취소{Escape}')
    expect(onUpdate).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'àihào' }))
    await user.keyboard('{Enter}')
    const again = screen.getByDisplayValue('àihào')
    await user.clear(again)
    await user.keyboard('첫째{Shift>}{Enter}{/Shift}둘째{Enter}')
    await waitFor(() => expect(onUpdate).toHaveBeenCalledExactlyOnceWith(1, 1, '첫째\n둘째'))
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'àihào' }))
  })

  it('미디어만 있는 셀은 파일로 이동하지 않고 원본 코드를 편집할 수 있다', async () => {
    const user = userEvent.setup()
    const onUpdate = vi.fn().mockResolvedValue(undefined)
    const media = '[sound:hello.mp3]<img src="photo.png">'
    render(<DataPage noteType={{ ...noteType, notes: [[media, '', '']] }} onUpdate={onUpdate} />)
    expect(screen.getByRole('button', { name: 'hello.mp3' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'photo.png' })).toBeTruthy()
    await user.click(screen.getByRole('button', { name: '노트 1 단어 편집' }))
    const editor = screen.getByDisplayValue(media)
    fireEvent.change(editor, { target: { value: '[sound:new.mp3]' } })
    await user.keyboard('{Enter}')
    expect(onUpdate).toHaveBeenCalledExactlyOnceWith(0, 0, '[sound:new.mp3]')
  })
})

describe('표 범위 복사와 붙여넣기', () => {
  it('Shift와 방향키로 역방향 선택 후 원문을 TSV로 복사하고 왼쪽 위에서 붙여넣는다', async () => {
    const user = userEvent.setup()
    const onPasteRange = vi.fn()
    const notes = [['किताब', '첫\t칸', '책'], ['[sound:hi.mp3]', '두\n"줄"', '오디오']]
    render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} onPasteRange={onPasteRange} />)
    await user.click(screen.getByText('두 "줄"'))
    await user.keyboard('{Shift>}{ArrowLeft}{ArrowUp}{/Shift}')
    expect(screen.getByText(/2행 × 2열 선택/)).toBeTruthy()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'किताब' }))
    const text = 'किताब\t"첫\t칸"\r\n[sound:hi.mp3]\t"두\n""줄"""'
    expectCopy(text)
    await user.keyboard('{Escape}{Shift>}{ArrowDown}{/Shift}')
    await user.paste(text)
    expect(onPasteRange).toHaveBeenCalledExactlyOnceWith({ text, column: 0, rows: [0, 1], allow_append: true })
    await user.keyboard('{Escape}')
    expect(screen.queryByText(/열 선택/)).toBeNull()
    expectCopy('[sound:hi.mp3]')
  })

  it('검색 결과에서 Shift+클릭으로 보이는 행만 선택하고 숨은 행이나 새 행에는 붙여넣지 않는다', async () => {
    const user = userEvent.setup()
    const onPasteRange = vi.fn()
    const notes = [['하나', '보임', '1'], ['둘', '숨김', '2'], ['셋', '보임', '3']]
    render(<DataPage noteType={{ ...noteType, notes }} onUpdate={vi.fn()} onPasteRange={onPasteRange} />)
    await user.type(screen.getByRole('textbox', { name: '카드 내용 검색' }), '보임')
    await user.click(screen.getByText('1'))
    await user.keyboard('{Shift>}')
    await user.click(screen.getByText('3'))
    await user.keyboard('{/Shift}')
    expect(screen.getByText(/2행 × 1열 선택/)).toBeTruthy()
    expectCopy('1\r\n3')
    const text = 'A\r\nB\r\nC\r\n'
    await user.paste(text)
    expect(onPasteRange).toHaveBeenCalledExactlyOnceWith({ text, column: 2, rows: [0, 2], allow_append: false })
    expect(screen.queryByRole('button', { name: '새 노트로 붙여넣기' })).toBeNull()
    await user.click(screen.getByRole('button', { name: '검색어 지우기' }))
    expect(screen.queryByText(/열 선택/)).toBeNull()
  })

  it('셀 편집과 검색 입력은 그대로 유지하고 표에서 붙여넣을 때만 미리보기를 요청한다', async () => {
    const user = userEvent.setup()
    const onPasteRange = vi.fn()
    render(<DataPage noteType={noteType} onUpdate={vi.fn()} onPasteRange={onPasteRange} />)
    await user.click(screen.getByRole('textbox', { name: '카드 내용 검색' }))
    await user.paste('취미')
    await user.keyboard('{Escape}')
    await user.dblClick(screen.getByText('啊'))
    await user.paste('첫째\n둘째')
    expect(onPasteRange).not.toHaveBeenCalled()
    await user.keyboard('{Escape}{ArrowRight}')
    const text = 'xx\tyy\r\n'
    await user.paste(text)
    expect(onPasteRange).toHaveBeenCalledExactlyOnceWith({ text, column: 1, rows: [0], allow_append: true })
  })

  it('빈 노트 유형에도 새 행을 추가할 붙여넣기 영역이 있다', async () => {
    const user = userEvent.setup()
    const onPasteRange = vi.fn()
    render(<DataPage noteType={{ ...noteType, notes: [] }} onUpdate={vi.fn()} onPasteRange={onPasteRange} />)
    const button = screen.getByRole('button', { name: '새 노트로 붙여넣기' })
    await user.click(button)
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: '표를 새 노트로 붙여넣기' }))
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(button)
    await user.click(button)
    const text = 'water\twɔːtər\t물'
    await user.paste(text)
    expect(onPasteRange).toHaveBeenCalledExactlyOnceWith({ text, column: 0, rows: [], allow_append: true })
    expect(document.activeElement).toBe(button)
  })

  it('가상화된 행도 표 전체에서 복사하고 노트 유형을 바꾸면 선택을 지운다', async () => {
    const user = userEvent.setup()
    const notes = Array.from({ length: 1000 }, (_, i) => [String(i), '', ''])
    const props = { onUpdate: vi.fn(), onPasteRange: vi.fn() }
    const { rerender } = render(<DataPage noteType={{ ...noteType, notes }} {...props} />)
    await user.click(screen.getByRole('button', { name: '0' }))
    await user.keyboard('{Control>}{Shift>}{End}{/Shift}{/Control}')
    expect(screen.getAllByRole('row').length).toBeLessThan(40)
    expectCopy(notes.map(row => row.join('\t')).join('\r\n'))
    rerender(<DataPage noteType={{ ...noteType, id: 'other', notes }} {...props} />)
    expect(screen.queryByText(/열 선택/)).toBeNull()
  })
})

it('긴 표는 창 주변 행과 편집 중인 행만 유지하고 검색 후에도 원본 행 번호를 쓴다', async () => {
  const user = userEvent.setup()
  const onUpdate = vi.fn().mockResolvedValue(undefined)
  const notes = Array.from({ length: 10000 }, (_, i) => ['단어-' + i, '', '뜻-' + i])
  render(<DataPage noteType={{ ...noteType, notes }} onUpdate={onUpdate} />)
  const table = screen.getByRole('table')
  expect(table.getAttribute('aria-rowcount')).toBe('10001')
  expect(within(table).getAllByRole('row').length).toBeLessThan(40)
  await user.click(screen.getByRole('button', { name: '단어-0' }))
  await user.keyboard('{Control>}{End}{/Control}{Enter}')
  const editor = screen.getByDisplayValue('뜻-9999')
  fireEvent.change(editor, { target: { value: '마지막' } })
  fireEvent.scroll(table, { target: { scrollTop: 150000 } })
  expect(screen.getByDisplayValue('마지막')).toBe(editor)
  await user.keyboard('{Enter}')
  expect(onUpdate).toHaveBeenCalledExactlyOnceWith(9999, 2, '마지막')
  fireEvent.change(screen.getByRole('textbox', { name: '카드 내용 검색' }), { target: { value: '단어-5555' } })
  expect(table.getAttribute('aria-rowcount')).toBe('2')
  await user.dblClick(screen.getByText('뜻-5555'))
  fireEvent.change(screen.getByDisplayValue('뜻-5555'), { target: { value: '수정' } })
  await user.keyboard('{Enter}')
  expect(onUpdate).toHaveBeenLastCalledWith(5555, 2, '수정')
})
