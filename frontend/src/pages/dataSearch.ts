/// <reference lib="es2022.intl" />

export type SearchMode = 'latin' | 'plain'
export type DataSearch = { mode: SearchMode; needle: string }

export function normalizeSearch(text: string, mode: SearchMode) {
  if (!/\P{ASCII}/u.test(text)) return text.toLowerCase()
  // Decompose only to identify Latin accents. Indic vowels and viramas are
  // meaningful parts of the spelling and must survive both search modes.
  const stripped = mode === 'latin'
    ? text.normalize('NFD').replace(/(\p{Script=Latin})(?:(?=\p{Diacritic})\p{M})+/gu, '$1')
    : text
  return stripped.normalize('NFC').toLowerCase()
}

// Field updates replace only the edited row. Cache by immutable row identity so
// untouched rows stay reusable and closed workspaces can be garbage-collected.
const rowCache = {
  latin: new WeakMap<readonly string[], string[]>(),
  plain: new WeakMap<readonly string[], string[]>(),
}

function normalizedRow(row: readonly string[], mode: SearchMode) {
  const cached = rowCache[mode].get(row)
  if (cached) return cached
  const values = row.map((text) => normalizeSearch(text ?? '', mode))
  rowCache[mode].set(row, values)
  return values
}

export function createRowSearch(notes: readonly (readonly string[])[], mode: SearchMode) {
  const all = notes.map((_, row) => row)
  let normalized: string[][] | undefined
  return (needle: string) => {
    if (!needle) return all
    normalized ??= notes.map((row) => normalizedRow(row, mode))
    const matches: number[] = []
    for (let row = 0; row < normalized.length; row++) {
      if (normalized[row].some((value) => value.includes(needle))) matches.push(row)
    }
    return matches
  }
}

const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' })

export function matchRanges(text: string, { mode, needle }: DataSearch) {
  const ranges: Array<[number, number]> = []
  if (!needle) return ranges
  const folded = normalizeSearch(text, mode)
  for (let at = folded.indexOf(needle); at >= 0; at = folded.indexOf(needle, at + needle.length)) {
    ranges.push([at, at + needle.length])
  }
  if (!ranges.length || !/\P{ASCII}/u.test(text)) return ranges

  // Map UTF-16 match offsets back to whole original graphemes, including
  // decomposed accents, combining vowels and surrogate pairs.
  const result: Array<[number, number]> = []
  let offset = 0
  let hit = 0
  let start = 0
  for (const { segment, index } of graphemes.segment(text)) {
    const next = offset + normalizeSearch(segment, mode).length
    while (hit < ranges.length && ranges[hit][0] < next) {
      if (ranges[hit][0] >= offset) start = index
      if (ranges[hit][1] > next) break
      const end = index + segment.length
      const previous = result[result.length - 1]
      if (previous && previous[1] > start) previous[1] = end
      else result.push([start, end])
      hit++
    }
    if (hit === ranges.length) break
    offset = next
  }
  return result
}
