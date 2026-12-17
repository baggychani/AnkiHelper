export type Field = { name: string; order: number; protected?: boolean }
export type Template = { name: string; front: string; back: string }
export type NoteType = {
  decks?: { id: string; name: string }[]
  tags?: string[][]
  row_decks?: string[][]
  id: string
  name: string
  fields: Field[]
  templates: Template[]
  css: string
  notes: string[][]
  card_count?: number
  is_cloze?: boolean
  blank_card_count?: number
}
export type MediaKind = 'audio' | 'image' | 'video' | 'font' | 'other'
export type MediaItem = { name: string; stored_name: string; size: number; type: MediaKind }
export type MediaReference = { filename: string; location: string; source: 'field' | 'template' | 'css' | 'script'; card: string | null; side: 'front' | 'back' | null }
export type MediaHealth = {
  missing: MediaReference[]
  references: Record<string, MediaReference[]>
  unused: MediaItem[]
  static_unreferenced: MediaItem[]
  mapped_missing: { name: string; stored_name: string }[]
  case_collisions: string[][]
  unindexed_entries: string[]
}
export type Workspace = {
  bulk_history?: { undo: boolean; redo: boolean }
  media_history?: Record<'undo' | 'redo', { token: string; count: number } | null>
  source: string
  source_name: string
  media_count: number
  note_types: NoteType[]
  selected_note_type_id: string | null
  requires_save_as: boolean
  recovery_path?: string | null
}

export type NoteFieldUpdate = {
  row_decks?: string[]
  note_type_id: string
  note_index: number
  field_order: number
  value: string
  card_delta: number
  blank_delta: number
}

export type RowInput = {
  action: 'add' | 'duplicate' | 'delete'
  rows: number[]
  values?: string[]
  deck_id?: string
}

export type CardRemoval = {
  code: 'card_removal'
  token: string
  notes?: number
  backup?: boolean
  cards: number
  reviewed_cards: number
  reviews: number
  templates: string[]
}

export class CardRemovalError extends Error {
  constructor(readonly detail: CardRemoval) {
    super('카드와 복습 기록 삭제 여부를 확인해 주세요.')
  }
}

function isCardRemoval(detail: unknown): detail is CardRemoval {
  if (!detail || typeof detail !== 'object') return false
  const value = detail as Partial<CardRemoval>
  return value.code === 'card_removal' && typeof value.token === 'string' && !!value.token.trim()
    && [value.cards, value.reviewed_cards, value.reviews].every((count) => typeof count === 'number' && Number.isSafeInteger(count) && count >= 0)
    && Array.isArray(value.templates) && value.templates.every((name) => typeof name === 'string')
}

export type TablePreview = {
  source_name: string
  source_revision?: string
  kind: 'xlsx' | 'csv' | 'tsv' | 'txt'
  sheet_names: string[]
  selected_sheet: string
  row_count: number
  column_count: number
  omitted_empty_columns: number
  sample_rows: string[][]
}

export type PasteInput = { text: string; rows: number[]; column: number; allow_append: boolean }
export type ToolInput = {
  kind: 'replace' | 'organize' | 'cleanup' | 'folder' | 'speech'
  rows: number[]
  scope: 'selected' | 'filtered' | 'all'
}
export type MatchMode = 'contains' | 'prefix' | 'suffix' | 'exact'
export type ToolRequest = {
  replace: { rows: number[]; column: number; find: string; replacement: string; mode: MatchMode; case_sensitive: boolean }
} | {
  organize: { rows: number[]; deck: string; add_tags: string[]; remove_tags: string[] }
}
export type BulkInput = { paste: PasteInput; deck_id?: string } | {
  path: string
  source_revision: string
  sheet_name: string
  first_row_is_header: boolean
  mapping: Record<number, number>
  keys: number[]
  fill_only: number[]
  allow_add: boolean
  allow_update: boolean
  clear_blanks: boolean
  deck_id?: string
}
export type BulkPreview = {
  token: string
  moved_cards?: number
  created_decks?: string[]
  added: number
  updated: number
  unchanged: number
  skipped: number
  card_delta: number
  blank_delta: number
  changes: {
    row: number
    status: 'add' | 'update' | 'skip' | 'same'
    reason: string
    fields: { name: string; before: string; after: string }[]
  }[]
  total: number
  width?: number
}

