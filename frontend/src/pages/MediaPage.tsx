import { Dialog } from '../components/Dialog'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { open, save } from '@tauri-apps/plugin-dialog'
import { writeFile } from '@tauri-apps/plugin-fs'
import {
  Copy, Download, File, Image, Link2, Music2, Palette, Pencil, Play, Plus, ScanSearch, Trash2, Type,
} from 'lucide-react'
import { api, type MediaHealth, type MediaItem, type MediaReference, type Workspace } from '../api'
import { Modal } from '../components/Modal'
import { MediaLibraryDialog } from './MediaLibraryDialog'
import { MediaPagination } from './MediaPagination'
import { MediaHistoryButtons } from './MediaHistoryButtons'

const mediaTypeLabels: Record<MediaItem['type'], string> = {
  audio: '음성',
  image: '이미지',
  video: '영상',
  font: '폰트',
  other: '기타',
}

const pageSizes = [20, 40, 80, 160]
const pageSizeKey = 'ankihelper:media-page-size'

function readMediaPageSize() {
  const saved = Number(localStorage.getItem(pageSizeKey))
  return pageSizes.includes(saved) ? saved : 80
}

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

export function MediaPage({ onExport, onExportSelected, notify, beforeLibrary, history, saving = false }: {
  history?: Workspace['media_history']
  saving?: boolean
  beforeLibrary?: () => Promise<boolean>
  onExport: (mediaType?: MediaItem['type']) => void
  onExportSelected: (storedNames: string[]) => void
  notify: (message: string) => void
}) {
  const [items, setItems] = useState<MediaItem[]>([])
  const [loading, setLoading] = useState(true)
  const [pageSize, setPageSize] = useState(readMediaPageSize)
  const [anchorIndex, setAnchorIndex] = useState(0)
  const listRef = useRef<HTMLDivElement>(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<'all' | MediaItem['type']>('all')
  const [playing, setPlaying] = useState('')
  const [health, setHealth] = useState<MediaHealth | null>(null)
  const [preview, setPreview] = useState<MediaItem | null>(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState('')
  const [renameDraft, setRenameDraft] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [designTarget, setDesignTarget] = useState<MediaItem | null>(null)
  const [highlighted, setHighlighted] = useState('')
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [bulkBusy, setBulkBusy] = useState(false)
  const [library, setLibrary] = useState<{ items: MediaItem[]; scope: string } | null>(null)
  const [hoverPreview, setHoverPreview] = useState<MediaItem | null>(null)
  const [usage, setUsage] = useState<{ item: MediaItem; references: MediaReference[] } | null>(null)
  const [usageBusy, setUsageBusy] = useState(false)
  const [deleteConfirm, setDeleteConfirm] = useState<{ targets: MediaItem[]; references: MediaReference[] } | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const audioUrlRef = useRef<string | null>(null)
  const playbackRequestRef = useRef(0)
  const renameSkipBlur = useRef(false)
  const highlightTimers = useRef<number[]>([])
  const focusGeneration = useRef(0)
  const scrollEndCleanup = useRef<(() => void) | null>(null)

  const clearHighlightTimers = useCallback(() => {
    highlightTimers.current.forEach((timer) => window.clearTimeout(timer))
    highlightTimers.current = []
    scrollEndCleanup.current?.()
    scrollEndCleanup.current = null
  }, [])

  const focusMediaRow = useCallback((storedName: string) => {
    clearHighlightTimers()
    const generation = ++focusGeneration.current
    setFilter('all')
    setQuery('')
    const start = window.setTimeout(() => {
      if (focusGeneration.current !== generation) return
      const row = document.getElementById(`media-${storedName}`)
      if (!row) return
      row.querySelector('input')?.focus({ preventScroll: true })
      let finished = false
      const finishHighlight = () => {
        if (finished || focusGeneration.current !== generation) return
        finished = true
        scrollEndCleanup.current?.()
        scrollEndCleanup.current = null
        const delay = window.setTimeout(() => {
          if (focusGeneration.current !== generation) return
          setHighlighted(storedName)
          const clear = window.setTimeout(() => setHighlighted((current) => current === storedName ? '' : current), 1400)
          highlightTimers.current.push(clear)
        }, 100)
        highlightTimers.current.push(delay)
      }
      row.scrollIntoView({ behavior: 'smooth', block: 'center' })
      const scroller = row.closest('.overflow-y-auto')
      if (scroller && 'onscrollend' in window) {
        const onScrollEnd = () => finishHighlight()
        scroller.addEventListener('scrollend', onScrollEnd)
        scrollEndCleanup.current = () => scroller.removeEventListener('scrollend', onScrollEnd)
        const fallback = window.setTimeout(finishHighlight, 450)
        highlightTimers.current.push(fallback)
      } else {
        const fallback = window.setTimeout(finishHighlight, 350)
        highlightTimers.current.push(fallback)
      }
    }, 80)
    highlightTimers.current.push(start)
  }, [clearHighlightTimers])

  const disposeAudio = useCallback(() => {
    const audio = audioRef.current
    audioRef.current = null
    if (audio) {
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
    }
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current)
      audioUrlRef.current = null
    }
  }, [])

  useEffect(() => {
    let active = true
    void api.media().then((loaded) => {
      if (!active) return
      setItems(loaded)
      const focus = sessionStorage.getItem('ankihelper:media-focus')
      if (!focus) return
      const index = loaded.findIndex((item) => item.name === focus)
      sessionStorage.removeItem('ankihelper:media-focus')
      if (index !== -1) {
        setAnchorIndex(index)
        focusMediaRow(loaded[index].stored_name)
      }
    }).catch((caught) => {
      if (active) setError(caught instanceof Error ? caught.message : '미디어 목록을 읽지 못했습니다.')
    }).finally(() => {
      if (active) setLoading(false)
    })
    return () => { active = false }
  }, [focusMediaRow])
  useEffect(() => () => {
    playbackRequestRef.current += 1
    disposeAudio()
    clearHighlightTimers()
  }, [clearHighlightTimers, disposeAudio])

  const inspect = async () => {
    setError('')
    try { setHealth(await api.mediaHealth()) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '미디어 검사를 완료하지 못했습니다.') }
  }
  const addFiles = async () => {
    if (bulkBusy || saving || renaming || deleteBusy) return
    setBulkBusy(true)
    setError('')
    try {
      const selected = await open({ multiple: true })
      const paths = selected === null ? [] : Array.isArray(selected) ? selected : [selected]
      if (!paths.length) return
      // Automatic naming must see references in pending CSS and template edits.
      if (beforeLibrary && !(await beforeLibrary())) return
      const result = await api.importMedia(paths, false)
      setItems((current) => [...current, ...result.items].sort((left, right) => left.name.localeCompare(right.name)))
      setHealth(null)
      window.dispatchEvent(new CustomEvent('ankihelper:media-changed', { detail: { workspace: result.workspace } }))
      notify(`미디어 ${result.items.length.toLocaleString()}개를 추가했습니다.`)
    } catch (caught) { setError(caught instanceof Error ? caught.message : '미디어를 추가하지 못했습니다.') }
    finally { setBulkBusy(false) }
  }
  const beginRename = (item: MediaItem) => {
    renameSkipBlur.current = false
    setEditing(item.stored_name)
    setRenameDraft(item.name)
    setError('')
  }
  const commitRename = async (item: MediaItem, next = renameDraft.trim()) => {
    if (renaming) return
    if (!next || next === item.name) { setEditing(''); return }
    setRenaming(true)
    setError('')
    try {
      const result = await api.renameMedia(item.stored_name, next, item.name)
      setItems((current) => current.map((entry) => entry.stored_name === item.stored_name ? result.item : entry).sort((left, right) => left.name.localeCompare(right.name)))
      setHealth(null)
      setEditing('')
      window.dispatchEvent(new CustomEvent('ankihelper:media-changed', {
        detail: { workspace: result.workspace, rename: { old: result.old_name, new: result.new_name } },
      }))
    } catch (caught) { setError(caught instanceof Error ? caught.message : '파일명을 바꾸지 못했습니다.') }
    finally { setRenaming(false); setDesignTarget(null) }
  }
  const play = async (item: MediaItem) => {
    if (playing === item.stored_name) {
      playbackRequestRef.current += 1
      disposeAudio()
      setPlaying('')
      return
    }
    const requestId = playbackRequestRef.current + 1
    playbackRequestRef.current = requestId
    disposeAudio()
    setError('')
    setPlaying(item.stored_name)
    try {
      const response = await fetch(api.mediaUrl(item.stored_name, item.name), { cache: 'no-store' })
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      const bytes = await response.arrayBuffer()
      if (playbackRequestRef.current !== requestId) return
      const objectUrl = URL.createObjectURL(new Blob([bytes], { type: response.headers.get('content-type') ?? 'application/octet-stream' }))
      const audio = new Audio(objectUrl)
      audio.preload = 'auto'
      audioUrlRef.current = objectUrl
      audioRef.current = audio
      audio.onended = () => {
        if (playbackRequestRef.current !== requestId) return
        disposeAudio()
        setPlaying('')
      }
      audio.onerror = () => {
        if (playbackRequestRef.current !== requestId) return
        disposeAudio()
        setPlaying('')
        setError('이 음성 파일을 현재 재생 환경에서 해석하지 못했습니다.')
      }
      await audio.play()
    } catch {
      if (playbackRequestRef.current !== requestId) return
      disposeAudio()
      setPlaying('')
      setError('음성 파일을 온전히 불러오거나 재생하지 못했습니다.')
    }
  }
  const showUsage = async (item: MediaItem) => {
    setError('')
    setUsageBusy(true)
    try {
      const report = health ?? await api.mediaHealth()
      setUsage({ item, references: report.references[item.name] ?? [] })
    } catch (caught) { setError(caught instanceof Error ? caught.message : '사용처를 확인하지 못했습니다.') }
    finally { setUsageBusy(false) }
  }
  const confirmRemove = async (targets: MediaItem[]) => {
    if (!targets.length || bulkBusy || saving || deleteBusy) return
    setError('')
    setBulkBusy(true)
    try {
      if (beforeLibrary && !(await beforeLibrary())) return
      const report = await api.mediaHealth()
      const references = targets.flatMap((item) => report.references[item.name] ?? [])
      setDeleteConfirm({ targets, references })
    } catch (caught) { setError(caught instanceof Error ? caught.message : '사용처를 확인하지 못했습니다.') }
    finally { setBulkBusy(false) }
  }
  const performDelete = async () => {
    if (!deleteConfirm || deleteBusy || saving) return
    const { targets, references } = deleteConfirm
    setDeleteBusy(true)
    setError('')
    try {
      const removedNames = new Set(targets.map((item) => item.stored_name))
      const workspace = targets.length === 1
        ? (await api.deleteMedia(targets[0].stored_name, references.length > 0, targets[0].name)).workspace
        : (await api.deleteMediaFiles(
          [...removedNames], references.length > 0, Object.fromEntries(targets.map((item) => [item.stored_name, item.name])),
        )).workspace
      playbackRequestRef.current += 1; disposeAudio(); setPlaying('')
      setItems((current) => current.filter((entry) => !removedNames.has(entry.stored_name)))
      setChecked((current) => { const next = new Set(current); removedNames.forEach((name) => next.delete(name)); return next })
      setHealth(null)
      setDeleteConfirm(null)
      window.dispatchEvent(new CustomEvent('ankihelper:media-changed', { detail: { workspace } }))
      notify(`파일 ${targets.length}개를 삭제했습니다. 저장 전에는 Ctrl+Z로 복구할 수 있습니다.`)
    } catch (caught) {
      setDeleteConfirm(null)
      setError(caught instanceof Error ? caught.message : '미디어를 제거하지 못했습니다.')
    } finally { setDeleteBusy(false) }
  }
  const changeDeletion = async (direction: 'undo' | 'redo') => {
    const entry = history?.[direction]
    if (!entry || saving || bulkBusy || deleteBusy || renaming || editing) return
    setBulkBusy(true)
    setError('')
    try {
      if (direction === 'redo' && beforeLibrary && !(await beforeLibrary())) return
      const result = await api.mediaHistory(direction, entry.token)
      playbackRequestRef.current += 1
      disposeAudio()
      setPlaying('')
      setHoverPreview(null)
      setHealth(null)
      setItems(result.items)
      const available = new Set(result.items.map(item => item.stored_name))
      setChecked(current => new Set([...current].filter(key => available.has(key))))
      window.dispatchEvent(new CustomEvent('ankihelper:media-changed', { detail: { workspace: result.workspace } }))
      const action = direction === 'undo' ? '복구' : '다시 삭제'
      notify(`파일 ${entry.count.toLocaleString()}개를 ${action}했습니다.`)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '미디어 삭제 이력을 적용하지 못했습니다.')
    } finally { setBulkBusy(false) }
  }
  const deleteConfirmDescription = (confirmation: { targets: MediaItem[]; references: MediaReference[] }) => {
    const { targets, references } = confirmation
    const base = targets.length === 1
      ? '저장하면 APKG에서도 삭제됩니다.'
      : `저장하면 APKG에서도 ${targets.length}개 파일이 모두 삭제됩니다.`
    const message = base + ' 저장 전에는 미디어 관리에서 Ctrl+Z로 복구할 수 있습니다.'
    if (references.length === 0) return message
    const preview = references.slice(0, 3).map((reference) => reference.location).join(', ')
    const extra = references.length > 3 ? ` 외 ${references.length - 3}곳` : ''
    return <>
      {message}
      <span className="mt-3 block rounded-xl bg-rose-50 px-3 py-2 text-xs leading-5 text-rose-700">
        현재 참조 {references.length}곳: {preview}{extra}<br />강제로 삭제하면 카드·디자인이 깨질 수 있습니다.
      </span>
    </>
  }
  const downloadOne = async (item: MediaItem) => {
    setError('')
    try {
      const destination = await save({ defaultPath: item.name, filters: [{ name: '미디어 파일', extensions: [item.name.split('.').pop() || '*'] }] })
      if (!destination) return
      const response = await fetch(api.mediaUrl(item.stored_name, item.name), { cache: 'no-store' })
      if (!response.ok) throw new Error('미디어를 불러오지 못해 파일을 저장하지 않았습니다.')
      await writeFile(destination, new Uint8Array(await response.arrayBuffer()))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '미디어 파일을 저장하지 못했습니다.')
    }
  }
  const copyReference = async (item: MediaItem) => {
    const family = item.name.replace(/\.[^.]+$/, '').replace(/[^\w-]/g, '_')
    const reference = item.type === 'image' ? `<img src="${item.name}" alt="">`
      : item.type === 'audio' || item.type === 'video' ? `[sound:${item.name}]`
        : item.type === 'font' ? `@font-face {\n  font-family: "${family}";\n  src: url("${item.name}");\n}`
          : item.name
    try {
      await navigator.clipboard.writeText(reference)
      notify(`${copyLabel(item)}했습니다.`)
    } catch {
      setError('클립보드에 복사하지 못했습니다. 앱 권한을 확인해 주세요.')
    }
  }
  const toggleChecked = (storedName: string) => {
    setChecked((current) => {
      const next = new Set(current)
      if (next.has(storedName)) next.delete(storedName)
      else next.add(storedName)
      return next
    })
  }
  const toggleCheckedAll = (names: string[], allChecked: boolean) => {
    setChecked((current) => {
      const next = new Set(current)
      names.forEach((name) => allChecked ? next.delete(name) : next.add(name))
      return next
    })
  }
  const exportSelected = () => {
    if (checked.size === 0) return
    onExportSelected([...checked])
  }
  const visible = useMemo(() => {
    const search = query.toLowerCase()
    if (!search && filter === 'all') return items
    return items.filter((item) => (filter === 'all' || item.type === filter) && item.name.toLowerCase().includes(search))
  }, [items, filter, query])
  const counts = useMemo(() => {
    const totals = { audio: 0, image: 0, video: 0, font: 0, other: 0 }
    for (const item of items) totals[item.type]++
    return totals
  }, [items])
  const count = (type: MediaItem['type']) => counts[type]
  const pages = Math.ceil(visible.length / pageSize)
  const current = Math.max(0, Math.min(pages - 1, Math.floor(anchorIndex / pageSize)))
  const offset = current * pageSize
  const changePage = (next: number) => {
    setAnchorIndex(next * pageSize)
    setHoverPreview(null)
    if (listRef.current) listRef.current.scrollTop = 0
  }
  const exportLabel = filter === 'all' ? '전체 추출' : `${mediaTypeLabels[filter]} 추출`
  const chooseFilter = (next: 'all' | MediaItem['type']) => {
    changePage(0)
    if (next !== 'all' && items.find((item) => item.stored_name === playing)?.type !== next) {
      playbackRequestRef.current += 1
      disposeAudio()
      setPlaying('')
    }
    setFilter(next)
  }
  const icon = (item: MediaItem) => item.type === 'image'
    ? <button type="button" aria-label={`${item.name} 이미지 미리보기`} aria-haspopup="dialog"
        onMouseEnter={() => setHoverPreview(item)} onMouseLeave={() => setHoverPreview(null)}
        onClick={() => { setHoverPreview(null); setPreview(item) }}>
        <img src={api.mediaUrl(item.stored_name, item.name)} alt="" loading="lazy" decoding="async" className="h-10 w-10 cursor-zoom-in rounded-lg bg-slate-100 object-cover" />
      </button>
    : <span aria-hidden className="grid h-10 w-10 place-items-center rounded-lg bg-violet-100 text-violet-600">{item.type === 'font' ? <Type size={17} /> : item.type === 'video' ? <Play size={17} /> : item.type === 'audio' ? <Music2 size={17} /> : <File size={17} />}</span>
  const copyLabel = (item: MediaItem) => item.type === 'font' ? 'CSS 복사' : item.type === 'other' ? '이름 복사' : '태그 복사'
  const selectedMatches = useMemo(() => checked.size
    ? visible.reduce((sum, item) => sum + Number(checked.has(item.stored_name)), 0) : 0, [visible, checked])
  const allVisibleChecked = visible.length > 0 && selectedMatches === visible.length
  const openLibrary = async () => {
    if (bulkBusy || saving || renaming || editing) return
    setBulkBusy(true)
    setError('')
    try {
      if (beforeLibrary && !(await beforeLibrary())) return
      const hidden = checked.size - selectedMatches
      const scope = checked.size ? `체크한 파일${hidden ? ` (숨겨진 선택 ${hidden}개 포함)` : ''}`
        : filter !== 'all' || query ? '현재 검색 결과' : '전체 미디어'
      setHoverPreview(null)
      setLibrary({ items: checked.size ? items.filter(item => checked.has(item.stored_name)) : visible, scope })
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '미디어 관리를 시작하지 못했습니다.')
    } finally { setBulkBusy(false) }
  }

  return <fieldset className="contents [&_button:focus-visible]:outline [&_input:focus-visible]:outline [&_:focus-visible]:outline-2 [&_:focus-visible]:outline-indigo-700 [&_:focus-visible]:outline-offset-2" disabled={saving || loading} aria-busy={saving || loading}><div className="mx-auto flex h-full min-h-0 max-w-[1420px] flex-col gap-4">
    <div role="group" aria-label="미디어 종류" className="[&_button[aria-pressed=true]]:underline [&_button]:underline-offset-4 flex shrink-0 flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl border border-slate-200/70 bg-white px-5 py-3 text-xs shadow-card">
      <button type="button" aria-pressed={filter === 'all'} onClick={() => chooseFilter('all')} className={`text-sm font-bold transition hover:text-indigo-600 ${filter === 'all' ? 'text-slate-800' : 'text-slate-700'}`}>미디어 {items.length.toLocaleString()}개</button>
      <button type="button" aria-pressed={filter === 'audio'} onClick={() => chooseFilter('audio')} className={`inline-flex items-center gap-1.5 transition hover:text-violet-700 ${filter === 'audio' ? 'font-semibold text-violet-700' : 'text-slate-500'}`}><Music2 size={14} className="text-violet-500" />음성 {count('audio').toLocaleString()}</button>
      <button type="button" aria-pressed={filter === 'image'} onClick={() => chooseFilter('image')} className={`inline-flex items-center gap-1.5 transition hover:text-cyan-700 ${filter === 'image' ? 'font-semibold text-cyan-700' : 'text-slate-500'}`}><Image size={14} className="text-cyan-500" />이미지 {count('image').toLocaleString()}</button>
      <button type="button" aria-pressed={filter === 'video'} onClick={() => chooseFilter('video')} className={`inline-flex items-center gap-1.5 transition hover:text-rose-700 ${filter === 'video' ? 'font-semibold text-rose-700' : 'text-slate-500'}`}><Play size={14} className="text-rose-500" />영상 {count('video').toLocaleString()}</button>
      <button type="button" aria-pressed={filter === 'font'} onClick={() => chooseFilter('font')} className={`inline-flex items-center gap-1.5 transition hover:text-amber-700 ${filter === 'font' ? 'font-semibold text-amber-700' : 'text-slate-500'}`}><Type size={14} className="text-amber-600" />폰트 {count('font').toLocaleString()}</button>
      <button type="button" aria-pressed={filter === 'other'} onClick={() => chooseFilter('other')} className={`inline-flex items-center gap-1.5 transition hover:text-slate-800 ${filter === 'other' ? 'font-semibold text-slate-800' : 'text-slate-500'}`}><File size={14} className="text-slate-500" />기타 {count('other').toLocaleString()}</button>
    </div>
    <section className="flex min-h-0 flex-1 flex-col rounded-[18px] border border-slate-200/70 bg-white p-4 shadow-card lg:rounded-[22px] lg:p-5">
      <div className="mb-4 flex shrink-0 flex-wrap items-center justify-between gap-3">
        <div className="min-w-56 flex-1"><h3 className="text-lg font-semibold">미디어 관리</h3>
          <p className="mt-1 text-xs leading-5 text-slate-500">노트나 디자인에서 쓰는 원래 이름을 우선합니다. 새 폰트나 <code>_이름</code>으로만 쓰는 파일에는 <code>_</code>를 자동으로 붙입니다.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <MediaHistoryButtons history={history} onChange={changeDeletion}
            disabled={loading || saving || bulkBusy || renaming || deleteBusy || !!editing || !!deleteConfirm || !!library || !!designTarget} />
          <button onClick={() => void addFiles()} disabled={loading || saving || bulkBusy || renaming || deleteBusy}
            className="inline-flex h-10 items-center gap-2 rounded-xl border border-slate-200 px-3 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"><Plus size={15} />파일 추가</button>
        </div>
      </div>
      <div className="mb-3 flex shrink-0 gap-2"><input aria-label="파일명 검색" value={query} onChange={(event) => { changePage(0); setQuery(event.target.value) }} placeholder="파일명 검색" className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm" /><button disabled={bulkBusy || !!editing || renaming || !(checked.size || visible.length)}
          aria-haspopup="dialog" onClick={() => void openLibrary()} className="rounded-xl border border-slate-200 px-3 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40">
          파일 정보·일괄 관리
        </button><button onClick={() => void inspect()} className="inline-flex items-center gap-2 rounded-xl border border-slate-200 px-3 text-xs font-semibold text-slate-700 hover:bg-slate-50"><ScanSearch size={15} />미디어 검사</button><button onClick={() => onExport(filter === 'all' ? undefined : filter)} className="inline-flex w-28 shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl bg-[#151d31] text-sm font-semibold text-white"><Download size={15} />{exportLabel}</button></div>
      {error && <p role="alert" className="mb-3 rounded-xl bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">{error}</p>}
      {(visible.length > 0 || checked.size > 0) && <div className="mb-2 flex shrink-0 flex-wrap items-center gap-3 px-1 text-xs text-slate-500">
        <label className="inline-flex items-center gap-2 font-medium"><input type="checkbox" disabled={!visible.length || bulkBusy}
          checked={allVisibleChecked} ref={(box) => { if (box) box.indeterminate = selectedMatches > 0 && !allVisibleChecked }}
          onChange={() => toggleCheckedAll(visible.map((item) => item.stored_name), allVisibleChecked)}
          className="h-4 w-4 rounded border-slate-300" />{filter === 'all' && !query ? '전체 선택' : '검색 결과 전체 선택'}</label>
        {checked.size > 0 && <span role="status" className="rounded-full bg-slate-100 px-2.5 py-1 font-semibold text-slate-600">{checked.size}개 선택됨{selectedMatches < checked.size && ` (숨겨진 선택 ${checked.size - selectedMatches}개 포함)`}</span>}
        {checked.size > 0 && <div className="ml-auto flex gap-2">
          <button disabled={bulkBusy} onClick={() => setChecked(new Set())} className="rounded-lg px-2 py-1.5 text-slate-700 hover:bg-slate-50">선택 해제</button>
          <button disabled={bulkBusy} onClick={exportSelected} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"><Download size={13} />선택 항목 추출</button>
          <button disabled={bulkBusy} onClick={() => void confirmRemove(items.filter((item) => checked.has(item.stored_name)))} className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold text-rose-600 hover:bg-rose-50 disabled:opacity-50"><Trash2 size={13} />선택 항목 삭제</button>
        </div>}
      </div>}
      {health && <div role="region" aria-label="미디어 검사 결과" className="mb-3 max-h-32 shrink-0 overflow-auto rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"><div className="flex items-center justify-between gap-3"><b>미디어 검사 결과</b><button onClick={() => setHealth(null)} className="font-semibold text-amber-700">닫기</button></div><div className="mt-2 space-y-1 leading-5">{health.missing.length > 0 && <p>누락된 참조 {health.missing.length}개: {health.missing.slice(0, 3).map((item) => `${item.filename} (${item.location})`).join(', ')}</p>}{health.mapped_missing.length > 0 && <p>APKG 미디어 맵에만 남은 파일 {health.mapped_missing.length}개</p>}{health.unused.length > 0 && <p>노트·디자인에서 쓰이지 않는 일반 파일 {health.unused.length}개</p>}{health.static_unreferenced.length > 0 && <p>참조되지 않는 디자인용 _ 파일 {health.static_unreferenced.length}개</p>}{health.case_collisions.length > 0 && <p>대소문자 충돌 {health.case_collisions.length}개</p>}{health.unindexed_entries.length > 0 && <p>미디어 맵에 없는 APKG 항목 {health.unindexed_entries.length}개</p>}{health.missing.length + health.mapped_missing.length + health.unused.length + health.static_unreferenced.length + health.case_collisions.length + health.unindexed_entries.length === 0 && <p>누락·중복·미사용 참조를 찾지 못했습니다.</p>}</div></div>}
      <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto rounded-xl border border-slate-200">
        {visible.length === 0 ? <div role="status" className="grid h-full min-h-40 place-items-center px-4 text-center text-sm text-slate-600">
          {loading ? '미디어를 불러오는 중…' : items.length ? '검색 결과가 없습니다.' : '추가한 이미지, 음성, 영상, 폰트 파일이 여기에 표시됩니다.'}
        </div> : visible.slice(offset, offset + pageSize).map((item) => {
          const selected = checked.has(item.stored_name)
          const active = playing === item.stored_name
          const action = 'inline-flex h-9 w-9 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-50 hover:text-slate-800 disabled:opacity-50'
          return <div id={`media-${item.stored_name}`} key={item.stored_name} role="group" aria-label={`${item.name} · ${mediaTypeLabels[item.type]}`}
            className={`flex flex-wrap items-center gap-3 border-b border-slate-100 px-4 py-3 last:border-0 ${highlighted === item.stored_name ? 'bg-violet-100 ring-2 ring-inset ring-violet-600' : selected ? 'bg-indigo-50' : ''}`}>
            <input type="checkbox" aria-label={`${item.name} 선택`} checked={selected} disabled={bulkBusy}
              onChange={() => toggleChecked(item.stored_name)} className="h-4 w-4 shrink-0 rounded border-slate-300" />
            {icon(item)}
            {editing === item.stored_name ? <input autoFocus aria-label={`${item.name} 새 파일명`} value={renameDraft} disabled={renaming}
              onChange={(event) => setRenameDraft(event.target.value)}
              onBlur={() => { if (renameSkipBlur.current) { renameSkipBlur.current = false; return } void commitRename(item) }}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing) return
                if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur() }
                else if (event.key === 'Escape') {
                  event.preventDefault()
                  event.stopPropagation()
                  renameSkipBlur.current = true
                  setEditing('')
                  setRenameDraft(item.name)
                  event.currentTarget.parentElement?.querySelector<HTMLButtonElement>('[title="파일명 수정"]')?.focus()
                }
              }} className="min-w-0 flex-1 rounded-lg border border-indigo-300 bg-white px-2.5 py-1.5 text-sm text-slate-700" />
              : <span className="min-w-0 flex-1 truncate text-sm font-medium" title={item.name}>{item.name}
                <small className="ml-2 text-xs font-normal text-slate-600">{formatSize(item.size)}</small>
              </span>}
            {item.type === 'audio' && <button aria-label={`${item.name} ${active ? '정지' : '듣기'}`} onClick={() => void play(item)}
              className={`inline-flex h-9 items-center gap-2 rounded-lg px-3 text-xs font-semibold ${active ? 'bg-violet-600 text-white' : 'bg-violet-50 text-violet-700'}`}>{active ? '■ 정지' : '▶ 듣기'}</button>}
            {item.type === 'video' && <button aria-label={`${item.name} 영상 미리보기`} aria-haspopup="dialog" onClick={() => setPreview(item)}
              className="inline-flex h-9 items-center gap-2 rounded-lg bg-violet-50 px-3 text-xs text-violet-700"><Play size={14} />미리보기</button>}
            <button title="사용처 보기" aria-label={`${item.name} 사용처 보기`} aria-haspopup="dialog" disabled={usageBusy} onClick={() => void showUsage(item)} className={action}><Link2 size={15} /></button>
            <button title={copyLabel(item)} aria-label={`${item.name} ${copyLabel(item)}`} onClick={() => void copyReference(item)} className={action}><Copy size={15} /></button>
            {item.name.startsWith('_')
              ? <span role="img" title="디자인용 파일" aria-label={`${item.name} 디자인용 파일`}
                  className="inline-flex h-9 w-9 items-center justify-center text-indigo-600"><Palette size={15} /></span>
              : <button title="디자인용으로 지정" aria-label={`${item.name} 디자인용으로 지정`} aria-haspopup="dialog"
                  disabled={!!editing || saving || bulkBusy || renaming || deleteBusy}
                  onClick={() => setDesignTarget(item)} className={action}><Palette size={15} /></button>}
            <button title="파일명 수정" aria-label={`${item.name} 파일명 수정`} disabled={saving || bulkBusy || renaming || deleteBusy}
              onClick={() => beginRename(item)} className={action}><Pencil size={15} /></button>
            <button title="저장" aria-label={`${item.name} 저장`} onClick={() => void downloadOne(item)} className={action}><Download size={15} /></button>
            <button aria-label={`${item.name} 삭제`} aria-haspopup="dialog" disabled={bulkBusy} onClick={() => void confirmRemove([item])}
              className="inline-flex h-9 items-center gap-2 rounded-lg px-3 text-xs font-semibold text-rose-700 hover:bg-rose-50"><Trash2 size={14} />삭제</button>
          </div>
        })}
      </div>
      {visible.length > 0 && <MediaPagination total={visible.length} current={current} pages={pages} sizes={pageSizes}
        pageSize={pageSize} onPage={changePage} onPageSize={size => {
          localStorage.setItem(pageSizeKey, String(size))
          setPageSize(size)
          changePage(0)
        }} />}
    </section>
    {library && <MediaLibraryDialog items={library.items} scope={library.scope} onCancel={() => setLibrary(null)}
      onChange={result => {
        playbackRequestRef.current += 1
        disposeAudio()
        setPlaying('')
        setItems(result.items)
        setChecked(new Set())
        setHealth(null)
        setLibrary(null)
        changePage(0)
        window.dispatchEvent(new CustomEvent('ankihelper:media-changed', { detail: { workspace: result.workspace } }))
        notify('미디어 변경을 반영했습니다. Ctrl+S로 APKG를 저장하세요.')
      }} />}
    {preview && <Dialog label={`${preview.name} 미리보기`} onDismiss={() => setPreview(null)} dismissOnBackdrop className="fixed inset-0 grid place-items-center bg-slate-950/60 p-4">
      <div className="w-full max-w-3xl rounded-2xl bg-white p-4 shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between gap-3"><span className="truncate">{preview.name}</span><button onClick={() => setPreview(null)} className="rounded-lg border px-3 py-1.5 text-xs font-semibold">닫기</button></div>
        {preview.type === 'image'
          ? <img src={api.mediaUrl(preview.stored_name, preview.name)} alt={preview.name} className="mx-auto max-h-[70vh] max-w-full object-contain" />
          : <video aria-label={preview.name} src={api.mediaUrl(preview.stored_name, preview.name)} controls autoPlay className="max-h-[70vh] w-full rounded-xl bg-slate-950" />}
      </div>
    </Dialog>}
    {designTarget && !saving && <Modal
      title="디자인용 파일로 지정할까요?"
      description={<>
        <p className="mb-2 break-all font-semibold text-slate-700">{designTarget.name} → _{designTarget.name}</p>
        파일명 앞에 <code>_</code>를 붙이고 노트와 카드 디자인의 파일 참조도 함께 바꿉니다.
      </>}
      confirmLabel={renaming ? '변경 중…' : '디자인용으로 지정'}
      onCancel={renaming ? undefined : () => setDesignTarget(null)}
      onConfirm={() => commitRename(designTarget, '_' + designTarget.name)}
    />}
    {deleteConfirm && !saving && <Modal
      title={deleteConfirm.targets.length === 1 ? `'${deleteConfirm.targets[0].name}'을(를) 제거할까요?` : `선택한 ${deleteConfirm.targets.length}개 파일을 제거할까요?`}
      description={deleteConfirmDescription(deleteConfirm)}
      tone="danger"
      confirmLabel={deleteBusy ? '삭제 중…' : '삭제'}
      onCancel={deleteBusy ? undefined : () => setDeleteConfirm(null)}
      onConfirm={() => void performDelete()}
    />}
    {usage && (() => {
      const cardSides = new Map<string, { front: boolean; back: boolean }>()
      const otherRefs: MediaReference[] = []
      for (const reference of usage.references) {
        if (reference.card && reference.side) {
          const entry = cardSides.get(reference.card) ?? { front: false, back: false }
          entry[reference.side] = true
          cardSides.set(reference.card, entry)
        } else {
          otherRefs.push(reference)
        }
      }
      const sidePill = (label: string, used: boolean) => <span className={`inline-flex h-6 items-center rounded-md px-2 text-[11px] ${used ? 'bg-indigo-600 text-white' : 'bg-slate-100 text-slate-600'}`}>{label} {used ? '사용' : '미사용'}</span>
      return <Dialog label={`${usage.item.name} 사용처`} onDismiss={() => setUsage(null)} dismissOnBackdrop className="fixed inset-0 grid place-items-center bg-slate-950/60 p-4"><div className="w-full max-w-lg rounded-2xl bg-white p-5 shadow-2xl" onClick={(event) => event.stopPropagation()}>
        <div className="mb-1 flex items-center justify-between gap-3"><b className="truncate">{usage.item.name} 사용처</b><button onClick={() => setUsage(null)} className="rounded-lg border px-3 py-1.5 text-xs font-semibold">닫기</button></div>
        <p className="mb-3 text-xs text-slate-400">{usage.references.length}곳에서 참조 중</p>
        {usage.references.length === 0
          ? <p className="rounded-xl bg-slate-50 px-3 py-3 text-sm text-slate-500">이 파일을 사용하는 카드·디자인이 없습니다.</p>
          : <ul className="max-h-80 space-y-1.5 overflow-y-auto">
            {[...cardSides.entries()].map(([card, sides]) => <li key={card} className="flex items-center justify-between gap-3 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-sm text-slate-700"><span className="min-w-0 truncate">{card}</span><span className="flex shrink-0 gap-1">{sidePill('앞면', sides.front)}{sidePill('뒷면', sides.back)}</span></li>)}
            {otherRefs.map((reference, index) => <li key={index} className="rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-sm text-slate-700">{reference.location}</li>)}
          </ul>}
      </div></Dialog>
    })()}
  </div>
  {hoverPreview && <div className="pointer-events-none fixed bottom-6 right-6 z-[200] rounded-2xl border border-slate-200 bg-white p-3 shadow-2xl"><img src={api.mediaUrl(hoverPreview.stored_name, hoverPreview.name)} alt="" className="max-h-64 max-w-64 rounded-lg object-contain" /><p className="mt-2 max-w-64 truncate text-xs font-medium text-slate-600">{hoverPreview.name}</p></div>}
  </fieldset>
}
