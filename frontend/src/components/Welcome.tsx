import { useCallback, useEffect, useRef, type CSSProperties } from 'react'
import { FileSpreadsheet, FolderOpen, LoaderCircle } from 'lucide-react'
import wand from '../assets/welcome-wand.webp'
import wandStill from '../assets/welcome-wand-still.webp'

const WELCOME_AURORA_ENABLED = false
const WELCOME_POINTER_TRACKING_ENABLED = false

function WelcomeWand() {
  const lastCast = useRef(0)

  return (
    <picture aria-hidden="true" className="welcome-rise mx-auto mb-2 block size-24 lg:mb-3 lg:size-[108px]">
      <source media="(prefers-reduced-motion: reduce)" srcSet={wandStill} />
      <img
        className="welcome-wand"
        src={wand}
        width={108}
        height={108}
        alt=""
        draggable={false}
        onLoad={() => { lastCast.current = performance.now() }}
        onPointerEnter={({ currentTarget }) => {
          // Replay the single-pass WebP only after the last sparkle has faded.
          if (currentTarget.currentSrc === currentTarget.src && performance.now() - lastCast.current > 2200) {
            currentTarget.src = wand
          }
        }}
      />
    </picture>
  )
}

export function Welcome({ onOpen, busy, dragActive }: { onOpen: () => void; busy: boolean; dragActive: boolean }) {
  const rootRef = useRef<HTMLDivElement>(null)
  const targetRef = useRef({ x: 50, y: 50 })
  const currentRef = useRef({ x: 50, y: 50 })
  const frameRef = useRef<number>()
  const motionEnabledRef = useRef(
    WELCOME_POINTER_TRACKING_ENABLED
      && typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  )

  useEffect(() => {
    return () => { if (frameRef.current) cancelAnimationFrame(frameRef.current) }
  }, [])

  const animatePointer = useCallback(function tick() {
    const root = rootRef.current
    if (!root || !motionEnabledRef.current) return
    const target = targetRef.current
    const current = currentRef.current
    current.x += (target.x - current.x) * 0.16
    current.y += (target.y - current.y) * 0.16
    root.style.setProperty('--welcome-x', `${current.x}%`)
    root.style.setProperty('--welcome-y', `${current.y}%`)
    root.style.setProperty('--welcome-drift-x', `${(current.x - 50) * 0.035}px`)
    root.style.setProperty('--welcome-drift-y', `${(current.y - 50) * 0.025}px`)
    if (Math.abs(target.x - current.x) + Math.abs(target.y - current.y) > 0.08) {
      frameRef.current = requestAnimationFrame(tick)
    } else {
      frameRef.current = undefined
    }
  }, [])

  const startPointerAnimation = useCallback(() => {
    if (!frameRef.current) frameRef.current = requestAnimationFrame(animatePointer)
  }, [animatePointer])

  const setPointerTarget = useCallback((clientX: number, clientY: number) => {
    const root = rootRef.current
    if (!root || !motionEnabledRef.current) return
    const rect = root.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return
    targetRef.current = {
      x: Math.min(92, Math.max(8, ((clientX - rect.left) / rect.width) * 100)),
      y: Math.min(90, Math.max(10, ((clientY - rect.top) / rect.height) * 100)),
    }
    startPointerAnimation()
  }, [startPointerAnimation])

  const resetPointer = useCallback(() => {
    targetRef.current = { x: 50, y: 50 }
    startPointerAnimation()
  }, [startPointerAnimation])

  return (
    <div
      ref={rootRef}
      className={`welcome-shell relative grid h-full min-h-0 place-items-center overflow-hidden rounded-[22px] bg-[#0d1425] px-5 transition lg:rounded-[28px] lg:px-6 ${WELCOME_POINTER_TRACKING_ENABLED ? '' : 'welcome-pointer-tracking-off'} ${dragActive ? 'ring-2 ring-cyan-200/80 ring-offset-4 ring-offset-[#eef1f7]' : ''}`}
      style={{ '--welcome-x': '50%', '--welcome-y': '50%', '--welcome-drift-x': '0px', '--welcome-drift-y': '0px' } as CSSProperties}
      onPointerMove={(event) => setPointerTarget(event.clientX, event.clientY)}
      onPointerLeave={resetPointer}
    >
      {WELCOME_AURORA_ENABLED && <div aria-hidden className="welcome-ambient pointer-events-none absolute inset-0" />}
      <div aria-hidden className="welcome-aurora-pointer pointer-events-none absolute inset-0" />
      <div aria-hidden className="welcome-glow-orb pointer-events-none absolute" />
      <div aria-hidden className="welcome-mesh pointer-events-none absolute inset-0" />
      <div className={`pointer-events-none absolute inset-4 rounded-[18px] border border-dashed border-cyan-200/0 transition lg:rounded-[24px] ${dragActive ? 'border-cyan-200/70 bg-cyan-200/[.04]' : ''}`} />
      <div className="welcome-content relative max-w-xl text-center">
        <WelcomeWand />
        <h2 className="text-[36px] font-extrabold leading-[1.14] tracking-[-.05em] text-white sm:text-[40px] lg:text-[46px]">
          <span className="welcome-rise welcome-delay-title block">복잡한 Anki 파일,</span>
          <span className="welcome-rise welcome-delay-subtitle block bg-gradient-to-r from-indigo-300 via-violet-300 to-cyan-200 bg-clip-text text-transparent">누구보다 쉽게 다루세요.</span>
        </h2>
        <p className="welcome-rise welcome-delay-copy mt-4 text-sm leading-6 text-slate-400">Excel로 새 덱을 만들거나 기존 APKG를 열어 이어서 편집할 수 있습니다.</p>
        <div className="welcome-rise welcome-delay-action mt-6 flex flex-col justify-center gap-2 sm:flex-row lg:mt-7">
          <button
            type="button"
            onClick={() => window.dispatchEvent(new Event('ankihelper:import-table'))}
            disabled={busy}
            className="welcome-action-btn welcome-action-btn-primary inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-white px-5 text-sm font-semibold text-slate-900 lg:h-12"
          >
            <FileSpreadsheet size={18} />
            엑셀로 새 덱 만들기
          </button>
          <button
            type="button"
            onClick={onOpen}
            disabled={busy}
            className="welcome-action-btn welcome-action-btn-secondary inline-flex h-11 items-center justify-center gap-2 rounded-xl border border-white/20 bg-white/5 px-5 text-sm font-semibold text-white lg:h-12"
          >
            {busy ? <LoaderCircle className="animate-spin" size={18} /> : <FolderOpen size={18} />}
            기존 파일 열기
          </button>
        </div>
      </div>
    </div>
  )
}