export type AnkiDesignInspection = {
  templates: Template[]
  css: string
  fields: string[]
  media: string[]
  conflicts: string[]
  current_fields: string[]
}
export type SourceNoteType = { id: string; name: string; fields: Field[]; template_count: number }
export type NoteTypeSource = { source_name: string; source_revision?: string; note_types: SourceNoteType[] }

export type TableCreateOptions = {
  sourceRevision?: string
  sheetName?: string
  firstRowIsHeader: boolean
  fieldNames: string[]
  deckName: string
  noteTypeName: string
  frontField: number
  backField: number
  templateSourcePath?: string
  templateSourceRevision?: string
  templateNoteTypeId?: string
  fieldMapping?: Record<number, number>
  includedColumns?: number[]
}

const base = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8765'
const API_TOKEN_HEADER = 'X-Anki-Helper-Token'

let apiToken = ''
let tokenReady: Promise<string> | null = null

export function configureApiToken(token: string) {
  apiToken = token
  tokenReady = Promise.resolve(token)
}

export async function ready(): Promise<void> {
  if (tokenReady) {
    await tokenReady
    return
  }
  tokenReady = (async () => {
    try {
      const { invoke } = await import('@tauri-apps/api/core')
      apiToken = await invoke<string>('api_token')
    } catch {
      apiToken = ''
    }
    return apiToken
  })()
  await tokenReady
}

function authHeaders(): Record<string, string> {
  return apiToken ? { [API_TOKEN_HEADER]: apiToken } : {}
}

