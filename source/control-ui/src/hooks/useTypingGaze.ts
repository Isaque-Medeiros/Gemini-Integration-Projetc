import { useCallback, useEffect, useRef, useState } from 'react'

export interface GazeTarget {
  x: number
  y: number
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v))
}

/**
 * Faz os olhos do Climo acompanharem ao vivo a digitação (posição do cursor /
 * comprimento do texto) e, quando ocioso no desktop, seguirem sutilmente o
 * ponteiro do mouse. Usa apenas números normalizados (-1..1) para manter o
 * rendering 100% em transform GPU-only (leve até no Galaxy A16 Lite).
 */
export function useTypingGaze(enabled: boolean) {
  const [gaze, setGaze] = useState<GazeTarget>({ x: 0, y: 0 })
  const [isTyping, setIsTyping] = useState(false)
  const typingTimerRef = useRef<number | null>(null)
  const rafRef = useRef<number | null>(null)
  const pointerPendingRef = useRef<GazeTarget | null>(null)

  const clearTimer = () => {
    if (typingTimerRef.current !== null) {
      window.clearTimeout(typingTimerRef.current)
      typingTimerRef.current = null
    }
  }

  const updateFromTextarea = useCallback(
    (el: HTMLTextAreaElement | null) => {
      if (!enabled || !el) {
        setGaze({ x: 0, y: 0 })
        setIsTyping(false)
        return
      }
      const value = el.value || ''
      const caret = typeof el.selectionStart === 'number' ? el.selectionStart : value.length
      if (!value.length) {
        setGaze({ x: 0, y: 0.45 })
        setIsTyping(true)
        clearTimer()
        typingTimerRef.current = window.setTimeout(() => {
          setIsTyping(false)
          setGaze({ x: 0, y: 0 })
        }, 1200)
        return
      }

      // Estima a coluna atual relativa à largura do campo para um olhar super natural
      const lineStart = value.lastIndexOf('\n', Math.max(0, caret - 1)) + 1
      const lineEndIdx = value.indexOf('\n', caret)
      const lineText = value.slice(lineStart, lineEndIdx === -1 ? value.length : lineEndIdx)
      const col = caret - lineStart
      const approxCharsPerLine = Math.max(24, Math.min(72, Math.floor((el.clientWidth || 320) / 8)))
      const wrappedCol = col % approxCharsPerLine
      const lineRatio =
        lineText.length > 0 ? clamp(wrappedCol / Math.min(approxCharsPerLine, Math.max(20, lineText.length + 6)), 0, 1) : 0.5

      // Olha da esquerda (-0.95) para a direita (+0.95) acompanhando o cursor, levemente para baixo (+0.62)
      const x = clamp((lineRatio - 0.5) * 1.9, -1, 1)
      const y = clamp(0.55 + Math.min(0.3, (value.length / 260) * 0.3), -1, 1)

      setIsTyping(true)
      setGaze({ x, y })
      clearTimer()
      typingTimerRef.current = window.setTimeout(() => {
        setIsTyping(false)
        setGaze({ x: 0, y: 0 })
      }, 1600)
    },
    [enabled],
  )

  const handleTypingBlur = useCallback(() => {
    clearTimer()
    setIsTyping(false)
    setGaze({ x: 0, y: 0 })
  }, [])

  // Acompanhamento sutil do mouse no desktop quando ocioso (ignora toque)
  useEffect(() => {
    if (!enabled) {
      setGaze({ x: 0, y: 0 })
      setIsTyping(false)
      return undefined
    }
    const isFinePointer =
      typeof window !== 'undefined' &&
      Boolean(window.matchMedia?.('(hover: hover) and (pointer: fine)').matches)
    if (!isFinePointer) return undefined

    const onMove = (ev: PointerEvent) => {
      if (isTyping || ev.pointerType !== 'mouse') return
      const w = window.innerWidth || 1280
      const h = window.innerHeight || 720
      const nx = clamp(((ev.clientX / w) - 0.5) * 1.15, -0.75, 0.75)
      const ny = clamp(((ev.clientY / h) - 0.35) * 1.0, -0.55, 0.65)
      pointerPendingRef.current = { x: nx, y: ny }
      if (rafRef.current === null) {
        rafRef.current = window.requestAnimationFrame(() => {
          rafRef.current = null
          if (pointerPendingRef.current) {
            setGaze(pointerPendingRef.current)
            pointerPendingRef.current = null
          }
        })
      }
    }

    const onLeave = () => {
      if (!isTyping) setGaze({ x: 0, y: 0 })
    }

    window.addEventListener('pointermove', onMove, { passive: true })
    window.addEventListener('pointerleave', onLeave)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerleave', onLeave)
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current)
        rafRef.current = null
      }
    }
  }, [enabled, isTyping])

  useEffect(() => {
    return () => {
      clearTimer()
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current)
    }
  }, [])

  return {
    gaze: enabled ? gaze : { x: 0, y: 0 },
    isTyping: enabled && isTyping,
    updateFromTextarea,
    handleTypingBlur,
  }
}

