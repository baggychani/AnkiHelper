import { expect, it } from 'vitest'
import { designDraftKey, parseDesignDraftKey, renameDesignDraftMedia } from './designDrafts'

it('shares CSS by note type and keeps template sides separate', () => {
  const shared = designDraftKey('nt:1', 2, 'css')
  expect(shared).toBe(designDraftKey('nt:1', 0, 'css'))
  expect(shared).not.toBe(designDraftKey('nt:2', 2, 'css'))
  expect(parseDesignDraftKey(shared)).toEqual({ noteTypeId: 'nt:1', index: 0, mode: 'css' })
  for (const mode of ['front', 'back'] as const) {
    expect(parseDesignDraftKey(designDraftKey('nt:1', 2, mode))).toEqual({ noteTypeId: 'nt:1', index: 2, mode })
  }
})

it('rewrites every draft without altering similar filenames or replacement metacharacters', () => {
  const drafts = {
    'one:0:front': '<img src="old.png"><img src="prefix-old.png"><img src="old.png.bak">',
    [designDraftKey('one', 1, 'css')]: '.card { background: url(old.png) }',
    'two:0:back': '<img src="old.png">',
  }
  expect(renameDesignDraftMedia(drafts, 'old.png', '$&new.png')).toEqual({
    'one:0:front': '<img src="$&new.png"><img src="prefix-old.png"><img src="old.png.bak">',
    'one:0:css': '.card { background: url($&new.png) }',
    'two:0:back': '<img src="$&new.png">',
  })
  expect(renameDesignDraftMedia(drafts, 'absent.png', 'new.png')).toBe(drafts)
})

it('matches literal punctuation in a filename', () => {
  expect(renameDesignDraftMedia({ a: 'url(a[1].png)' }, 'a[1].png', 'b.png')).toEqual({ a: 'url(b.png)' })
})
