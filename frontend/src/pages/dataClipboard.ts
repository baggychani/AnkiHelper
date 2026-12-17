import type { NoteType } from '../api'

export type Cell = { position: number; column: number }

export function cellRange(start: Cell, end: Cell) {
  return {
    top: Math.min(start.position, end.position), bottom: Math.max(start.position, end.position),
    left: Math.min(start.column, end.column), right: Math.max(start.column, end.column),
  }
}

// Copy the underlying fields, including hidden lines, markup and media tags.
// A quoted empty cell preserves empty one-column rows at the end of the range.
export function copyRange(noteType: NoteType, visible: number[], range: ReturnType<typeof cellRange>) {
  const lines: string[] = []
  for (let pos = range.top; pos <= range.bottom; pos++) {
    const row = noteType.notes[visible[pos]]
    const cells: string[] = []
    for (let col = range.left; col <= range.right; col++) {
      const value = row[noteType.fields[col].order] ?? ''
      if (!value && range.left === range.right) cells.push('""')
      else cells.push(/["\t\r\n]/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value)
    }
    lines.push(cells.join('\t'))
  }
  return lines.join('\r\n')
}

// Bound the request by the number of physical lines. The server parses quoted
// cells and consumes only as many visible row indices as there are TSV records.
export function pasteRows(text: string, visible: number[], start: number) {
  let lines = /[\r\n]$/.test(text) ? 0 : 1
  for (let i = 0; i < text.length && start + lines < visible.length; i++) {
    if (text[i] === '\n' || (text[i] === '\r' && text[i + 1] !== '\n')) lines++
  }
  return visible.slice(start, start + lines)
}
