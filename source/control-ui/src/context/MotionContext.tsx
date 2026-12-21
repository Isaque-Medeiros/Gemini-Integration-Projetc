import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

const STORAGE_KEY = 'climo_animations_enabled'

interface MotionContextValue {
  animationsEnabled: boolean
  prefersReducedMotion: boolean
  setAnimationsEnabled: (enabled: boolean) => void
  toggleAnimations: () => void
  hydrateFromSettings: (serverValue: boolean | undefined) => void
}

const MotionContext = createContext<MotionContextValue>({
  animationsEnabled: true,
  prefersReducedMotion: false,
  setAnimationsEnabled: () => {},
  toggleAnimations: () => {},
  hydrateFromSettings: () => {},
})

function readSystemReducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

function readInitialEnabled(): boolean {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved === '1' || saved === 'true') return true
    if (saved === '0' || saved === 'false') return false
  } catch {
    // ignore storage errors
  }
  return !readSystemReducedMotion()
}

export function MotionProvider({ children }: { children: ReactNode }) {
  const [prefersReducedMotion, setPrefersReducedMotion] = useState<boolean>(readSystemReducedMotion)
  const [animationsEnabled, setAnimationsState] = useState<boolean>(readInitialEnabled)

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)')
    const onChange = (ev: MediaQueryListEvent) => setPrefersReducedMotion(ev.matches)
    if (mq.addEventListener) {
      mq.addEventListener('change', onChange)
      return () => mq.removeEventListener('change', onChange)
    }
    return undefined
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.dataset.motion = animationsEnabled ? 'on' : 'off'
    try {
      localStorage.setItem(STORAGE_KEY, animationsEnabled ? '1' : '0')
    } catch {
      // ignore storage errors
    }
  }, [animationsEnabled])

  const setAnimationsEnabled = useCallback((enabled: boolean) => {
    setAnimationsState(Boolean(enabled))
  }, [])

  const toggleAnimations = useCallback(() => {
    setAnimationsState((prev) => !prev)
  }, [])

  const hydrateFromSettings = useCallback((serverValue: boolean | undefined) => {
    if (typeof serverValue !== 'boolean') return
    try {
      // Respeita preferência explícita salva neste dispositivo; senão usa valor do servidor
      if (localStorage.getItem(STORAGE_KEY) !== null) return
    } catch {
      // ignore
    }
    setAnimationsState(serverValue)
  }, [])

  const value = useMemo<MotionContextValue>(
    () => ({
      animationsEnabled,
      prefersReducedMotion,
      setAnimationsEnabled,
      toggleAnimations,
      hydrateFromSettings,
    }),
    [animationsEnabled, prefersReducedMotion, setAnimationsEnabled, toggleAnimations, hydrateFromSettings],
  )

  return <MotionContext.Provider value={value}>{children}</MotionContext.Provider>
}

export function useMotion(): MotionContextValue {
  return useContext(MotionContext)
}
