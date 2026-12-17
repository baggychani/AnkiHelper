import { describe, expect, it } from 'vitest'
import { suggestedApkgName } from './saveNames'

describe('suggested APKG names', () => {
  it('keeps the spreadsheet deck name on the first save', () => {
    expect(suggestedApkgName('新HSK_2급.apkg')).toBe('新HSK_2급.apkg')
  })

  it('adds 수정본 only when saving the open file under another name', () => {
    expect(suggestedApkgName('新HSK_2급.apkg', true)).toBe('新HSK_2급_수정본.apkg')
    expect(suggestedApkgName('C:\\Decks\\Turkish.apkg', true)).toBe('Turkish_수정본.apkg')
  })

  it('replaces characters Windows cannot put in a file name', () => {
    expect(suggestedApkgName('HSK:단어?.apkg')).toBe('HSK_단어_.apkg')
    expect(suggestedApkgName('   ')).toBe('Anki.apkg')
  })
})
