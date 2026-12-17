import { request, type MediaItem, type Workspace } from '../api'

export type LibraryItem = MediaItem & { width?: number; height?: number; duration?: number }
export type LibraryScan = { items: LibraryItem[]; groups: string[][] }
export type Request = {
  action: 'rename' | 'replace' | 'merge'
  names: Record<string, string>
  targets: Record<string, string>
}
export type Review = {
  token: string
  changes: { name: string; target: string; size: number; new_size: number; references: number }[]
}
export type LibraryResult = { workspace: Workspace; items: MediaItem[] }
export type RenameOptions = { prefix: string; suffix: string; find: string; replacement: string }
export type Sort = 'size' | 'small' | 'duration' | 'pixels' | 'name'

export const library = {
  inspect: () => request<LibraryScan>('/api/library/inspect', { method: 'POST' }),
  preview: (change: Request) => request<Review>('/api/library/preview', {
    method: 'POST', body: JSON.stringify(change),
  }),
  apply: (change: Request, token: string) => request<LibraryResult>('/api/library/apply', {
    method: 'POST', body: JSON.stringify({ ...change, token }),
  }),
}

export function sortedFiles(items: LibraryItem[], sort: Sort) {
  const weights = {
    size: (item: LibraryItem) => item.size,
    small: (item: LibraryItem) => -item.size,
    duration: (item: LibraryItem) => item.duration ?? -1,
    pixels: (item: LibraryItem) => (item.width ?? 0) * (item.height ?? 0),
    name: () => 0,
  }
  return items.slice().sort((a, b) => weights[sort](b) - weights[sort](a) || a.name.localeCompare(b.name))
}

export function renamed(name: string, rule: RenameOptions) {
  const dot = name.lastIndexOf('.')
  const marker = name.startsWith('_') ? '_' : ''
  let stem = name.slice(marker.length, dot > 0 ? dot : undefined)
  if (rule.find) stem = stem.split(rule.find).join(rule.replacement)
  return (marker + rule.prefix + stem + rule.suffix + (dot > 0 ? name.slice(dot) : '')).normalize('NFC')
}

const basename = (path: string) => path.split(/[\\/]/).pop() ?? ''
const canonical = (name: string) => name.normalize('NFC').toLowerCase()

export function matchReplacementFiles(items: MediaItem[], paths: string[]) {
  if (paths.length === 1 && items.length === 1) {
    return { targets: { [items[0].stored_name]: paths[0] }, missing: [], unused: [] }
  }
  const index = new Map<string, string[]>()
  for (const path of paths) {
    const key = canonical(basename(path))
    index.set(key, [...index.get(key) ?? [], path])
  }
  const targets: Record<string, string> = {}
  const missing: string[] = []
  for (const item of items) {
    const matches = index.get(canonical(item.name))
    if (matches?.length === 1) targets[item.stored_name] = matches[0]
    else missing.push(item.name)
  }
  const used = new Set(Object.values(targets))
  return { targets, missing, unused: paths.filter(path => !used.has(path)).map(basename) }
}

export function duplicateGroups(groups: string[][], items: MediaItem[]) {
  const scoped = new Map(items.map(item => [item.stored_name, item]))
  return groups.map(group => group.flatMap(key => scoped.get(key) ?? [])
    .sort((a, b) => Number(b.name.startsWith('_')) - Number(a.name.startsWith('_'))))
    .filter(group => group.length > 1)
}

export function buildRequest(action: Request['action'], items: MediaItem[], targets: Record<string, string>): Request {
  const names = Object.fromEntries(items.filter(item => item.stored_name in targets)
    .map(item => [item.stored_name, item.name]))
  return { action, names, targets }
}
