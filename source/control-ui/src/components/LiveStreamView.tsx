import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type WheelEvent } from 'react'
import {
  ArrowDown,
  ArrowUp,
  Camera,
  CheckCircle2,
  Clapperboard,
  Keyboard,
  Lock,
  Monitor,
  MousePointer2,
  Pause,
  Play,
  Radio,
  ShieldAlert,
  Unlock,
} from 'lucide-react'
import { controlApi, getWsUrl } from '../api'
import type { MediaArtifact, ShieldState, StreamFrameMeta, StreamStatus, StreamTelemetry } from '../types'

interface LiveStreamViewProps {
  token: string
  shield: ShieldState | null
  segurancaRestrita?: boolean
  demoMode?: boolean
  onMediaCreated: (item: MediaArtifact) => void
  onOpenMedia: (item: MediaArtifact) => void
}

export function LiveStreamView({
  token,
  shield,
  segurancaRestrita = false,
  demoMode = false,
  onMediaCreated,
  onOpenMedia,
}: LiveStreamViewProps) {
  const [status, setStatus] = useState<StreamStatus | null>(null)
  const [meta, setMeta] = useState<StreamFrameMeta | null>(null)
  const [telemetry, setTelemetry] = useState<StreamTelemetry | null>(null)
  const [paused, setPaused] = useState(false)
  const [wsState, setWsState] = useState<'connecting' | 'live' | 'paused' | 'error'>('connecting')
  const [frameUrl, setFrameUrl] = useState<string>('')
  const [notice, setNotice] = useState<string>('')
  const [errorMsg, setErrorMsg] = useState<string>('')
  const [capturingPrint, setCapturingPrint] = useState(false)
  const [recordingClip, setRecordingClip] = useState(false)
  const [lastSavedMedia, setLastSavedMedia] = useState<MediaArtifact | null>(null)
  const [remoteText, setRemoteText] = useState('')
  const [actualFps, setActualFps] = useState<number>(0)
  const [touchMode, setTouchMode] = useState<'click' | 'double_click' | 'right_click'>('click')

  const wsRef = useRef<WebSocket | null>(null)
  const imgRef = useRef<HTMLImageElement | null>(null)
  const prevUrlRef = useRef<string>('')
  const pendingMetaRef = useRef<StreamFrameMeta | null>(null)
  const fpsWindowRef = useRef<number[]>([])
  const lastMoveSentRef = useRef<number>(0)

  const refreshStatus = useCallback(async () => {
    if (demoMode) {
      const demoStatus: StreamStatus = {
        backend: 'Preview Simulado',
        dxcam_available: true,
        webrtc_available: false,
        monitor_index: 1,
        monitors: [
          {
            index: 1,
            label: 'Monitor 1 (1920x1080)',
            left: 0,
            top: 0,
            width: 1920,
            height: 1080,
            scale: 1,
            is_primary: true,
          },
        ],
        fps: 12,
        scale: 0.75,
        quality: 72,
        image_format: 'webp',
        remote_control_enabled: false,
        last_capture_ms: 8.4,
        last_dimensions: { width: 1440, height: 810 },
        frames_captured: 120,
        frames_sent: 120,
        frames_skipped: 14,
        telemetry: {
          cursor_x: 920,
          cursor_y: 480,
          active_task_id: '',
          active_step: '',
          active_action: '',
          som_boxes: [],
          updated_at: Date.now(),
        },
      }
      setStatus(demoStatus)
      setTelemetry(demoStatus.telemetry)
      return
    }
    try {
      const s = await controlApi.getStreamStatus(token)
      setStatus(s)
      setTelemetry(s.telemetry)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Falha ao consultar status do stream.')
    }
  }, [token, demoMode])

  useEffect(() => {
    void refreshStatus()
  }, [refreshStatus])

  useEffect(() => {
    return () => {
      if (prevUrlRef.current) {
        URL.revokeObjectURL(prevUrlRef.current)
        prevUrlRef.current = ''
      }
    }
  }, [])

  useEffect(() => {
    if (demoMode) {
      setWsState(paused ? 'paused' : 'live')
      setFrameUrl(paused ? '' : '../assets/showcase-workspace.jpg')
      setActualFps(paused ? 0 : 12)
      return
    }
    if (!token || paused) {
      setWsState('paused')
      wsRef.current?.close()
      wsRef.current = null
      return
    }

    let active = true
    let retryTimer: number | undefined

    const connect = () => {
      if (!active) return
      setWsState('connecting')
      const wsUrl = getWsUrl('/ws/stream', token)
      const ws = new WebSocket(wsUrl)
      ws.binaryType = 'arraybuffer'
      wsRef.current = ws

      ws.onopen = () => {
        if (active) {
          setWsState('live')
          setErrorMsg('')
        }
      }

      ws.onmessage = (evt) => {
        if (!active) return
        if (typeof evt.data === 'string') {
          try {
            const msg = JSON.parse(evt.data) as StreamFrameMeta & {
              type?: string
              status?: StreamStatus
              ok?: boolean
              erro?: string
            }
            if (msg.type === 'stream_hello' || msg.type === 'stream_status') {
              if (msg.status) {
                setStatus(msg.status)
                setTelemetry(msg.status.telemetry)
              }
            } else if (msg.type === 'frame_meta') {
              pendingMetaRef.current = msg
              setMeta(msg)
              if (msg.telemetry) setTelemetry(msg.telemetry)
            } else if (msg.type === 'frame_skip') {
              setMeta((prev) => ({ ...(prev || {}), ...msg }))
            } else if (msg.type === 'input_ack' && msg.ok === false && msg.erro) {
              setErrorMsg(msg.erro)
            }
          } catch {
            // ignore malformed packet
          }
          return
        }

        if (evt.data instanceof ArrayBuffer) {
          const fmt = pendingMetaRef.current?.format === 'webp' ? 'image/webp' : 'image/jpeg'
          const blob = new Blob([evt.data], { type: fmt })
          const nextUrl = URL.createObjectURL(blob)
          if (prevUrlRef.current) {
            URL.revokeObjectURL(prevUrlRef.current)
          }
          prevUrlRef.current = nextUrl
          setFrameUrl(nextUrl)

          const now = performance.now()
          const hist = fpsWindowRef.current
          hist.push(now)
          while (hist.length > 0 && now - hist[0] > 1000) {
            hist.shift()
          }
          setActualFps(hist.length)
        }
      }

      ws.onclose = () => {
        if (!active) return
        setWsState('error')
        retryTimer = window.setTimeout(connect, 2000)
      }

      ws.onerror = () => {
        ws.close()
      }
    }

    connect()
    return () => {
      active = false
      if (retryTimer) window.clearTimeout(retryTimer)
      wsRef.current?.close()
      wsRef.current = null
    }
  }, [token, paused, demoMode])

  const updateStreamConfig = async (
    patch: Partial<{
      monitor_index: number
      fps: number
      scale: number
      quality: number
      image_format: 'jpeg' | 'webp'
      remote_control_enabled: boolean
    }>,
  ) => {
    if (demoMode) {
      setStatus((prev) => (prev ? { ...prev, ...patch } : prev))
      return
    }
    setErrorMsg('')
    try {
      const updated = await controlApi.configureStream(token, patch)
      setStatus(updated)
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'config', ...patch }))
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao configurar stream.')
    }
  }

  const dispatchInput = useCallback(
    async (payload: {
      action: string
      nx?: number
      ny?: number
      button?: string
      delta_y?: number
      text?: string
      key?: string
    }) => {
      if (!status?.remote_control_enabled) return
      const fullPayload = { ...payload, monitor_index: status.monitor_index }
      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'input', ...fullPayload }))
        return
      }
      try {
        await controlApi.sendStreamInput(token, fullPayload)
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Falha ao enviar entrada remota.')
      }
    },
    [status?.remote_control_enabled, status?.monitor_index, token],
  )

  const calcNormalizedXY = (e: MouseEvent<HTMLImageElement>): { nx: number; ny: number } | null => {
    const img = imgRef.current
    if (!img) return null
    const rect = img.getBoundingClientRect()
    if (rect.width <= 1 || rect.height <= 1) return null
    const nx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width))
    const ny = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height))
    return { nx: Number(nx.toFixed(4)), ny: Number(ny.toFixed(4)) }
  }

  const handleStageClick = (e: MouseEvent<HTMLImageElement>) => {
    if (!status?.remote_control_enabled) return
    const coords = calcNormalizedXY(e)
    if (!coords) return
    if (touchMode === 'double_click') {
      void dispatchInput({ action: 'double_click', ...coords })
    } else if (touchMode === 'right_click') {
      void dispatchInput({ action: 'right_click', ...coords })
    } else {
      void dispatchInput({ action: 'click', ...coords, button: 'left' })
    }
  }

  const handleStageDoubleClick = (e: MouseEvent<HTMLImageElement>) => {
    if (!status?.remote_control_enabled) return
    const coords = calcNormalizedXY(e)
    if (!coords) return
    void dispatchInput({ action: 'double_click', ...coords })
  }

  const handleStageContextMenu = (e: MouseEvent<HTMLImageElement>) => {
    if (!status?.remote_control_enabled) return
    e.preventDefault()
    const coords = calcNormalizedXY(e)
    if (!coords) return
    void dispatchInput({ action: 'right_click', ...coords })
  }

  const handleStageMove = (e: MouseEvent<HTMLImageElement>) => {
    if (!status?.remote_control_enabled) return
    const now = performance.now()
    if (now - lastMoveSentRef.current < 90) return
    lastMoveSentRef.current = now
    const coords = calcNormalizedXY(e)
    if (!coords) return
    void dispatchInput({ action: 'move', ...coords })
  }

  const handleStageWheel = (e: WheelEvent<HTMLImageElement>) => {
    if (!status?.remote_control_enabled) return
    const coords = calcNormalizedXY(e)
    if (!coords) return
    const deltaY = e.deltaY > 0 ? -240 : 240
    void dispatchInput({ action: 'scroll', ...coords, delta_y: deltaY })
  }

  const handleSnapshot = async () => {
    if (demoMode) {
      setNotice('Simulação (Preview): no Windows real, o print é salvo e aparece imediatamente na Galeria.')
      return
    }
    setCapturingPrint(true)
    setErrorMsg('')
    setNotice('')
    try {
      const res = await controlApi.streamSnapshot(token, status?.monitor_index)
      if (res.media) {
        onMediaCreated(res.media)
        setLastSavedMedia(res.media)
        setNotice(`Print instantâneo salvo: ${res.media.name}`)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao capturar print.')
    } finally {
      setCapturingPrint(false)
    }
  }

  const handleClip = async () => {
    if (demoMode) {
      setNotice('Simulação (Preview): no Windows real, um clipe MP4 de 5s é gravado e disponibilizado para assistir.')
      return
    }
    setRecordingClip(true)
    setErrorMsg('')
    setNotice('')
    try {
      const res = await controlApi.streamClip(token, {
        duration_s: 5,
        monitor_index: status?.monitor_index,
      })
      if (res.media) {
        onMediaCreated(res.media)
        setLastSavedMedia(res.media)
        setNotice(`Clipe de 5s gravado: ${res.media.name}`)
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao gravar clipe do stream.')
    } finally {
      setRecordingClip(false)
    }
  }

  const activeMonitor = useMemo(() => {
    if (!status?.monitors?.length) return null
    return status.monitors.find((m) => m.index === status.monitor_index) || status.monitors[0]
  }, [status])

  const cursorOverlayPos = useMemo(() => {
    if (!telemetry || telemetry.cursor_x === null || telemetry.cursor_y === null || !activeMonitor) {
      return null
    }
    const rx = (telemetry.cursor_x - activeMonitor.left) / Math.max(1, activeMonitor.width)
    const ry = (telemetry.cursor_y - activeMonitor.top) / Math.max(1, activeMonitor.height)
    if (rx < 0 || rx > 1 || ry < 0 || ry > 1) return null
    return { leftPct: rx * 100, topPct: ry * 100 }
  }, [telemetry, activeMonitor])

  const remoteBlocked = Boolean(shield?.ativo || segurancaRestrita)

  return (
    <div className="space-y-4">
      {/* Barra superior de controle e telemetria */}
      <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="flex items-start sm:items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
            <Monitor className="w-5 h-5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-base font-bold text-[#0B1B33]">Tela ao Vivo & Controle Remoto</h2>
              <span
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md border text-[11px] font-mono font-semibold ${
                  wsState === 'live'
                    ? 'bg-[#ECFDF5] border-[#BBF7D0] text-[#15803D]'
                    : wsState === 'paused'
                      ? 'bg-[#F8FAFC] border-[#E2E8F0] text-[#5A6B85]'
                      : 'bg-[#FFFBEB] border-[#FDE68A] text-[#B45309]'
                }`}
              >
                <Radio className="w-3 h-3" />
                {wsState === 'live'
                  ? 'AO VIVO'
                  : wsState === 'paused'
                    ? 'PAUSADO'
                    : wsState === 'connecting'
                      ? 'CONECTANDO'
                      : 'RECONECTANDO'}
              </span>
            </div>
            <p className="text-xs text-[#5A6B85] font-mono tabular-nums mt-1">
              {status?.backend || 'auto'} · {actualFps}/{status?.fps || 12} FPS ·{' '}
              {(meta?.capture_ms ?? status?.last_capture_ms ?? 0).toFixed(1)} ms · Pulos:{' '}
              {meta?.frames_skipped ?? status?.frames_skipped ?? 0}
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:flex sm:flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setPaused((p) => !p)}
            className="min-h-[44px] px-3.5 py-2 rounded-xl border border-[#DCE8FF] bg-[#F8FAFF] hover:bg-[#EEF4FF] text-xs font-semibold text-[#0B1B33] inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            {paused ? <Play className="w-3.5 h-3.5 text-[#0A5CFF]" /> : <Pause className="w-3.5 h-3.5 text-[#0A5CFF]" />}
            {paused ? 'Retomar Stream' : 'Pausar'}
          </button>

          <button
            type="button"
            disabled={capturingPrint}
            onClick={() => void handleSnapshot()}
            className="min-h-[44px] px-3.5 py-2 rounded-xl border border-[#DCE8FF] bg-white hover:bg-[#EEF4FF] disabled:opacity-50 text-xs font-semibold text-[#0B1B33] inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Camera className="w-3.5 h-3.5 text-[#0A5CFF]" />
            {capturingPrint ? 'Capturando...' : 'Print Instantâneo'}
          </button>

          <button
            type="button"
            disabled={recordingClip}
            onClick={() => void handleClip()}
            className="min-h-[44px] px-3.5 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-xs font-semibold text-white inline-flex items-center justify-center gap-1.5 cursor-pointer"
          >
            <Clapperboard className="w-3.5 h-3.5" />
            {recordingClip ? 'Gravando 5s...' : 'Gravar Clipe (5s)'}
          </button>
        </div>
      </div>

      {/* Controles de Monitor, FPS, Escala e Controle Remoto */}
      <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 items-end">
        <div>
          <label htmlFor="stream-monitor" className="block text-xs font-medium text-[#5A6B85] mb-1">
            Monitor
          </label>
          <select
            id="stream-monitor"
            value={status?.monitor_index ?? 1}
            onChange={(e) => void updateStreamConfig({ monitor_index: Number(e.target.value) })}
            className="w-full min-h-[42px] text-xs font-semibold text-[#0B1B33] bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl px-3 py-2 focus:outline-none focus:border-[#0A5CFF]"
          >
            {(status?.monitors || [{ index: 1, label: 'Monitor 1 (Principal)' }]).map((m) => (
              <option key={m.index} value={m.index}>
                {m.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="stream-fps" className="block text-xs font-medium text-[#5A6B85] mb-1">
            Taxa de Quadros (FPS)
          </label>
          <select
            id="stream-fps"
            value={status?.fps ?? 12}
            onChange={(e) => void updateStreamConfig({ fps: Number(e.target.value) })}
            className="w-full min-h-[42px] text-xs font-semibold text-[#0B1B33] bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl px-3 py-2 focus:outline-none focus:border-[#0A5CFF]"
          >
            {[5, 10, 12, 15, 24, 30].map((val) => (
              <option key={val} value={val}>
                {val} FPS
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="stream-scale" className="block text-xs font-medium text-[#5A6B85] mb-1">
            Resolução / Escala
          </label>
          <select
            id="stream-scale"
            value={status?.scale ?? 0.75}
            onChange={(e) => void updateStreamConfig({ scale: Number(e.target.value) })}
            className="w-full min-h-[42px] text-xs font-semibold text-[#0B1B33] bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl px-3 py-2 focus:outline-none focus:border-[#0A5CFF]"
          >
            <option value={0.5}>50% (Economia móvel)</option>
            <option value={0.75}>75% (Equilibrado)</option>
            <option value={1}>100% (Nativo)</option>
          </select>
        </div>

        <div className="flex items-center justify-between gap-3 px-3.5 py-2 min-h-[54px] rounded-xl border border-[#DCE8FF] bg-[#F8FAFF]">
          <div className="min-w-0">
            <div className="text-xs font-semibold text-[#0B1B33] flex items-center gap-1.5">
              {status?.remote_control_enabled ? (
                <Unlock className="w-3.5 h-3.5 text-[#D97706]" />
              ) : (
                <Lock className="w-3.5 h-3.5 text-[#5A6B85]" />
              )}
              Controle Remoto
            </div>
            <div className="text-[11px] text-[#5A6B85] truncate">
              {remoteBlocked
                ? 'Bloqueado (Restrito/Shield)'
                : status?.remote_control_enabled
                  ? 'Mouse e teclado ativos'
                  : 'Somente visualização'}
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={Boolean(status?.remote_control_enabled)}
            disabled={remoteBlocked}
            onClick={() =>
              void updateStreamConfig({
                remote_control_enabled: !status?.remote_control_enabled,
              })
            }
            className={`min-h-[38px] px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer disabled:opacity-40 ${
              status?.remote_control_enabled
                ? 'bg-[#D97706] text-white'
                : 'bg-white border border-[#DCE8FF] text-[#0B1B33] hover:bg-[#EEF4FF]'
            }`}
          >
            {status?.remote_control_enabled ? 'Ativo' : 'Ativar'}
          </button>
        </div>
      </div>

      {/* Barra interativa para controle remoto e toque móvel */}
      {status?.remote_control_enabled && !remoteBlocked && (
        <div className="bg-[#FFFBEB] border border-[#FDE68A] rounded-2xl p-3.5 space-y-3 text-xs text-[#92400E]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 text-[#D97706] shrink-0" />
              <span>
                <strong>Modo toque/mouse ativo:</strong> escolha o tipo de clique abaixo e toque na tela.
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  ['click', 'Clique'],
                  ['double_click', 'Duplo Clique'],
                  ['right_click', 'Botão Direito'],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setTouchMode(mode)}
                  className={`min-h-[36px] px-2.5 py-1 rounded-lg font-semibold border cursor-pointer ${
                    touchMode === mode
                      ? 'bg-[#D97706] border-[#D97706] text-white'
                      : 'bg-white border-[#FDE68A] text-[#78350F]'
                  }`}
                >
                  {label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => void dispatchInput({ action: 'scroll', nx: 0.5, ny: 0.5, delta_y: 260 })}
                className="min-h-[36px] px-2.5 py-1 rounded-lg bg-white border border-[#FDE68A] text-[#0B1B33] inline-flex items-center gap-1 cursor-pointer"
                title="Rolar para cima"
              >
                <ArrowUp className="w-3.5 h-3.5" />
                Rolar
              </button>
              <button
                type="button"
                onClick={() => void dispatchInput({ action: 'scroll', nx: 0.5, ny: 0.5, delta_y: -260 })}
                className="min-h-[36px] px-2.5 py-1 rounded-lg bg-white border border-[#FDE68A] text-[#0B1B33] inline-flex items-center gap-1 cursor-pointer"
                title="Rolar para baixo"
              >
                <ArrowDown className="w-3.5 h-3.5" />
                Rolar
              </button>
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault()
              const txt = remoteText.trim()
              if (!txt) return
              setRemoteText('')
              void dispatchInput({ action: 'type', text: txt })
            }}
            className="flex flex-wrap items-center gap-2"
          >
            <Keyboard className="w-4 h-4 text-[#D97706] shrink-0" />
            <input
              type="text"
              value={remoteText}
              onChange={(e) => setRemoteText(e.target.value)}
              placeholder="Digitar texto no PC remoto..."
              className="flex-1 min-w-[180px] min-h-[40px] px-3 py-1.5 rounded-lg bg-white border border-[#FDE68A] text-[#0B1B33] text-xs focus:outline-none focus:border-[#0A5CFF]"
            />
            <button
              type="submit"
              className="min-h-[40px] px-3.5 py-1.5 rounded-lg bg-[#0A5CFF] text-white font-semibold cursor-pointer"
            >
              Enviar texto
            </button>
            <button
              type="button"
              onClick={() => void dispatchInput({ action: 'key', key: 'enter' })}
              className="min-h-[40px] px-3 py-1.5 rounded-lg bg-white border border-[#FDE68A] text-[#0B1B33] font-mono cursor-pointer"
            >
              Enter
            </button>
            <button
              type="button"
              onClick={() => void dispatchInput({ action: 'key', key: 'escape' })}
              className="min-h-[40px] px-3 py-1.5 rounded-lg bg-white border border-[#FDE68A] text-[#0B1B33] font-mono cursor-pointer"
            >
              Esc
            </button>
          </form>
        </div>
      )}

      {notice && (
        <div className="bg-[#ECFDF5] border border-[#A7F3D0] rounded-xl px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs text-[#065F46]">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-[#16A34A]" />
            <span>{notice}</span>
          </div>
          {lastSavedMedia && (
            <button
              type="button"
              onClick={() => onOpenMedia(lastSavedMedia)}
              className="min-h-[36px] px-3 py-1 rounded-lg bg-white border border-[#A7F3D0] font-semibold text-[#065F46] hover:bg-[#D1FAE5] cursor-pointer"
            >
              Abrir na Galeria
            </button>
          )}
        </div>
      )}

      {errorMsg && (
        <div className="bg-[#FEF2F2] border border-[#FECACA] rounded-xl px-4 py-2.5 text-xs text-[#991B1B]">
          {errorMsg}
        </div>
      )}

      {/* Palco do Stream ao Vivo */}
      <div className="bg-white border border-[#E4EAF3] rounded-2xl p-2.5 sm:p-4">
        <div className="relative w-full min-h-[260px] sm:min-h-[420px] rounded-xl bg-[#0B1B33] overflow-hidden flex items-center justify-center border border-[#DCE8FF]">
          {frameUrl ? (
            <div className="relative inline-block max-w-full max-h-[72vh]">
              <img
                ref={imgRef}
                src={frameUrl}
                alt="Transmissão da tela do PC"
                draggable={false}
                onClick={handleStageClick}
                onDoubleClick={handleStageDoubleClick}
                onContextMenu={handleStageContextMenu}
                onMouseMove={handleStageMove}
                onWheel={handleStageWheel}
                className={`block max-w-full max-h-[72vh] select-none ${
                  status?.remote_control_enabled ? 'cursor-crosshair' : 'cursor-default'
                }`}
              />

              {activeMonitor &&
                (telemetry?.som_boxes || []).map((box, idx) => {
                  const leftPct = ((box.x - activeMonitor.left) / Math.max(1, activeMonitor.width)) * 100
                  const topPct = ((box.y - activeMonitor.top) / Math.max(1, activeMonitor.height)) * 100
                  const widthPct = (box.width / Math.max(1, activeMonitor.width)) * 100
                  const heightPct = (box.height / Math.max(1, activeMonitor.height)) * 100
                  if (leftPct < 0 || topPct < 0 || leftPct > 100 || topPct > 100) return null
                  return (
                    <div
                      key={`${box.id ?? idx}`}
                      style={{
                        left: `${leftPct}%`,
                        top: `${topPct}%`,
                        width: `${widthPct}%`,
                        height: `${heightPct}%`,
                      }}
                      className="pointer-events-none absolute border-2 border-[#2F7DFF] bg-[#0A5CFF]/10 rounded"
                    >
                      {box.id !== undefined && (
                        <span className="absolute -top-4 left-0 px-1 bg-[#0A5CFF] text-white text-[10px] font-mono rounded">
                          #{box.id}
                        </span>
                      )}
                    </div>
                  )
                })}

              {cursorOverlayPos && (
                <div
                  style={{
                    left: `${cursorOverlayPos.leftPct}%`,
                    top: `${cursorOverlayPos.topPct}%`,
                  }}
                  className="pointer-events-none absolute -translate-x-1 -translate-y-1 flex items-center gap-1"
                >
                  <MousePointer2 className="w-4 h-4 text-[#0A5CFF] drop-shadow" />
                  <span className="px-1.5 py-0.5 rounded bg-[#0A5CFF] text-white text-[10px] font-semibold shadow">
                    Climo
                  </span>
                </div>
              )}
            </div>
          ) : (
            <div className="text-center p-6 sm:p-8 text-white/80 max-w-md">
              <Monitor className="w-10 h-10 mx-auto mb-3 text-[#2F7DFF]" />
              <div className="text-sm font-semibold">
                {paused ? 'Transmissão pausada pelo usuário' : 'Aguardando primeiro quadro da tela...'}
              </div>
              <p className="text-xs text-white/60 mt-1">
                Quadros idênticos são pulados automaticamente para economizar banda.
              </p>
            </div>
          )}

          {telemetry?.active_task_id && (telemetry.active_step || telemetry.active_action) && (
            <div className="pointer-events-none absolute top-3 left-3 max-w-md bg-white/95 backdrop-blur border border-[#DCE8FF] rounded-xl px-3 py-1.5 shadow-sm text-xs text-[#0B1B33]">
              <span className="font-mono font-semibold text-[#0A5CFF] mr-1.5">
                {telemetry.active_task_id}
              </span>
              <span className="font-medium">{telemetry.active_step || telemetry.active_action}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
