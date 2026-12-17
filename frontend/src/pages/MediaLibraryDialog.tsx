import { open } from '@tauri-apps/plugin-dialog'
import { useEffect, useMemo, useState } from 'react'
import { Dialog } from '../components/Dialog'
import type { MediaItem } from '../api'
import {
  buildRequest, duplicateGroups, library, matchReplacementFiles, renamed, sortedFiles,
  type LibraryResult, type LibraryScan, type RenameOptions, type Request, type Review, type Sort,
} from './mediaLibrary'

const labels = { info: '파일 정보', merge: '중복 통합', rename: '이름 변경', replace: '파일 교체' }
const renameLabels = { prefix: '앞에 붙이기', suffix: '뒤에 붙이기', find: '찾을 문자', replacement: '바꿀 문자' }
const button = 'rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-45'
const primary = 'rounded-lg bg-indigo-600 px-4 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-45'
const input = 'w-full min-w-0 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-indigo-500'
const row = 'grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_6rem] items-center gap-3 border-b border-slate-100 px-3 py-2 text-left [overflow-wrap:anywhere]'
const pageSize = 40
type Mode = keyof typeof labels

function size(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

function Pagination({ page, count, onChange }: { page: number; count: number; onChange: (next: number) => void }) {
  if (count <= pageSize) return null
  return <nav aria-label="파일 정보 페이지" className="flex items-center justify-end gap-2">
    <button className={button} disabled={page === 0} onClick={() => onChange(page - 1)}>이전</button>
    <span>{page + 1} / {Math.ceil(count / pageSize)}</span>
    <button className={button} disabled={(page + 1) * pageSize >= count} onClick={() => onChange(page + 1)}>다음</button>
  </nav>
}

export function MediaLibraryDialog({ items, scope, onCancel, onChange }: {
  items: MediaItem[]
  scope: string
  onCancel: () => void
  onChange: (next: LibraryResult) => void
}) {
  const [scan, setScan] = useState<LibraryScan | null>(null)
  const [mode, setMode] = useState<Mode>('info')
  const [sort, setSort] = useState<Sort>('size')
  const [page, setPage] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const [keepers, setKeepers] = useState<Record<string, string>>({})
  const [rules, setRules] = useState<RenameOptions>({ prefix: '', suffix: '', find: '', replacement: '' })
  const [files, setFiles] = useState<string[]>([])
  const [review, setReview] = useState<{ request: Request; data: Review } | null>(null)

  useEffect(() => {
    let active = true
    library.inspect().then(result => {
      if (!active) return
      const expected = new Map(result.items.map(item => [item.stored_name, item.name]))
      if (items.some(item => item.name !== expected.get(item.stored_name))) {
        throw new Error('미디어가 달라졌습니다. 창을 닫고 다시 선택해 주세요.')
      }
      setScan(result)
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : '파일 정보를 확인할 수 없습니다.')
    }).finally(() => { if (active) setBusy(false) })
    return () => { active = false }
  }, [items])

  const sorted = useMemo(() => {
    const ids = new Set(items.map(item => item.stored_name))
    return sortedFiles(scan?.items.filter(item => ids.has(item.stored_name)) ?? [], sort)
  }, [items, scan, sort])
  const groups = useMemo(() => duplicateGroups(scan?.groups ?? [], items), [items, scan])
  const matching = useMemo(() => matchReplacementFiles(items, files), [items, files])
  const changes = useMemo(() => {
    if (mode === 'info') return null
    if (mode === 'replace') return buildRequest(mode, items, matching.targets)
    const targets: Record<string, string> = {}
    if (mode === 'rename') {
      for (const item of items) {
        const name = renamed(item.name, rules)
        if (name !== item.name) targets[item.stored_name] = name
      }
    } else {
      for (const group of groups) {
        const keep = keepers[group[0].stored_name]
        if (keep) for (const item of group) if (item.name !== keep) targets[item.stored_name] = keep
      }
    }
    return buildRequest(mode, items, targets)
  }, [mode, matching, items, rules, groups, keepers])

  const preview = async () => {
    if (!changes || busy) return
    setBusy(true)
    setError('')
    try {
      setReview({ request: changes, data: await library.preview(changes) })
      setPage(0)
    } catch (err) {
      setError(err instanceof Error ? err.message : '변경 사항을 확인할 수 없습니다.')
    } finally { setBusy(false) }
  }
  const apply = async () => {
    if (!review || busy) return
    setBusy(true)
    setError('')
    try {
      onChange(await library.apply(review.request, review.data.token))
    } catch (err) {
      setReview(null)
      setPage(0)
      setError(err instanceof Error ? err.message : '변경 사항을 반영하지 못했습니다.')
    } finally { setBusy(false) }
  }
  const selectFiles = async () => {
    setError('')
    try {
      const paths = await open({ multiple: true })
      if (paths) setFiles(typeof paths === 'string' ? [paths] : paths)
    } catch { setError('교체할 파일을 선택하지 못했습니다.') }
  }
  const offset = page * pageSize
  const count = review?.data.changes.length ?? (mode === 'info' ? sorted.length : mode === 'merge' ? groups.length : 0)
  const targets = changes ? Object.keys(changes.targets).length : 0

  return <Dialog label="파일 정보·일괄 관리" onDismiss={busy && scan ? undefined : onCancel}>
    <div className="flex max-h-[calc(100vh-40px)] w-full max-w-3xl flex-col overflow-hidden rounded-[22px] bg-white text-sm shadow-2xl">
      <header className="space-y-2 border-b px-5 py-4">
        <h3 className="text-lg">{review ? `${labels[mode]} · 변경 미리보기` : '파일 정보·일괄 관리'}</h3>
        <p className="text-xs text-slate-600">{scope} · {items.length.toLocaleString()}개</p>
        {scan && !review && <div className="flex flex-wrap gap-2" role="group" aria-label="미디어 관리 작업">
          {(Object.keys(labels) as Mode[]).map(key => <button key={key} aria-pressed={mode === key} disabled={busy}
            className={button + ' aria-pressed:border-indigo-600 aria-pressed:font-semibold aria-pressed:underline'}
            onClick={() => { setMode(key); setPage(0); setError('') }}>{labels[key]}{key === 'merge' && ` (${groups.length})`}</button>)}
        </div>}
      </header>
      <fieldset disabled={busy} aria-busy={busy} className="min-h-0 min-w-0 space-y-3 overflow-y-auto p-5 [scrollbar-gutter:stable]">
        {error && <p role="alert" className="break-all rounded-lg bg-amber-50 p-3 text-amber-950">{error}</p>}
        {busy && <p role="status">{scan ? '처리 중…' : '파일 내용과 크기, 재생 길이, 해상도를 확인하는 중…'}</p>}
        {review ? <>
          <p>작업본의 파일 {review.data.changes.length.toLocaleString()}개에 적용합니다. 원본 APKG는 저장 전까지 유지됩니다.</p>
          {mode !== 'replace' && <p className="rounded-lg bg-amber-50 p-3 text-amber-950">
            {mode === 'merge' && '남길 파일에 참조를 모으고 나머지 중복 파일을 제거합니다. '}
            노트·템플릿·CSS에서 인식한 참조를 함께 바꿉니다. 동적으로 조합한 파일명은 직접 확인하세요. 기존 노트 편집 취소 이력은 초기화됩니다.
          </p>}
          <div className={row + ' bg-slate-50'}><span>기존 파일</span><span>{mode === 'replace' ? '교체할 원본' : '변경 후'}</span><span>사용처</span></div>
          {review.data.changes.slice(offset, offset + pageSize).map(change => <div key={change.name} className={row}>
            <span>{change.name} · {size(change.size)}</span>
            <span>{change.target}{mode === 'replace' && ` · ${size(change.new_size)}`}</span>
            <span>{change.references.toLocaleString()}곳</span>
          </div>)}
        </> : scan && <>
          {mode === 'info' && <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p>총 {size(sorted.reduce((sum, item) => sum + item.size, 0))} · 압축 해제 후 기준</p>
              <select aria-label="파일 정렬" className={button} value={sort} onChange={e => { setSort(e.target.value as Sort); setPage(0) }}>
                <option value="size">용량 큰 순</option><option value="small">용량 작은 순</option>
                <option value="duration">음성 긴 순</option><option value="pixels">해상도 높은 순</option><option value="name">파일명순</option>
              </select>
            </div>
            <div className={row + ' bg-slate-50'}><span>파일명</span><span>음성 길이 / 이미지 해상도</span><span>용량</span></div>
            {sorted.slice(offset, offset + pageSize).map(item => <div key={item.stored_name} className={row}>
              <span>{item.name}</span>
              <span>{item.duration ? `${item.duration}초` : item.width ? `${item.width} × ${item.height} px` : '—'}</span>
              <span>{size(item.size)}</span>
            </div>)}
          </>}
          {mode === 'merge' && <>
            <p>{groups.length ? '내용이 완전히 같은 파일끼리 묶었습니다. 통합할 그룹별로 남길 파일을 선택하세요.' : '내용이 같은 파일이 없습니다.'}</p>
            {groups.slice(offset, offset + pageSize).map((group, index) => {
              const key = group[0].stored_name
              return <div key={key} className="space-y-2 rounded-lg border border-slate-200 p-3">
                <div className="break-all text-xs text-slate-600">{group.map(item => item.name).join(' · ')}</div>
                <label className="flex items-center gap-2"><span className="shrink-0">그룹 {offset + index + 1} 남길 파일</span>
                  <select className={input} value={keepers[key] ?? ''} onChange={e => setKeepers({ ...keepers, [key]: e.target.value })}>
                    <option value="">통합하지 않음</option>
                    {group.map(item => <option key={item.stored_name} value={item.name}>{item.name}</option>)}
                  </select>
                </label>
              </div>
            })}
          </>}
          {mode === 'rename' && <>
            <p>확장자와 디자인용 첫 밑줄은 유지합니다. 찾을 문자를 비우면 앞뒤만 바꿉니다.</p>
            <div className="grid grid-cols-2 gap-3">
              {(Object.keys(renameLabels) as (keyof RenameOptions)[]).map(key =>
                <label key={key}>{renameLabels[key]}<input className={input} value={rules[key]}
                  onChange={e => setRules({ ...rules, [key]: e.target.value })} /></label>)}
            </div>
          </>}
          {mode === 'replace' && <>
            <p>선택한 원본의 내용으로 교체합니다. 덱 안의 파일 이름은 그대로 두고 이 파일을 사용하는 모든 곳에 적용합니다.</p>
            <p className="text-slate-600">여러 파일을 교체할 때는 파일명이 일치해야 합니다. 하나씩 선택하면 같은 확장자의 다른 파일도 쓸 수 있습니다.</p>
            <button className={button} onClick={() => void selectFiles()}>교체할 원본 선택</button>
            {files.length > 0 && <div className="space-y-2 break-all text-xs">
              <p>연결된 파일 {targets}개</p>
              {!!matching.missing.length && <p>교체 제외 · 일치하는 원본이 없거나 여러 개임 ({matching.missing.length}) · {matching.missing.join(', ')}</p>}
              {!!matching.unused.length && <p>사용하지 않는 원본 ({matching.unused.length}) · {matching.unused.join(', ')}</p>}
            </div>}
          </>}
        </>}
      </fieldset>
      <footer className="flex flex-wrap items-center justify-end gap-2 border-t bg-slate-50 px-5 py-3">
        <div className="mr-auto"><Pagination page={page} count={count} onChange={setPage} /></div>
        {review && <button className={button} disabled={busy} onClick={() => { setReview(null); setPage(0) }}>조건 수정</button>}
        <button className={button} disabled={!!scan && busy} onClick={onCancel}>{review ? '취소' : '닫기'}</button>
        {review ? <button className={primary} disabled={busy} onClick={() => void apply()}>{review.data.changes.length}개 반영</button>
          : changes && <button className={primary} disabled={!targets || busy} onClick={() => void preview()}>변경 미리보기 ({targets})</button>}
      </footer>
    </div>
  </Dialog>
}
