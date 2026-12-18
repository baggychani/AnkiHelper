import { useEffect, useRef, type CSSProperties } from 'react'
import '../vendor/gc-delete-button.js'

declare global {
  // eslint-disable-next-line @typescript-eslint/no-namespace
  namespace JSX {
    interface IntrinsicElements {
      'gc-delete-button': React.DetailedHTMLProps<React.HTMLAttributes<HTMLElement>, HTMLElement> & {
        variant?: string; duration?: number; strands?: number; tint?: string; cancel?: string; label?: string; disabled?: boolean
      }
    }
  }
}

// 짧게 누르기(탭)로 볼 진행률. 4초 기준 약 0.25초.
const TAP = 0.06

type Props = {
  label: string
  /** 끝까지 눌렀을 때 한 번 */
  onConfirm: () => void
  /** 길게 누르기 어려운 사람을 위한 확인창 경로: 짧게 눌렀을 때 */
  onTap?: () => void
  disabled?: boolean
  duration?: number
}

/** 길게 눌러 실행하는 위험 버튼 (gc-delete-button · 마지막 한 올). */
export function HoldButton({ label, onConfirm, onTap, disabled, duration = 4000 }: Props) {
  const ref = useRef<HTMLElement>(null)
  const handlers = useRef({ onConfirm, onTap })
  useEffect(() => { handlers.current = { onConfirm, onTap } })
  useEffect(() => {
    const element = ref.current
    if (!element) return
    let peak = 0
    const start = () => { peak = 0 }
    const progress = (e: Event) => { peak = Math.max(peak, (e as CustomEvent<{ progress: number }>).detail?.progress ?? 0) }
    // 끊어진 조각이 튕기는 모습(약 0.5초)을 보여 준 뒤에 실행한다.
    let timer = 0
    const confirm = () => { timer = window.setTimeout(() => handlers.current.onConfirm(), 520) }
    const cancel = () => { if (peak < TAP) handlers.current.onTap?.() }
    element.addEventListener('gc-start', start)
    element.addEventListener('gc-progress', progress)
    element.addEventListener('gc-confirm', confirm)
    element.addEventListener('gc-cancel', cancel)
    return () => {
      window.clearTimeout(timer)
      element.removeEventListener('gc-start', start)
      element.removeEventListener('gc-progress', progress)
      element.removeEventListener('gc-confirm', confirm)
      element.removeEventListener('gc-cancel', cancel)
    }
  }, [])
  // 글꼴은 앱을 따르고, 색은 앱의 rose 계열로 맞춘다.
  const style = {
    fontSize: 15,
    '--gc-fill': '#e11d48',
    '--gc-danger': '#be123c',
    '--gc-text': '#0f172a',
    '--gc-focus': '#6366f1',
    '--gc-weight': 600,
    '--gc-label-size': '17px',
  } as CSSProperties
  return <gc-delete-button ref={ref} variant="last-thread" duration={duration} strands={5} tint="on" cancel="smooth"
    label={label} disabled={disabled || undefined} style={style} data-testid="hold-button" />
}