function withAccessToken(url: string): string {
  if (!apiToken) return url
  const joiner = url.includes('?') ? '&' : '?'
  return `${url}${joiner}access_token=${encodeURIComponent(apiToken)}`
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  await ready()
  const response = await fetch(`${base}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeaders(), ...(init?.headers ?? {}) },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    if (response.status === 409 && isCardRemoval(body?.detail)) throw new CardRemovalError(body.detail)
    throw new Error(typeof body?.detail === 'string' ? body.detail : '요청을 처리하지 못했습니다.')
  }
  return response.json() as Promise<T>
}

export const api = {
  ready,
  previewBulk: (id: string, input: BulkInput | ToolRequest) =>
    request<BulkPreview>(`/api/note-types/${id}/bulk/preview`, { method: 'POST', body: JSON.stringify(input) }),
  applyBulk: (id: string, token: string) =>
    request<Workspace>(`/api/note-types/${id}/bulk/apply`, { method: 'POST', body: JSON.stringify({ token }) }),
  editRows: (id: string, input: RowInput, confirmation_token?: string) =>
    request<Workspace>(`/api/note-types/${id}/bulk/rows`, { method: 'POST', body: JSON.stringify({ ...input, confirmation_token }) }),
  bulkHistory: (id: string, direction: 'undo' | 'redo') =>
    request<Workspace>(`/api/note-types/${id}/bulk/${direction}`, { method: 'POST' }),
  exportLinked: (id: string, path: string) =>
    request<{ saved_to: string }>(`/api/note-types/${id}/bulk/export`, { method: 'POST', body: JSON.stringify({ path }) }),
  status: () => request<Workspace | null>('/api/workspace'),
  selectNoteType: (noteTypeId: string) =>
    request<Workspace>('/api/workspace/selected-note-type', {
      method: 'PUT',
      body: JSON.stringify({ note_type_id: noteTypeId }),
    }),
  open: (path: string) => request<Workspace>('/api/packages/open', { method: 'POST', body: JSON.stringify({ path }) }),
  inspectTable: (path: string, sheetName?: string) =>
    request<TablePreview>('/api/tables/inspect', { method: 'POST', body: JSON.stringify({ path, sheet_name: sheetName ?? null }) }),
  inspectNoteTypeSource: (path: string) =>
    request<NoteTypeSource>('/api/note-types/source', { method: 'POST', body: JSON.stringify({ path }) }),
  createFromTable: (payload: TableCreateOptions & { path: string }) => request<Workspace>('/api/tables/create', {
    method: 'POST',
    body: JSON.stringify({
      path: payload.path,
      source_revision: payload.sourceRevision,
      sheet_name: payload.sheetName ?? null,
      first_row_is_header: payload.firstRowIsHeader,
      field_names: payload.fieldNames,
      deck_name: payload.deckName,
      note_type_name: payload.noteTypeName,
      front_field: payload.frontField,
      back_field: payload.backField,
      template_source_path: payload.templateSourcePath ?? null,
      template_source_revision: payload.templateSourceRevision,
      template_note_type_id: payload.templateNoteTypeId ?? null,
      field_mapping: payload.fieldMapping ? Object.fromEntries(Object.entries(payload.fieldMapping).map(([source, destination]) => [String(source), destination])) : null,
      included_columns: payload.includedColumns ?? null,
    }),
  }),
  updateTemplate: (noteTypeId: string, index: number, patch: Partial<Template>) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/templates/${index}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  updateCss: (noteTypeId: string, css: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/css`, { method: 'PATCH', body: JSON.stringify({ css }) }),
  updateField: (noteTypeId: string, order: number, name: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/fields/${order}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  addField: (noteTypeId: string, name: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/fields`, { method: 'POST', body: JSON.stringify({ name }) }),
  deleteField: (noteTypeId: string, order: number, expectedName: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/fields/${order}?expected_name=${encodeURIComponent(expectedName)}`, { method: 'DELETE' }),
  reorderField: (noteTypeId: string, order: number, newOrder: number) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/fields/${order}/reorder`, {
      method: 'POST',
      body: JSON.stringify({ new_order: newOrder }),
    }),
  fieldContentSummary: (noteTypeId: string, order: number) =>
    request<{
      field_order: number
      filled: number
      text_only: number
      media_only: number
      mixed: number
      has_mixed: boolean
      destination_filled: Record<string, number>
      sample_text: string
      sample_media: string
    }>(`/api/note-types/${noteTypeId}/fields/${order}/content-summary`),
  moveFieldContents: (noteTypeId: string, order: number, destinationOrder: number, mode: 'text' | 'media' | 'all') =>
    request<{ workspace: Workspace; changed: number }>(`/api/note-types/${noteTypeId}/fields/${order}/move`, {
      method: 'POST',
      body: JSON.stringify({ destination_order: destinationOrder, mode }),
    }),
  updateNoteField: (noteTypeId: string, noteIndex: number, fieldOrder: number, value: string) =>
    request<NoteFieldUpdate | Workspace>(`/api/note-types/${noteTypeId}/notes/${noteIndex}/fields/${fieldOrder}?compact=true`, { method: 'PATCH', body: JSON.stringify({ value }) }),
  cloneNoteType: (noteTypeId: string, name: string, moveCards = true) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/clone`, { method: 'POST', body: JSON.stringify({ name, move_cards: moveCards }) }),
  deleteNoteType: (noteTypeId: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}`, { method: 'DELETE' }),
  moveNotes: (noteTypeId: string, destinationId: string, mapping?: Record<number, number>, confirmationToken?: string) =>
    request<{ workspace: Workspace; moved: number }>(`/api/note-types/${noteTypeId}/move-notes`, {
      method: 'POST',
      body: JSON.stringify({
        destination_id: destinationId,
        confirmation_token: confirmationToken,
        mapping: mapping
          ? Object.fromEntries(Object.entries(mapping).map(([source, destination]) => [String(source), destination]))
          : null,
      }),
    }),
  savePackage: (path?: string) =>
    request<{ workspace: Workspace; saved_to: string; backup: string | null }>('/api/packages/save', { method: 'POST', body: JSON.stringify({ path: path ?? null }) }),
  copyPackage: (path: string) =>
    request<{ saved_to: string }>('/api/packages/copy', { method: 'POST', body: JSON.stringify({ path }) }),
  media: () => request<MediaItem[]>('/api/media'),
  mediaHealth: () => request<MediaHealth>('/api/media/health'),
  mediaHistory: (direction: 'undo' | 'redo', token: string) =>
    request<{ workspace: Workspace; items: MediaItem[] }>('/api/media/history', {
      method: 'POST', body: JSON.stringify({ direction, token }),
    }),
  importMedia: (paths: string[], templateAsset = false) => request<{ workspace: Workspace; items: MediaItem[] }>('/api/media/import', { method: 'POST', body: JSON.stringify({ paths, template_asset: templateAsset }) }),
  renameMedia: (storedName: string, name: string, expectedName: string) =>
    request<{ workspace: Workspace; item: MediaItem; old_name: string; new_name: string }>(`/api/media/${encodeURIComponent(storedName)}`, {
      method: 'PATCH', body: JSON.stringify({ name, expected_name: expectedName }),
    }),
  deleteMedia: (storedName: string, force: boolean, expectedName: string) =>
    request<{ workspace: Workspace }>(`/api/media/${encodeURIComponent(storedName)}?force=${force}&expected_name=${encodeURIComponent(expectedName)}`, { method: 'DELETE' }),
  // One request for many files: the engine scans the deck for references once
  // instead of once per file.
  deleteMediaFiles: (storedNames: string[], force: boolean, expectedNames: Record<string, string>) =>
    request<{ workspace: Workspace }>('/api/media/delete', {
      method: 'POST', body: JSON.stringify({ stored_names: storedNames, force, expected_names: expectedNames }),
    }),
  mediaUrl: (storedName: string, expectedName?: string) => {
    const query = expectedName === undefined ? '' : `?expected_name=${encodeURIComponent(expectedName)}`
    return withAccessToken(`${base}/api/media/${encodeURIComponent(storedName)}${query}`)
  },
  importProject: (path: string) => request<{ workspace: Workspace; note_type_id: string }>('/api/projects/import', { method: 'POST', body: JSON.stringify({ path }) }),
  preview: (noteTypeId: string, templateIndex: number, side: 'front' | 'back', noteIndex: number, clozeOrdinal = 0, signal?: AbortSignal) =>
    request<{ html: string; cloze_ordinals: number[]; cloze_ordinal: number }>(`/api/note-types/${noteTypeId}/preview?template_index=${templateIndex}&side=${side}&note_index=${noteIndex}&cloze_ordinal=${clozeOrdinal}`, { signal }),
  ankidesignPreview: (noteTypeId: string) => request<{ missing: string[]; media: string[] }>(`/api/note-types/${noteTypeId}/ankidesign/preview`),
  ankidesignExportUrl: (noteTypeId: string) => withAccessToken(`${base}/api/note-types/${noteTypeId}/ankidesign`),
  inspectAnkiDesign: (noteTypeId: string, path: string) => request<AnkiDesignInspection>(`/api/note-types/${noteTypeId}/ankidesign/inspect`, { method: 'POST', body: JSON.stringify({ path }) }),
  applyAnkiDesign: (noteTypeId: string, path: string, fieldMapping: Record<string, string>, overwriteMedia: boolean, confirmationToken?: string) =>
    request<Workspace>(`/api/note-types/${noteTypeId}/ankidesign`, {
      method: 'POST',
      body: JSON.stringify({ path, field_mapping: fieldMapping, overwrite_media: overwriteMedia, confirmation_token: confirmationToken }),
    }),
  exportUrl: (kind: 'tsv' | 'design' | 'media' | 'project', noteTypeId: string, mediaType?: MediaKind, storedNames?: string[]) => {
    const params = new URLSearchParams()
    if (kind === 'media' && mediaType) params.set('media_type', mediaType)
    if (kind === 'media' && storedNames?.length) storedNames.forEach((name) => params.append('names', name))
    const query = params.toString()
    return withAccessToken(`${base}/api/note-types/${noteTypeId}/export/${kind}${query ? `?${query}` : ''}`)
  },
}