/**
 * Mede amplitude real do microfone (0..1) via Web Audio AnalyserNode enquanto
 * o Climo está gravando áudio. Se o microfone estiver ocupado pelo Web Speech
 * API ou bloqueado, ativa um pulso suave determinístico de fallback para a
 * orelhinha continuar viva e expressiva.
 */
export function useAudioLevelMeter(active: boolean, animationsEnabled: boolean): number {
  const [level, setLevel] = useState(0)

  useEffect(() => {
    if (!active) {
      setLevel(0)
      return undefined
    }
    if (!animationsEnabled) {
      setLevel(0.45)
      return undefined
    }

    let cancelled = false
    let rafId: number | null = null
    let fallbackTimer: number | null = null
    let audioCtx: AudioContext | null = null
    let mediaStream: MediaStream | null = null

    const startFallbackPulse = () => {
      const start = performance.now()
      const tick = () => {
        if (cancelled) return
        const t = (performance.now() - start) / 1000
        const pulse = 0.28 + 0.36 * (0.5 + 0.5 * Math.sin(t * 6.5)) * (0.75 + 0.25 * Math.sin(t * 2.3))
        setLevel(clamp(pulse, 0.12, 0.85))
        fallbackTimer = window.setTimeout(tick, 65)
      }
      tick()
    }

    const setupRealAnalyser = async () => {
      const AudioCtxCtor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!AudioCtxCtor || !navigator.mediaDevices?.getUserMedia) {
        startFallbackPulse()
        return
      }
      try {
        mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true })
        if (cancelled) {
          mediaStream.getTracks().forEach((tr) => tr.stop())
          return
        }
        audioCtx = new AudioCtxCtor()
        const source = audioCtx.createMediaStreamSource(mediaStream)
        const analyser = audioCtx.createAnalyser()
        analyser.fftSize = 256
        analyser.smoothingTimeConstant = 0.72
        source.connect(analyser)

        const data = new Uint8Array(analyser.frequencyBinCount)
        let smoothed = 0.15
        let lastFrame = 0

        const sample = (ts: number) => {
          if (cancelled) return
          // ~20 fps é mais que suficiente para pulso orgânico e economiza bateria no A16 Lite
          if (ts - lastFrame >= 48) {
            lastFrame = ts
            analyser.getByteTimeDomainData(data)
            let sumSq = 0
            for (let i = 0; i < data.length; i += 1) {
              const v = (data[i] - 128) / 128
              sumSq += v * v
            }
            const rms = Math.sqrt(sumSq / data.length)
            const boosted = clamp(rms * 4.2, 0.08, 1)
            smoothed = smoothed * 0.55 + boosted * 0.45
            setLevel(smoothed)
          }
          rafId = window.requestAnimationFrame(sample)
        }
        rafId = window.requestAnimationFrame(sample)
      } catch {
        startFallbackPulse()
      }
    }

    void setupRealAnalyser()

    return () => {
      cancelled = true
      if (rafId !== null) window.cancelAnimationFrame(rafId)
      if (fallbackTimer !== null) window.clearTimeout(fallbackTimer)
      if (mediaStream) {
        mediaStream.getTracks().forEach((tr) => tr.stop())
      }
      if (audioCtx) {
        void audioCtx.close().catch(() => {})
      }
      setLevel(0)
    }
  }, [active, animationsEnabled])

  return level
}
