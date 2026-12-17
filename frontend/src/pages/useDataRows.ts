import { useLayoutEffect, useMemo, useState, type RefObject } from 'react'

const estimate = 73
const overscan = 6

function atOffset(offsets: Float64Array, offset: number) {
  let low = 0
  let high = offsets.length - 1
  while (low < high) {
    const middle = (low + high) >>> 1
    if (offsets[middle + 1] <= offset) low = middle + 1
    else high = middle
  }
  return low
}

// Use source row IDs for measurements and keys. Filtered positions determine
// vertical offsets only. The focused row stays mounted even when scrolled away.
export function useDataRows(table: RefObject<HTMLDivElement>, rows: number[], focused: number, filter: string) {
  const virtual = rows.length > 120
  const [viewport, setViewport] = useState({ top: 0, height: 640 })
  const [heights, setHeights] = useState(() => new Map<number, number>())
  const offsets = useMemo(() => {
    if (!virtual) return null
    const positions = new Float64Array(rows.length + 1)
    for (let i = 0; i < rows.length; i++) positions[i + 1] = positions[i] + (heights.get(rows[i]) ?? estimate)
    return positions
  }, [rows, heights, virtual])

  useLayoutEffect(() => {
    table.current?.scrollTo?.({ top: 0 })
    setViewport((current) => current.top === 0 ? current : { ...current, top: 0 })
  }, [filter, table])

  useLayoutEffect(() => {
    const element = table.current
    if (!virtual || !element) return
    const sync = () => {
      const top = element.scrollTop
      const height = element.clientHeight || 640
      setViewport((current) => current.top === top && current.height === height ? current : { top, height })
    }
    sync()
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(sync)
    observer?.observe(element)
    element.addEventListener('scroll', sync)
    return () => {
      observer?.disconnect()
      element.removeEventListener('scroll', sync)
    }
  }, [table, virtual])

  const first = offsets ? Math.max(0, atOffset(offsets, viewport.top) - overscan) : 0
  const end = offsets ? Math.min(rows.length, atOffset(offsets, viewport.top + viewport.height) + 1 + overscan) : rows.length
  const positions = useMemo(() => {
    const list = Array.from({ length: end - first }, (_, i) => i + first)
    if (focused >= 0 && focused < first) list.unshift(focused)
    if (focused >= end && focused < rows.length) list.push(focused)
    return list
  }, [first, end, focused, rows.length])

  useLayoutEffect(() => {
    const element = table.current
    if (!offsets || !element || typeof ResizeObserver === 'undefined') return
    // Media chips and multiline editors can grow independently of scrolling.
    const observer = new ResizeObserver((entries) => {
      let next: Map<number, number> | undefined
      let adjustment = 0
      const anchor = atOffset(offsets, element.scrollTop)
      for (const entry of entries) {
        const pos = Number((entry.target as HTMLElement).dataset.position)
        const height = entry.borderBoxSize[0]?.blockSize ?? (entry.target as HTMLElement).offsetHeight
        const delta = height - (heights.get(rows[pos]) ?? estimate)
        if (!height || !delta) continue
        next ??= new Map(heights)
        next.set(rows[pos], height)
        if (pos < anchor) adjustment += delta
      }
      if (!next) return
      if (adjustment) element.scrollTop += adjustment
      setHeights(next)
    })
    element.querySelectorAll('[data-position]').forEach((row) => observer.observe(row))
    return () => observer.disconnect()
  }, [heights, offsets, positions, rows, table])

  return { positions, offsets }
}
