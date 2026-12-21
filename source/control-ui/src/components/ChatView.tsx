import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  AlertTriangle,
  ArrowUp,
  Camera,
  Check,
  CheckCircle2,
  Clapperboard,
  Cpu,
  Download,
  Eraser,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Maximize2,
  Mic,
  MicOff,
  Monitor,
  Pencil,
  Plus,
  Search,
  Square,
  Terminal,
  Trash2,
  Volume2,
  VolumeX,
  X,
  XCircle,
} from 'lucide-react'
import { controlApi, getWsUrl, mediaUrlWithToken } from '../api'
import { useMotion } from '../context/MotionContext'
import { useAudioLevelMeter, useTypingGaze } from '../hooks/useTypingGaze'
import type { ChatMessage, ClimoTask, ConversationTab, MediaArtifact, VoiceSafety } from '../types'
import { ClimoMascot, type ClimoMascotMood } from './ClimoMascot'
import { SmartFilterBar } from './SmartFilterBar'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  isFinal: boolean
  0: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionEventLike {
  resultIndex: number
  results: ArrayLike<SpeechRecognitionResultLike>
}

interface SpeechRecognitionInstance {
  lang: string
  continuous: boolean
  interimResults: boolean
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null
  onerror: ((ev: { error?: string }) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}

interface ChatViewProps {
  token: string
  conversations: ConversationTab[]
  activeConversationId: string
  messages: ChatMessage[]
  tasksMap: Record<string, ClimoTask>
  media: MediaArtifact[]
  selectedModel: string
  availableModels: string[]
  sending: boolean
  onSelectConversation: (conversationId: string) => Promise<void>
  onCreateConversation: () => Promise<void>
  onRenameConversation: (conversationId: string, title: string) => Promise<void>
  onClearConversation: (conversationId: string) => Promise<void>
  onDeleteConversation: (conversationId: string) => Promise<void>
  onDeleteAllConversations: () => Promise<void>
  onSelectModel: (model: string) => void
  onSendMessage: (text: string) => Promise<void>
  onConfirmOrder: (order: Record<string, unknown>) => Promise<void>
  onCancelTask: (taskId: string) => Promise<void>
  onMediaCreated: (item: MediaArtifact) => void
  onOpenMedia: (item: MediaArtifact) => void
  onOpenLive: () => void
  onRefreshChat?: () => Promise<void>
  demoMode?: boolean
}

const SUGGESTIONS = [
  'Mostre quanto tem de espaço em disco, RAM, CPU e bateria do PC',
  'Organize a pasta Downloads por categorias (simulação)',
  'Tire um print da tela atual e me mostre aqui',
  'Me lembre daqui a 15 minutos de revisar os e-mails',
  'Abra o Paint e desenhe um cachorrinho simples',
]

function routeBadgeLabel(modelo: string | undefined): string {
  if (!modelo) return 'Auto'
  if (modelo.includes('local')) return `Local · ${modelo}`
  if (modelo.includes('flash') || modelo.includes('deepseek-api')) return `Econômico · ${modelo}`
  return `Nuvem · ${modelo}`
}

export function ChatView({
  token,
  conversations,
  activeConversationId,
  messages,
  tasksMap,
  media,
  selectedModel,
  availableModels,
  sending,
  onSelectConversation,
  onCreateConversation,
  onRenameConversation,
  onClearConversation,
  onDeleteConversation,
  onDeleteAllConversations,
  onSelectModel,
  onSendMessage,
  onConfirmOrder,
  onCancelTask,
  onMediaCreated,
  onOpenMedia,
  onOpenLive,
  onRefreshChat,
  demoMode = false,
}: ChatViewProps) {
  const [input, setInput] = useState('')
  const [dismissedConfirms, setDismissedConfirms] = useState<Record<string, boolean>>({})
  const [editingTabId, setEditingTabId] = useState('')
  const [editingTitle, setEditingTitle] = useState('')
  const [confirmAction, setConfirmAction] = useState<
    null | { kind: 'clear' | 'delete_tab' | 'delete_all'; id?: string; title?: string }
  >(null)
  const [busyTabAction, setBusyTabAction] = useState(false)
  const [listening, setListening] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [handsFree, setHandsFree] = useState(false)
  const [ttsEnabled, setTtsEnabled] = useState(false)
  const [voiceError, setVoiceError] = useState('')
  const [pendingVoiceConfirm, setPendingVoiceConfirm] = useState<{
    text: string
    safety: VoiceSafety
  } | null>(null)

  // Recursos estilo Gemini / AI Studio: Espiar Tela ao Vivo + Gaveta de Mídias + Lightbox
  const [showLivePeek, setShowLivePeek] = useState(false)
  const [livePeekUrl, setLivePeekUrl] = useState('')
  const [livePeekConnected, setLivePeekConnected] = useState(false)
  const [showMediaDrawer, setShowMediaDrawer] = useState(false)
  const [drawerTab, setDrawerTab] = useState<'all' | 'image' | 'video' | 'report'>('all')
  const [lightboxMedia, setLightboxMedia] = useState<{ url: string; name: string; kind: 'image' | 'video' } | null>(null)
  const [capturingPrint, setCapturingPrint] = useState(false)
  const [recordingClip, setRecordingClip] = useState(false)
  const [quickCaptureNotice, setQuickCaptureNotice] = useState('')
  const [showChatFilter, setShowChatFilter] = useState(false)
  const [chatQuery, setChatQuery] = useState('')
  const [chatChip, setChatChip] = useState<'all' | 'media' | 'opinion' | 'actions' | 'errors'>('all')

  const { animationsEnabled } = useMotion()
  const { gaze, isTyping, updateFromTextarea, handleTypingBlur } = useTypingGaze(animationsEnabled)
  const audioLevel = useAudioLevelMeter(listening, animationsEnabled)

  const endRef = useRef<HTMLDivElement>(null)
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const lastSpokenMsgIdRef = useRef<string>('')
  const livePeekPrevUrlRef = useRef<string>('')

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, activeConversationId])

  // Mini stream WebSocket quando "Espiar Tela" estiver aberto no chat
  useEffect(() => {
    if (!showLivePeek || !token || demoMode) {
      setLivePeekConnected(false)
      return
    }
    let active = true
    let fmtHint = 'image/jpeg'
    const ws = new WebSocket(getWsUrl('/ws/stream', token))
    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      if (active) setLivePeekConnected(true)
    }
    ws.onmessage = (evt) => {
      if (!active) return
      if (typeof evt.data === 'string') {
        try {
          const parsed = JSON.parse(evt.data) as { format?: string }
          if (parsed.format === 'webp') fmtHint = 'image/webp'
          else if (parsed.format === 'jpeg') fmtHint = 'image/jpeg'
        } catch {
          // ignore
        }
        return
      }
      if (evt.data instanceof ArrayBuffer) {
        const blob = new Blob([evt.data], { type: fmtHint })
        const nextUrl = URL.createObjectURL(blob)
        if (livePeekPrevUrlRef.current) URL.revokeObjectURL(livePeekPrevUrlRef.current)
        livePeekPrevUrlRef.current = nextUrl
        setLivePeekUrl(nextUrl)
      }
    }
    ws.onclose = () => {
      if (active) setLivePeekConnected(false)
    }
    return () => {
      active = false
      ws.close()
    }
  }, [showLivePeek, token])

  useEffect(() => {
    return () => {
      if (livePeekPrevUrlRef.current) URL.revokeObjectURL(livePeekPrevUrlRef.current)
    }
  }, [])

  const hasRunningTask = useMemo(
    () => Object.values(tasksMap).some((t) => t.state === 'running' || t.state === 'queued'),
    [tasksMap],
  )

  const headerMood: ClimoMascotMood = useMemo(() => {
    if (listening) return 'listening'
    if (sending || transcribing || hasRunningTask) return 'thinking'
    const last = messages[messages.length - 1]
    if (last?.role === 'assistant') {
      const st = (last.task_id ? tasksMap[last.task_id]?.status : last.status) || ''
      if (st === 'SUCESSO') return 'happy'
      if (st === 'ERRO' || st === 'TIMEOUT') return 'alert'
    }
    return 'idle'
  }, [listening, sending, transcribing, hasRunningTask, messages, tasksMap])

  const statusLine = listening
    ? 'Ouvindo seu pedido em português...'
    : transcribing
      ? 'Transcrevendo áudio...'
      : sending || hasRunningTask
        ? 'Executando no seu Windows agora...'
        : isTyping
          ? 'Acompanhando o que você digita...'
          : 'Online — envie texto, voz ou abra a tela ao vivo'

  const filteredDrawerMedia = useMemo(() => {
    if (drawerTab === 'all') return media
    return media.filter((m) => m.kind === drawerTab)
  }, [media, drawerTab])

  const chatCounts = useMemo(() => {
    let mediaCount = 0
    let opinionCount = 0
    let actionsCount = 0
    let errorsCount = 0
    for (const m of messages) {
      const linked = m.task_id ? tasksMap[m.task_id] : undefined
      const st = linked?.status || m.status || ''
      const hasMedia =
        (linked?.media && linked.media.some((item) => item.url)) ||
        (linked?.steps && linked.steps.some((step) => Boolean(step.thumbnail)))
      if (hasMedia) mediaCount += 1
      if (m.intent_mode === 'chat_opinion' || m.intent_mode === 'conversation') opinionCount += 1
      if (m.task_id || m.order) actionsCount += 1
      if (m.error || st === 'ERRO' || st === 'TIMEOUT') errorsCount += 1
    }
    return {
      all: messages.length,
      media: mediaCount,
      opinion: opinionCount,
      actions: actionsCount,
      errors: errorsCount,
    }
  }, [messages, tasksMap])

  const filteredMessages = useMemo(() => {
    const q = chatQuery.trim().toLowerCase()
    if (!q && chatChip === 'all') return messages
    return messages.filter((m) => {
      const linked = m.task_id ? tasksMap[m.task_id] : undefined
      const st = linked?.status || m.status || ''
      const hasMedia =
        (linked?.media && linked.media.some((item) => item.url)) ||
        (linked?.steps && linked.steps.some((step) => Boolean(step.thumbnail)))
      if (chatChip === 'media' && !hasMedia) return false
      if (chatChip === 'opinion' && m.intent_mode !== 'chat_opinion' && m.intent_mode !== 'conversation') {
        return false
      }
      if (chatChip === 'actions' && !m.task_id && !m.order) return false
      if (chatChip === 'errors' && !m.error && st !== 'ERRO' && st !== 'TIMEOUT') return false
      if (!q) return true
      return (
        (m.text || '').toLowerCase().includes(q) ||
        (m.engine || '').toLowerCase().includes(q) ||
        (m.modelo || '').toLowerCase().includes(q) ||
        (linked?.sumario || '').toLowerCase().includes(q) ||
        (linked?.id || '').toLowerCase().includes(q)
      )
    })
  }, [messages, tasksMap, chatQuery, chatChip])

  const speakShortText = async (textToSpeak: string) => {
    const clean = textToSpeak.trim()
    if (!clean) return
    try {
      const res = await controlApi.voiceTts(token, { text: clean })
      if (!res.fallback_browser_tts && res.audio_base64) {
        const audio = new Audio(`data:${res.mime_type || 'audio/mpeg'};base64,${res.audio_base64}`)
        await audio.play().catch(() => {})
        return
      }
    } catch {
      // fallback Web Speech Synthesis
    }
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel()
      const utt = new SpeechSynthesisUtterance(clean.slice(0, 320))
      utt.lang = 'pt-BR'
      window.speechSynthesis.speak(utt)
    }
  }

  useEffect(() => {
    if (!ttsEnabled || messages.length === 0) return
    const last = messages[messages.length - 1]
    if (last.role !== 'assistant' || last.id === lastSpokenMsgIdRef.current) return
    lastSpokenMsgIdRef.current = last.id
    void speakShortText(last.text)
  }, [messages, ttsEnabled]) // eslint-disable-line react-hooks/exhaustive-deps

  const handleQuickSnapshot = async () => {
    if (capturingPrint) return
    if (demoMode) {
      setQuickCaptureNotice('No seu Windows em casa, este botão tira um print instantâneo e salva na galeria.')
      return
    }
    setCapturingPrint(true)
    setQuickCaptureNotice('')
    try {
      const res = await controlApi.streamSnapshot(token)
      if (res.media) {
        onMediaCreated(res.media)
        setQuickCaptureNotice(`Print salvo: ${res.media.name}`)
        setLightboxMedia({
          url: mediaUrlWithToken(res.media.url, token),
          name: res.media.name,
          kind: 'image',
        })
      }
    } catch (err) {
      setVoiceError(err instanceof Error ? err.message : 'Falha ao capturar print da tela.')
    } finally {
      setCapturingPrint(false)
    }
  }

  const handleQuickClip = async () => {
    if (recordingClip) return
    if (demoMode) {
      setQuickCaptureNotice('No seu Windows em casa, este botão grava um clipe MP4 de 5s da tela atual.')
      return
    }
    setRecordingClip(true)
    setQuickCaptureNotice('')
    try {
      const res = await controlApi.streamClip(token, { duration_s: 5 })
      if (res.media) {
        onMediaCreated(res.media)
        setQuickCaptureNotice(`Vídeo 5s salvo: ${res.media.name}`)
        setLightboxMedia({
          url: mediaUrlWithToken(res.media.url, token),
          name: res.media.name,
          kind: 'video',
        })
      }
    } catch (err) {
      setVoiceError(err instanceof Error ? err.message : 'Falha ao gravar clipe da tela.')
    } finally {
      setRecordingClip(false)
    }
  }

  const handleFinalTranscript = async (transcript: string, confirmed = false) => {
    const clean = transcript.trim()
    if (!clean) return
    setVoiceError('')

    if (!handsFree && !confirmed) {
      setInput((prev) => (prev ? `${prev.trim()} ${clean}` : clean))
      return
    }

    try {
      const res = await controlApi.voiceCommand(token, {
        text: clean,
        confirmar: confirmed,
        auto_execute: true,
        modelo: selectedModel,
      })
      if (res.requires_confirmation && !confirmed) {
        setPendingVoiceConfirm({
          text: res.text || clean,
          safety: res.safety,
        })
        if (ttsEnabled) {
          void speakShortText(
            `Preciso de confirmação antes de executar: ${res.confirmation_reason || res.safety.confirmation_reason}`,
          )
        }
        return
      }
      setPendingVoiceConfirm(null)
      setInput('')
      if (onRefreshChat) {
        await onRefreshChat()
      }
    } catch (err) {
      setVoiceError(err instanceof Error ? err.message : 'Erro ao processar comando de voz.')
    }
  }

  const stopVoiceCapture = () => {
    if (recognitionRef.current) {
      try {
        recognitionRef.current.stop()
      } catch {
        // ignore
      }
      recognitionRef.current = null
    }
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
      mediaRecorderRef.current.stop()
    }
    setListening(false)
  }

  const startFallbackRecorder = async () => {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setVoiceError('Navegador sem suporte a gravação de microfone ou Web Speech API.')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const recorder = new MediaRecorder(stream)
      audioChunksRef.current = []
      mediaRecorderRef.current = recorder

      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) audioChunksRef.current.push(ev.data)
      }

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop())
        const blob = new Blob(audioChunksRef.current, { type: recorder.mimeType || 'audio/webm' })
        if (blob.size === 0) return
        setTranscribing(true)
        try {
          const base64 = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader()
            reader.onloadend = () => resolve(String(reader.result || ''))
            reader.onerror = () => reject(new Error('Falha ao ler áudio gravado.'))
            reader.readAsDataURL(blob)
          })
          const res = await controlApi.voiceTranscribe(token, {
            audio_base64: base64,
            mime_type: blob.type || 'audio/webm',
            auto_execute: false,
            modelo: selectedModel,
          })
          if (res.text) {
            await handleFinalTranscript(res.text)
          }
        } catch (err) {
          setVoiceError(err instanceof Error ? err.message : 'Falha ao transcrever áudio no backend.')
        } finally {
          setTranscribing(false)
        }
      }

      recorder.start()
      setListening(true)
      setVoiceError('')
    } catch (err) {
      setVoiceError(err instanceof Error ? err.message : 'Permissão de microfone negada.')
    }
  }

  const toggleVoiceCapture = () => {
    if (listening) {
      stopVoiceCapture()
      return
    }
    setVoiceError('')
    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionInstance
      webkitSpeechRecognition?: new () => SpeechRecognitionInstance
    }
    const SpeechRec = win.SpeechRecognition || win.webkitSpeechRecognition
    if (SpeechRec) {
      const rec = new SpeechRec()
      rec.lang = 'pt-BR'
      rec.continuous = false
      rec.interimResults = true
      let finalText = ''

      rec.onresult = (ev) => {
        let interim = ''
        for (let i = ev.resultIndex; i < ev.results.length; i += 1) {
          const item = ev.results[i]
          const chunk = item[0]?.transcript || ''
          if (item.isFinal) {
            finalText += `${chunk} `
          } else {
            interim += chunk
          }
        }
        const combined = `${finalText}${interim}`.trim()
        if (combined) setInput(combined)
      }

      rec.onerror = (ev) => {
        setListening(false)
        if (ev.error === 'not-allowed') {
          setVoiceError('Permissão de microfone negada pelo navegador.')
        } else if (ev.error && ev.error !== 'no-speech' && ev.error !== 'aborted') {
          void startFallbackRecorder()
        }
      }

      rec.onend = () => {
        setListening(false)
        recognitionRef.current = null
        if (finalText.trim()) {
          void handleFinalTranscript(finalText.trim())
        }
      }

      recognitionRef.current = rec
      rec.start()
      setListening(true)
      return
    }

    void startFallbackRecorder()
  }

  const submitText = async (e: FormEvent) => {
    e.preventDefault()
    const clean = input.trim()
    if (!clean || sending) return
    setInput('')
    await onSendMessage(clean)
  }

  const startRenameTab = (tab: ConversationTab) => {
    setEditingTabId(tab.id)
    setEditingTitle(tab.title)
  }

  const commitRenameTab = async () => {
    const clean = editingTitle.trim()
    const target = editingTabId
    setEditingTabId('')
    if (!target || !clean) return
    setBusyTabAction(true)
    try {
      await onRenameConversation(target, clean)
    } finally {
      setBusyTabAction(false)
    }
  }

  const executeConfirmTabAction = async () => {
    if (!confirmAction) return
    setBusyTabAction(true)
    try {
      if (confirmAction.kind === 'clear' && confirmAction.id) {
        await onClearConversation(confirmAction.id)
      } else if (confirmAction.kind === 'delete_tab' && confirmAction.id) {
        await onDeleteConversation(confirmAction.id)
      } else if (confirmAction.kind === 'delete_all') {
        await onDeleteAllConversations()
      }
      setConfirmAction(null)
    } finally {
      setBusyTabAction(false)
    }
  }

  const tabsToRender: ConversationTab[] =
    conversations.length > 0
      ? conversations
      : [
          {
            id: activeConversationId || 'default',
            title: 'Conversa principal',
            created_at: '',
            updated_at: '',
            message_count: messages.length,
          },
        ]

  const hasAnyHistory = conversations.some((c) => c.message_count > 0) || messages.length > 0

  return (
    <div className="flex flex-col h-full bg-white border border-[#E4EAF3] rounded-2xl overflow-hidden">
      {/* Cabeçalho vivo estilo Gemini / AI Studio */}
      <div className="px-3.5 sm:px-5 py-2.5 border-b border-[#E4EAF3] bg-[#F8FAFF] flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex items-center gap-3 min-w-0">
          <ClimoMascot
            mood={headerMood}
            size="sm"
            gaze={gaze}
            audioLevel={audioLevel}
            label="Rosto animado do Climo"
          />
          <div className="min-w-0">
            <h2 className="text-sm sm:text-base font-bold text-[#0B1B33] leading-tight">
              Climo
            </h2>
            <p className="text-[11px] sm:text-xs text-[#5A6B85] truncate flex items-center gap-1.5">
              <span className="truncate">{statusLine}</span>
              {(sending || isTyping) && !listening && !transcribing && (
                <span className="inline-flex items-center gap-0.5 shrink-0" aria-hidden="true">
                  <span className="w-1 h-1 rounded-full bg-[#0A5CFF] climo-typing-dot" />
                  <span className="w-1 h-1 rounded-full bg-[#0A5CFF] climo-typing-dot climo-typing-dot-2" />
                  <span className="w-1 h-1 rounded-full bg-[#0A5CFF] climo-typing-dot climo-typing-dot-3" />
                </span>
              )}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
          <button
            type="button"
            onClick={() => setShowChatFilter((v) => !v)}
            aria-expanded={showChatFilter}
            aria-label="Buscar e filtrar mensagens"
            className={`min-h-[40px] px-2.5 py-1.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 transition-colors cursor-pointer whitespace-nowrap ${
              showChatFilter || chatQuery.trim() || chatChip !== 'all'
                ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                : 'bg-white border-[#DCE8FF] text-[#0B1B33] hover:bg-[#EEF4FF]'
            }`}
          >
            <Search className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Buscar</span>
          </button>

          <button
            type="button"
            onClick={() => setShowLivePeek((v) => !v)}
            className={`min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 transition-colors cursor-pointer whitespace-nowrap ${
              showLivePeek
                ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                : 'bg-white border-[#DCE8FF] text-[#0B1B33] hover:bg-[#EEF4FF]'
            }`}
          >
            <Monitor className="w-3.5 h-3.5" />
            <span>Ao Vivo</span>
          </button>

          <button
            type="button"
            onClick={() => setShowMediaDrawer((v) => !v)}
            className={`min-h-[40px] px-3 py-1.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 transition-colors cursor-pointer whitespace-nowrap ${
              showMediaDrawer
                ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                : 'bg-white border-[#DCE8FF] text-[#0B1B33] hover:bg-[#EEF4FF]'
            }`}
          >
            <ImageIcon className="w-3.5 h-3.5" />
            <span className="tabular-nums">Mídias ({media.length})</span>
          </button>

          <button
            type="button"
            onClick={() => setHandsFree((h) => !h)}
            className={`min-h-[40px] px-2.5 py-1.5 rounded-xl text-xs font-semibold border transition-colors cursor-pointer whitespace-nowrap ${
              handsFree
                ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                : 'bg-white border-[#DCE8FF] text-[#5A6B85] hover:text-[#0B1B33]'
            }`}
          >
            Voz Auto {handsFree ? 'ON' : 'OFF'}
          </button>

          <button
            type="button"
            onClick={() => setTtsEnabled((t) => !t)}
            aria-label={ttsEnabled ? 'Desativar resposta falada' : 'Ativar resposta falada'}
            className={`min-h-[40px] px-2.5 py-1.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1 transition-colors cursor-pointer whitespace-nowrap ${
              ttsEnabled
                ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                : 'bg-white border-[#DCE8FF] text-[#5A6B85] hover:text-[#0B1B33]'
            }`}
          >
            {ttsEnabled ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
            <span className="hidden sm:inline">Fala</span>
          </button>

          <select
            id="chat-model-select"
            aria-label="Selecionar modelo de IA"
            value={selectedModel}
            onChange={(e) => onSelectModel(e.target.value)}
            className="min-h-[40px] text-xs font-semibold text-[#0B1B33] bg-white border border-[#DCE8FF] rounded-xl px-2.5 py-1.5 focus:outline-none focus:border-[#0A5CFF]"
          >
            {(availableModels.length > 0
              ? availableModels
              : ['auto', 'gemini-flash', 'deepseek-api', 'gemma4-local']
            ).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Barra de abas e gerenciamento de histórico */}
      <div className="px-3 sm:px-4 py-2 border-b border-[#E4EAF3] bg-white flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 overflow-x-auto max-w-full pb-0.5 flex-1 min-w-0">
          {tabsToRender.map((tab) => {
            const active = tab.id === activeConversationId
            const isEditing = editingTabId === tab.id
            const canDeleteTab = conversations.some((c) => c.id === tab.id)
            return (
              <div
                key={tab.id}
                className={`group shrink-0 flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors ${
                  active
                    ? 'bg-[#EEF4FF] border-[#BFD4FF] text-[#0047E0] font-semibold'
                    : 'bg-[#F8FAFF] border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33] hover:border-[#DCE8FF]'
                }`}
              >
                {isEditing ? (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault()
                      void commitRenameTab()
                    }}
                    className="flex items-center gap-1"
                  >
                    <input
                      type="text"
                      value={editingTitle}
                      onChange={(e) => setEditingTitle(e.target.value)}
                      autoFocus
                      maxLength={60}
                      onBlur={() => void commitRenameTab()}
                      className="w-32 px-1.5 py-0.5 rounded border border-[#0A5CFF] bg-white text-[#0B1B33] text-xs font-normal focus:outline-none"
                    />
                    <button
                      type="submit"
                      aria-label="Salvar nome da conversa"
                      className="p-0.5 text-[#0A5CFF] hover:text-[#0047E0] cursor-pointer"
                    >
                      <Check className="w-3.5 h-3.5" />
                    </button>
                  </form>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => void onSelectConversation(tab.id)}
                      onDoubleClick={() => {
                        if (canDeleteTab) startRenameTab(tab)
                      }}
                      title={tab.preview || tab.title}
                      className="max-w-[160px] truncate text-left cursor-pointer"
                    >
                      {tab.title}
                    </button>
                    {tab.message_count > 0 && (
                      <span
                        className={`text-[10px] font-mono tabular-nums px-1 rounded ${
                          active ? 'bg-white/80 text-[#0A5CFF]' : 'bg-[#EEF4FF] text-[#5A6B85]'
                        }`}
                      >
                        {tab.message_count}
                      </span>
                    )}
                    {active && canDeleteTab && (
                      <button
                        type="button"
                        onClick={() => startRenameTab(tab)}
                        title="Renomear conversa"
                        className="p-0.5 text-[#5A6B85] hover:text-[#0A5CFF] cursor-pointer"
                      >
                        <Pencil className="w-3 h-3" />
                      </button>
                    )}
                    {canDeleteTab && (
                      <button
                        type="button"
                        onClick={() =>
                          setConfirmAction({
                            kind: 'delete_tab',
                            id: tab.id,
                            title: tab.title,
                          })
                        }
                        title="Excluir esta aba"
                        className="p-0.5 text-[#5A6B85] hover:text-[#DC2626] cursor-pointer"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    )}
                  </>
                )}
              </div>
            )
          })}

          <button
            type="button"
            disabled={busyTabAction}
            onClick={async () => {
              setBusyTabAction(true)
              try {
                await onCreateConversation()
              } finally {
                setBusyTabAction(false)
              }
            }}
            className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-dashed border-[#BFD4FF] bg-white hover:bg-[#EEF4FF] text-xs font-semibold text-[#0A5CFF] transition-colors cursor-pointer"
            title="Criar nova aba de conversa"
            aria-label="Criar nova aba de conversa"
          >
            <Plus className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Nova aba</span>
          </button>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            disabled={busyTabAction || messages.length === 0}
            onClick={() =>
              setConfirmAction({
                kind: 'clear',
                id: activeConversationId,
                title:
                  tabsToRender.find((t) => t.id === activeConversationId)?.title ||
                  'conversa atual',
              })
            }
            className="min-h-[34px] inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#E4EAF3] bg-[#F8FAFF] hover:bg-[#EEF4FF] disabled:opacity-45 text-xs font-medium text-[#5A6B85] hover:text-[#0B1B33] cursor-pointer"
            title="Limpar mensagens desta conversa"
          >
            <Eraser className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Limpar</span>
          </button>
          <button
            type="button"
            disabled={busyTabAction || (!hasAnyHistory && conversations.length === 0)}
            onClick={() => setConfirmAction({ kind: 'delete_all' })}
            className="min-h-[34px] inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#FECACA] bg-[#FEF2F2] hover:bg-[#FEE2E2] disabled:opacity-45 text-xs font-medium text-[#DC2626] cursor-pointer"
            title="Excluir todo o histórico e abas"
          >
            <Trash2 className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Excluir histórico</span>
          </button>
        </div>
      </div>

      {/* Busca e filtragem inteligente do chat */}
      {showChatFilter && (
        <div className="px-3 sm:px-4 py-2.5 border-b border-[#E4EAF3] bg-[#F8FAFF]">
          <SmartFilterBar
            compact
            query={chatQuery}
            onQueryChange={setChatQuery}
            placeholder="Buscar mensagem, motor, modelo ou ID..."
            activeChip={chatChip}
            onChipChange={(v) => setChatChip(v as typeof chatChip)}
            chips={[
              { value: 'all', label: 'Todas', count: chatCounts.all },
              { value: 'media', label: 'Com mídia', count: chatCounts.media },
              { value: 'opinion', label: 'Opinião', count: chatCounts.opinion },
              { value: 'actions', label: 'Ações', count: chatCounts.actions },
              { value: 'errors', label: 'Erros', count: chatCounts.errors },
            ]}
            resultCount={filteredMessages.length}
            totalCount={messages.length}
          />
        </div>
      )}

      {/* Confirmação inline segura (sem window.confirm) */}
      {confirmAction && (
        <div className="px-4 py-2.5 bg-[#FFFBEB] border-b border-[#FDE68A] flex flex-wrap items-center justify-between gap-2 text-xs text-[#92400E]">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-[#D97706] shrink-0" />
            <span>
              {confirmAction.kind === 'clear' && (
                <>
                  Limpar todas as mensagens de <strong>{confirmAction.title}</strong>? A aba continuará aberta.
                </>
              )}
              {confirmAction.kind === 'delete_tab' && (
                <>
                  Excluir a aba <strong>{confirmAction.title}</strong> e todo o seu histórico?
                </>
              )}
              {confirmAction.kind === 'delete_all' && (
                <>
                  Excluir <strong>todas as abas e mensagens</strong> do histórico? Essa ação não pode ser desfeita.
                </>
              )}
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={busyTabAction}
              onClick={() => void executeConfirmTabAction()}
              className="min-h-[32px] px-2.5 py-1 rounded-lg bg-[#DC2626] hover:bg-[#B91C1C] disabled:opacity-50 text-white font-semibold cursor-pointer"
            >
              {busyTabAction ? 'Removendo...' : 'Confirmar'}
            </button>
            <button
              type="button"
              disabled={busyTabAction}
              onClick={() => setConfirmAction(null)}
              className="min-h-[32px] px-2.5 py-1 rounded-lg bg-white border border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33] font-medium cursor-pointer"
            >
              Cancelar
            </button>
          </div>
        </div>
      )}

      {/* Painel acoplado: Espiar Tela ao Vivo sem sair do chat */}
      {showLivePeek && (
        <div className="border-b border-[#E4EAF3] bg-[#0B1B33] text-white p-3 sm:px-5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold flex items-center gap-2">
              <Monitor className="w-4 h-4 text-[#49D6FF]" />
              <span>
                Tela do Windows ao Vivo ·{' '}
                {livePeekConnected ? 'Transmitindo' : 'Conectando stream...'}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={capturingPrint}
                onClick={() => void handleQuickSnapshot()}
                className="min-h-[36px] px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-semibold inline-flex items-center gap-1 cursor-pointer"
              >
                <Camera className="w-3.5 h-3.5" />
                {capturingPrint ? 'Tirando...' : 'Print'}
              </button>
              <button
                type="button"
                disabled={recordingClip}
                onClick={() => void handleQuickClip()}
                className="min-h-[36px] px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-semibold inline-flex items-center gap-1 cursor-pointer"
              >
                <Clapperboard className="w-3.5 h-3.5" />
                {recordingClip ? 'Gravando...' : 'Vídeo 5s'}
              </button>
              <button
                type="button"
                onClick={onOpenLive}
                className="min-h-[36px] px-2.5 py-1 rounded-lg bg-[#0A5CFF] hover:bg-[#0047E0] text-xs font-semibold inline-flex items-center gap-1 cursor-pointer"
              >
                <Maximize2 className="w-3.5 h-3.5" />
                Controlar Tela
              </button>
              <button
                type="button"
                onClick={() => setShowLivePeek(false)}
                aria-label="Fechar prévia ao vivo"
                className="min-h-[36px] min-w-[36px] flex items-center justify-center rounded-lg hover:bg-white/15 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="rounded-xl overflow-hidden bg-black/40 border border-white/10 flex items-center justify-center max-h-56">
            {livePeekUrl ? (
              <img
                src={livePeekUrl}
                alt="Prévia ao vivo da tela do computador"
                className="max-h-56 w-auto object-contain"
              />
            ) : (
              <div className="py-8 text-xs text-white/70">
                Aguardando imagem da tela do computador...
              </div>
            )}
          </div>
        </div>
      )}

      {/* Gaveta rápida de Prints, Vídeos e Relatórios dentro do chat */}
      {showMediaDrawer && (
        <div className="border-b border-[#E4EAF3] bg-[#F8FAFF] p-3 sm:px-5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              {(
                [
                  ['all', 'Tudo'],
                  ['image', 'Prints'],
                  ['video', 'Vídeos'],
                  ['report', 'Relatórios'],
                ] as const
              ).map(([tabKey, tabLabel]) => (
                <button
                  key={tabKey}
                  type="button"
                  onClick={() => setDrawerTab(tabKey)}
                  className={`min-h-[34px] px-2.5 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                    drawerTab === tabKey
                      ? 'bg-[#0A5CFF] text-white'
                      : 'bg-white border border-[#DCE8FF] text-[#5A6B85] hover:text-[#0B1B33]'
                  }`}
                >
                  {tabLabel}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => setShowMediaDrawer(false)}
              className="text-xs font-semibold text-[#5A6B85] hover:text-[#0B1B33] cursor-pointer px-2 py-1"
            >
              Fechar
            </button>
          </div>

          {filteredDrawerMedia.length === 0 ? (
            <div className="text-xs text-[#5A6B85] py-3">
              Nenhum arquivo capturado nessa categoria ainda. Use os botões de Print ou Vídeo para capturar agora.
            </div>
          ) : (
            <div className="flex items-stretch gap-2.5 overflow-x-auto pb-1">
              {filteredDrawerMedia.slice(0, 12).map((item) => {
                const src = mediaUrlWithToken(item.url, token)
                return (
                  <button
                    key={item.name}
                    type="button"
                    onClick={() => {
                      if (item.kind === 'image' || item.kind === 'video') {
                        setLightboxMedia({ url: src, name: item.name, kind: item.kind })
                      } else {
                        onOpenMedia(item)
                      }
                    }}
                    className="w-36 shrink-0 rounded-xl border border-[#DCE8FF] bg-white hover:border-[#0A5CFF] overflow-hidden text-left cursor-pointer transition-colors"
                  >
                    {item.kind === 'image' ? (
                      <img src={src} alt={item.name} loading="lazy" decoding="async" className="w-full h-20 object-cover" />
                    ) : item.kind === 'video' ? (
                      <div className="w-full h-20 bg-[#0B1B33] text-white flex flex-col items-center justify-center gap-1">
                        <Film className="w-5 h-5 text-[#49D6FF]" />
                        <span className="text-[10px] font-semibold">Vídeo MP4</span>
                      </div>
                    ) : (
                      <div className="w-full h-20 bg-[#EEF4FF] text-[#0047E0] flex flex-col items-center justify-center gap-1">
                        <Terminal className="w-5 h-5" />
                        <span className="text-[10px] font-semibold">Relatório</span>
                      </div>
                    )}
                    <div className="px-2 py-1.5 text-[11px] font-mono text-[#0B1B33] truncate">
                      {item.name}
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}

      {quickCaptureNotice && (
        <div className="px-4 py-2 bg-[#ECFDF5] border-b border-[#A7F3D0] text-xs font-medium text-[#065F46] flex items-center justify-between gap-2">
          <span>{quickCaptureNotice}</span>
          <button
            type="button"
            onClick={() => setQuickCaptureNotice('')}
            className="text-[#065F46] hover:underline cursor-pointer"
          >
            Ok
          </button>
        </div>
      )}

      {/* Feed de Conversa estilo Gemini / AI Studio */}
      <div className="flex-1 overflow-y-auto p-3.5 sm:p-5 space-y-5">
        {messages.length === 0 ? (
          <div className="max-w-2xl mx-auto my-4 sm:my-8 text-center">
            <div className="flex justify-center mb-4">
              <ClimoMascot
                mood={headerMood}
                size="xl"
                gaze={gaze}
                audioLevel={audioLevel}
                label="Toque no Climo para interagir"
              />
            </div>
            <h3 className="text-lg sm:text-xl font-bold text-[#0B1B33] mb-1.5">
              Olá! Eu sou o Climo
            </h3>
            <p className="text-xs sm:text-sm text-[#5A6B85] mb-6 max-w-md mx-auto leading-relaxed">
              Peça qualquer tarefa no seu Windows por texto ou voz — acompanhe prints,
              vídeos e a tela ao vivo direto por aqui.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-left">
              {SUGGESTIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => setInput(item)}
                  className="min-h-[50px] p-3.5 rounded-2xl border border-[#DCE8FF] bg-[#F8FAFF] hover:bg-[#EEF4FF] text-xs font-medium text-[#0B1B33] transition-colors text-left cursor-pointer"
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        ) : filteredMessages.length === 0 ? (
          <div className="max-w-md mx-auto my-10 text-center space-y-2.5">
            <Search className="w-7 h-7 text-[#0A5CFF] opacity-70 mx-auto" />
            <div className="text-sm font-semibold text-[#0B1B33]">
              Nenhuma mensagem corresponde ao filtro
            </div>
            <p className="text-xs text-[#5A6B85]">
              Tente outro termo ou limpe a busca para ver toda a conversa.
            </p>
            <button
              type="button"
              onClick={() => {
                setChatQuery('')
                setChatChip('all')
              }}
              className="min-h-[38px] px-4 py-1.5 rounded-xl bg-[#EEF4FF] text-[#0A5CFF] text-xs font-semibold hover:bg-[#DCE8FF] cursor-pointer"
            >
              Limpar filtro
            </button>
          </div>
        ) : (
          filteredMessages.map((msg) => {
            const isUser = msg.role === 'user'
            const linkedTask = msg.task_id ? tasksMap[msg.task_id] : undefined
            const activeState = linkedTask?.state
            const isRunning = activeState === 'queued' || activeState === 'running'
            const statusText = linkedTask?.status || msg.status || ''
            const mediaList = (linkedTask?.media || []).filter((m) => m.url)
            const steps = linkedTask?.steps || []
            const confirmDismissed = dismissedConfirms[msg.id]

            const msgMood: ClimoMascotMood = isRunning
              ? 'thinking'
              : statusText === 'SUCESSO'
                ? 'happy'
                : statusText === 'ERRO' || statusText === 'TIMEOUT'
                  ? 'alert'
                  : 'idle'

            return (
              <div
                key={msg.id}
                className={`flex items-start gap-2.5 sm:gap-3 climo-msg-in cv-auto ${isUser ? 'justify-end' : 'justify-start'}`}
              >
                {!isUser && (
                  <div className="pt-0.5 shrink-0">
                    <ClimoMascot mood={msgMood} size="xs" interactive={false} label="Climo" />
                  </div>
                )}

                <div
                  className={`max-w-3xl w-full sm:w-auto rounded-2xl px-4 py-3.5 border ${
                    isUser
                      ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white sm:min-w-[240px]'
                      : 'bg-[#F8FAFF] border-[#E4EAF3] text-[#0B1B33] sm:min-w-[360px] flex-1'
                  }`}
                >
                  <div className="flex items-center justify-between gap-4 mb-1.5">
                    <span
                      className={`text-xs font-semibold ${
                        isUser ? 'text-white/90' : 'text-[#0047E0]'
                      }`}
                    >
                      {isUser ? 'Você' : 'Climo'}
                    </span>
                    <span
                      className={`text-[11px] font-mono tabular-nums ${
                        isUser ? 'text-white/75' : 'text-[#5A6B85]'
                      }`}
                    >
                      {msg.timestamp ? msg.timestamp.slice(11, 19) : ''}
                    </span>
                  </div>

                  <p className="text-sm whitespace-pre-wrap leading-relaxed">{msg.text}</p>

                  {!isUser && (msg.engine || msg.modelo || statusText) && (
                    <div className="mt-3 pt-2.5 border-t border-[#E4EAF3] flex flex-wrap items-center justify-between gap-3 text-xs">
                      <div className="flex flex-wrap items-center gap-2.5 text-[#5A6B85]">
                        {msg.engine && (
                          <span className="inline-flex items-center gap-1 font-medium text-[#0B1B33]">
                            <Cpu className="w-3.5 h-3.5 text-[#0A5CFF]" />
                            {linkedTask?.engine || msg.engine}
                          </span>
                        )}
                        {msg.modelo && (
                          <span className="font-mono text-[11px] text-[#5A6B85]">
                            {routeBadgeLabel(linkedTask?.modelo || msg.modelo)}
                          </span>
                        )}
                      </div>

                      {statusText && (
                        <span
                          className={`inline-flex items-center gap-1 font-mono text-[11px] font-semibold tabular-nums ${
                            statusText === 'SUCESSO'
                              ? 'text-[#16A34A]'
                              : statusText === 'EXECUTANDO' || statusText === 'NA_FILA'
                                ? 'text-[#0A5CFF]'
                                : 'text-[#DC2626]'
                          }`}
                        >
                          {statusText === 'SUCESSO' && <CheckCircle2 className="w-3.5 h-3.5" />}
                          {(statusText === 'ERRO' || statusText === 'TIMEOUT') && (
                            <XCircle className="w-3.5 h-3.5" />
                          )}
                          {statusText}
                          {linkedTask?.duracao_s ? ` · ${linkedTask.duracao_s.toFixed(1)}s` : ''}
                        </span>
                      )}
                    </div>
                  )}

                  {!isUser && msg.confirmation_required && msg.order && !confirmDismissed && (
                    <div className="mt-3 p-3 rounded-xl bg-[#FFFBEB] border border-[#FDE68A] text-xs text-[#92400E] space-y-2.5">
                      <div className="flex items-start gap-2">
                        <AlertTriangle className="w-4 h-4 text-[#D97706] shrink-0 mt-0.5" />
                        <div>
                          <div className="font-semibold">Aprovação explícita necessária</div>
                          <div className="mt-0.5 text-[#78350F]">{msg.confirmation_reason}</div>
                        </div>
                      </div>
                      <pre className="p-2 rounded bg-white/80 border border-[#FDE68A] font-mono text-[11px] overflow-x-auto text-[#0B1B33]">
                        {JSON.stringify(msg.order, null, 2)}
                      </pre>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            setDismissedConfirms((prev) => ({ ...prev, [msg.id]: true }))
                            await onConfirmOrder(msg.order!)
                          }}
                          className="min-h-[40px] px-3.5 py-2 rounded-lg bg-[#0A5CFF] hover:bg-[#0047E0] text-white font-semibold cursor-pointer"
                        >
                          Confirmar e Executar
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setDismissedConfirms((prev) => ({ ...prev, [msg.id]: true }))
                          }
                          className="min-h-[40px] px-3.5 py-2 rounded-lg bg-white border border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33] font-medium cursor-pointer"
                        >
                          Cancelar
                        </button>
                      </div>
                    </div>
                  )}

                  {!isUser && steps.length > 0 && (
                    <div className="mt-3 bg-white border border-[#E4EAF3] rounded-xl p-3 space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold text-[#5A6B85]">
                        <span>Execução verificada passo a passo</span>
                        <span className="font-mono tabular-nums">{steps.length} passo(s)</span>
                      </div>
                      <div className="space-y-1.5 max-h-48 overflow-y-auto">
                        {steps.slice(-6).map((st) => (
                          <div
                            key={`${st.step}-${st.timestamp}`}
                            className="flex items-start justify-between gap-3 text-xs py-1.5 border-b border-[#F1F5F9] last:border-0"
                          >
                            <div className="min-w-0">
                              <span className="font-mono text-[#0A5CFF] font-semibold mr-1.5 tabular-nums">
                                #{st.step}
                              </span>
                              <span className="font-semibold text-[#0B1B33]">{st.acao}</span>
                              {st.alvo && (
                                <span className="text-[#5A6B85] ml-1.5 break-all">{st.alvo}</span>
                              )}
                              {st.resultado && (
                                <div className="text-[11px] text-[#5A6B85] truncate">
                                  {st.resultado}
                                </div>
                              )}
                            </div>
                            {st.thumbnail && (
                              <button
                                type="button"
                                onClick={() =>
                                  setLightboxMedia({
                                    url: mediaUrlWithToken(st.thumbnail!, token),
                                    name: `Passo #${st.step} — ${st.acao}`,
                                    kind: 'image',
                                  })
                                }
                                className="shrink-0 rounded-lg overflow-hidden border border-[#DCE8FF] hover:border-[#0A5CFF] cursor-pointer"
                              >
                                <img
                                  src={mediaUrlWithToken(st.thumbnail, token)}
                                  alt={`Passo ${st.step}`}
                                  loading="lazy"
                                  decoding="async"
                                  className="w-16 h-11 object-cover"
                                />
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {!isUser && linkedTask && (linkedTask.sumario || linkedTask.erro) && (
                    <div
                      className={`mt-3 rounded-xl px-3 py-2.5 text-xs border ${
                        linkedTask.erro
                          ? 'bg-[#FEF2F2] border-[#FECACA] text-[#991B1B]'
                          : 'bg-white border-[#DCE8FF] text-[#0B1B33]'
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold mb-1">
                        <Terminal className="w-3.5 h-3.5" />
                        {linkedTask.erro ? 'Diagnóstico da falha' : 'Resultado'}
                      </div>
                      <div className="whitespace-pre-wrap font-mono text-[11px] leading-relaxed max-h-36 overflow-y-auto">
                        {linkedTask.erro || linkedTask.detalhes || linkedTask.sumario}
                      </div>
                    </div>
                  )}

                  {!isUser && mediaList.length > 0 && (
                    <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {mediaList.map((m) => {
                        const src = mediaUrlWithToken(m.url, token)
                        if (m.kind === 'image') {
                          return (
                            <div
                              key={m.name}
                              className="rounded-xl overflow-hidden border border-[#E4EAF3] bg-white"
                            >
                              <button
                                type="button"
                                onClick={() =>
                                  setLightboxMedia({ url: src, name: m.name, kind: 'image' })
                                }
                                className="block w-full text-left cursor-pointer hover:opacity-95 transition-opacity"
                              >
                                <img
                                  src={src}
                                  alt={m.name}
                                  loading="lazy"
                                  decoding="async"
                                  className="w-full h-44 object-cover"
                                />
                              </button>
                              <div className="px-2.5 py-2 flex items-center justify-between gap-2 text-[11px]">
                                <span className="font-mono text-[#5A6B85] truncate">{m.name}</span>
                                <button
                                  type="button"
                                  onClick={() => onOpenMedia(m)}
                                  className="text-[#0A5CFF] font-semibold hover:underline shrink-0 cursor-pointer"
                                >
                                  Galeria
                                </button>
                              </div>
                            </div>
                          )
                        }
                        if (m.kind === 'video') {
                          return (
                            <div
                              key={m.name}
                              className="rounded-xl overflow-hidden border border-[#E4EAF3] bg-white"
                            >
                              <video
                                src={src}
                                controls
                                playsInline
                                preload="metadata"
                                className="w-full h-44 bg-[#0B1B33]"
                              />
                              <div className="px-2.5 py-2 flex items-center justify-between gap-2 text-[11px]">
                                <span className="font-mono text-[#5A6B85] truncate">{m.name}</span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    setLightboxMedia({ url: src, name: m.name, kind: 'video' })
                                  }
                                  className="text-[#0A5CFF] font-semibold hover:underline shrink-0 cursor-pointer"
                                >
                                  Expandir
                                </button>
                              </div>
                            </div>
                          )
                        }
                        return null
                      })}
                    </div>
                  )}

                  {!isUser && isRunning && msg.task_id && (
                    <div className="mt-3">
                      <button
                        type="button"
                        onClick={() => onCancelTask(msg.task_id!)}
                        className="min-h-[40px] inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-semibold text-[#DC2626] bg-[#FEF2F2] hover:bg-[#FEE2E2] border border-[#FECACA] cursor-pointer"
                      >
                        <Square className="w-3 h-3 fill-current" />
                        Parar tarefa em andamento
                      </button>
                    </div>
                  )}
                </div>
              </div>
            )
          })
        )}
        <div ref={endRef} />
      </div>

      {pendingVoiceConfirm && (
        <div className="mx-3 sm:mx-4 mb-2 p-3 rounded-xl bg-[#FFFBEB] border border-[#FDE68A] text-xs text-[#92400E] flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2 min-w-0">
            <AlertTriangle className="w-4 h-4 text-[#D97706] shrink-0 mt-0.5" />
            <div className="min-w-0">
              <div className="font-semibold">
                Trava de segurança por voz ({pendingVoiceConfirm.safety.risk_level.toUpperCase()})
              </div>
              <div className="text-[#78350F]">{pendingVoiceConfirm.safety.confirmation_reason}</div>
              <div className="mt-1 font-mono text-[11px] text-[#0B1B33] truncate">
                “{pendingVoiceConfirm.text}”
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => void handleFinalTranscript(pendingVoiceConfirm.text, true)}
              className="min-h-[40px] px-3.5 py-1.5 rounded-lg bg-[#0A5CFF] hover:bg-[#0047E0] text-white font-semibold cursor-pointer"
            >
              Confirmar e Executar
            </button>
            <button
              type="button"
              onClick={() => {
                setInput(pendingVoiceConfirm.text)
                setPendingVoiceConfirm(null)
              }}
              className="min-h-[40px] px-3.5 py-1.5 rounded-lg bg-white border border-[#FDE68A] text-[#78350F] font-medium cursor-pointer"
            >
              Editar / Cancelar
            </button>
          </div>
        </div>
      )}

      {(listening || transcribing || voiceError) && (
        <div className="px-4 py-2 border-t border-[#E4EAF3] bg-[#EEF4FF]/70 flex items-center justify-between gap-3 text-xs">
          {listening ? (
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="flex items-end gap-0.5 h-4 shrink-0" aria-hidden="true">
                {[0.55, 1.0, 0.72, 0.88, 0.48].map((mult, idx) => (
                  <span
                    key={idx}
                    className="w-1 rounded-full bg-[#0A5CFF] origin-bottom transition-transform duration-75"
                    style={{
                      height: '16px',
                      transform: `scaleY(${Math.max(0.22, Math.min(1, audioLevel * mult + 0.14)).toFixed(2)})`,
                    }}
                  />
                ))}
              </div>
              <span className="text-[#0047E0] font-semibold truncate">
                Ouvindo você (pt-BR)... toque no microfone para concluir.
              </span>
            </div>
          ) : transcribing ? (
            <span className="text-[#0047E0] font-semibold">Transcrevendo áudio no servidor...</span>
          ) : (
            <span className="text-[#DC2626]">{voiceError}</span>
          )}
        </div>
      )}

      {/* Barra de entrada com alvos >= 44px e atalho direto de Print */}
      <form
        onSubmit={submitText}
        className="shrink-0 p-2.5 sm:p-3.5 border-t border-[#E4EAF3] bg-[#F8FAFF] flex items-end gap-2"
      >
        <button
          type="button"
          onClick={() => void handleQuickSnapshot()}
          disabled={capturingPrint}
          aria-label="Tirar print da tela do PC"
          title="Tirar print instantâneo"
          className="h-11 w-11 rounded-xl flex items-center justify-center shrink-0 border bg-white border-[#DCE8FF] text-[#0A5CFF] hover:bg-[#EEF4FF] disabled:opacity-50 transition-colors cursor-pointer"
        >
          <Camera className="w-4 h-4" />
        </button>

        <button
          type="button"
          onClick={toggleVoiceCapture}
          disabled={transcribing}
          aria-label={listening ? 'Parar comando de voz' : 'Falar comando de voz'}
          title={listening ? 'Parar gravação' : 'Falar comando (STT)'}
          className={`h-11 w-11 rounded-xl flex items-center justify-center shrink-0 border transition-colors cursor-pointer disabled:opacity-50 ${
            listening
              ? 'bg-[#DC2626] border-[#DC2626] text-white'
              : 'bg-white border-[#DCE8FF] text-[#0A5CFF] hover:bg-[#EEF4FF]'
          }`}
        >
          {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
        </button>

        <textarea
          rows={1}
          value={input}
          onChange={(e) => {
            setInput(e.target.value)
            updateFromTextarea(e.currentTarget)
          }}
          onSelect={(e) => updateFromTextarea(e.currentTarget)}
          onKeyUp={(e) => updateFromTextarea(e.currentTarget)}
          onFocus={(e) => updateFromTextarea(e.currentTarget)}
          onBlur={handleTypingBlur}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              handleTypingBlur()
              void submitText(e)
            }
          }}
          placeholder="Converse ou peça uma ação..."
          className="flex-1 min-h-[44px] max-h-28 resize-none bg-white border border-[#DCE8FF] rounded-xl px-3.5 py-2.5 text-sm text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
        />

        <button
          type="submit"
          disabled={sending || !input.trim()}
          aria-label="Enviar mensagem"
          className="h-11 px-4 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm flex items-center gap-1.5 shrink-0 transition-colors cursor-pointer whitespace-nowrap"
        >
          <ArrowUp className="w-4 h-4" />
          <span className="hidden sm:inline">{sending ? 'Enviando...' : 'Enviar'}</span>
        </button>
      </form>

      {/* Modal Lightbox de Print / Vídeo */}
      {lightboxMedia && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={lightboxMedia.name}
          className="fixed inset-0 z-50 bg-[#0B1B33]/80 backdrop-blur-xs flex items-center justify-center p-3 sm:p-6"
          onClick={() => setLightboxMedia(null)}
        >
          <div
            className="w-full max-w-4xl bg-white border border-[#E4EAF3] rounded-2xl overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3 border-b border-[#E4EAF3] flex items-center justify-between gap-3">
              <span className="font-mono text-xs sm:text-sm font-semibold text-[#0B1B33] truncate">
                {lightboxMedia.name}
              </span>
              <div className="flex items-center gap-2 shrink-0">
                <a
                  href={lightboxMedia.url}
                  download={lightboxMedia.name}
                  className="min-h-[38px] px-3 py-1.5 rounded-xl border border-[#DCE8FF] bg-[#F8FAFF] hover:bg-[#EEF4FF] text-xs font-semibold text-[#0A5CFF] inline-flex items-center gap-1.5"
                >
                  <Download className="w-3.5 h-3.5" />
                  Baixar
                </a>
                <a
                  href={lightboxMedia.url}
                  target="_blank"
                  rel="noreferrer"
                  className="min-h-[38px] px-3 py-1.5 rounded-xl border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] hover:text-[#0B1B33] inline-flex items-center gap-1"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                  Abrir
                </a>
                <button
                  type="button"
                  onClick={() => setLightboxMedia(null)}
                  aria-label="Fechar visualizador"
                  className="min-h-[38px] min-w-[38px] flex items-center justify-center rounded-xl hover:bg-[#F4F7FC] text-[#5A6B85] cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="bg-[#0B1B33] flex items-center justify-center p-2 sm:p-4 max-h-[80vh]">
              {lightboxMedia.kind === 'video' ? (
                <video
                  src={lightboxMedia.url}
                  controls
                  autoPlay
                  playsInline
                  className="max-h-[72vh] w-full"
                />
              ) : (
                <img
                  src={lightboxMedia.url}
                  alt={lightboxMedia.name}
                  className="max-h-[72vh] w-auto object-contain rounded-lg"
                />
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
