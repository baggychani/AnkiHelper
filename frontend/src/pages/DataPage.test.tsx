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
    const mode = screen.getByRole('combobox', { name: '검색 방식' })
    await user.selectOptions(mode, 'plain')
    expect(screen.getByRole('status').textContent).toBe('노트 0 / 3개')
    await user.selectOptions(mode, 'latin')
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
