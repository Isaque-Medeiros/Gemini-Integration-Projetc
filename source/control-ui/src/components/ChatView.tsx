import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  Cpu,
  Mic,
  MicOff,
  Square,
  Terminal,
  Volume2,
  VolumeX,
  XCircle,
} from 'lucide-react'
import { controlApi, mediaUrlWithToken } from '../api'
import type { ChatMessage, ClimoTask, MediaArtifact, VoiceSafety } from '../types'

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
  messages: ChatMessage[]
  tasksMap: Record<string, ClimoTask>
  selectedModel: string
  availableModels: string[]
  sending: boolean
  onSelectModel: (model: string) => void
  onSendMessage: (text: string) => Promise<void>
  onConfirmOrder: (order: Record<string, unknown>) => Promise<void>
  onCancelTask: (taskId: string) => Promise<void>
  onOpenMedia: (item: MediaArtifact) => void
  onRefreshChat?: () => Promise<void>
}

const SUGGESTIONS = [
  'Tire um print da tela atual e me mostre aqui',
  'Execute no PowerShell: Get-Date',
  'Abra https://example.com e leia o título da página',
  'Mostre os processos que estão consumindo mais memória',
]

function routeBadgeLabel(modelo: string | undefined): string {
  if (!modelo) return 'Auto'
  if (modelo.includes('local')) return `Local · ${modelo}`
  if (modelo.includes('flash') || modelo.includes('deepseek-api')) return `Econômico · ${modelo}`
  return `Nuvem · ${modelo}`
}

export function ChatView({
  token,
  messages,
  tasksMap,
  selectedModel,
  availableModels,
  sending,
  onSelectModel,
  onSendMessage,
  onConfirmOrder,
  onCancelTask,
  onOpenMedia,
  onRefreshChat,
}: ChatViewProps) {
  const [input, setInput] = useState('')
  const [dismissedConfirms, setDismissedConfirms] = useState<Record<string, boolean>>({})
  const [listening, setListening] = useState(false)
  const [transcribing, setTranscribing] = useState(false)
  const [handsFree, setHandsFree] = useState(false)
  const [ttsEnabled, setTtsEnabled] = useState(false)
  const [voiceError, setVoiceError] = useState('')
  const [pendingVoiceConfirm, setPendingVoiceConfirm] = useState<{
    text: string
    safety: VoiceSafety
  } | null>(null)

  const endRef = useRef<HTMLDivElement>(null)
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const lastSpokenMsgIdRef = useRef<string>('')

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length])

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
      // cai para Web Speech Synthesis no navegador
    }
    if ('speechSynthesis' in window) {
      window.speechSynthesis.cancel()
      const utt = new SpeechSynthesisUtterance(clean.slice(0, 320))
      utt.lang = 'pt-BR'
      window.speechSynthesis.speak(utt)
    }
  }

  // Reproduz resposta curta do assistente quando TTS está ativo
  useEffect(() => {
    if (!ttsEnabled || messages.length === 0) return
    const last = messages[messages.length - 1]
    if (last.role !== 'assistant' || last.id === lastSpokenMsgIdRef.current) return
    lastSpokenMsgIdRef.current = last.id
    void speakShortText(last.text)
  }, [messages, ttsEnabled]) // eslint-disable-line react-hooks/exhaustive-deps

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
          void speakShortText(`Preciso de confirmação antes de executar: ${res.confirmation_reason || res.safety.confirmation_reason}`)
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
          // Tenta fallback de gravação para o backend caso Web Speech falhe (ex. offline/rede)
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

  return (
    <div className="flex flex-col h-full bg-white border border-[#E4EAF3] rounded-2xl overflow-hidden">
      {/* Cabeçalho contextual do chat */}
      <div className="px-5 py-3.5 border-b border-[#E4EAF3] bg-[#F8FAFF] flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-[#0B1B33]">Chat Jarvis Unificado</h2>
          <p className="text-xs text-[#5A6B85]">
            Descreva ou fale o que deseja em português; o Climo planeja, escolhe o motor e devolve prints e vídeos aqui.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setHandsFree((h) => !h)}
            className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer ${
              handsFree
                ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                : 'bg-white border-[#DCE8FF] text-[#5A6B85] hover:text-[#0B1B33]'
            }`}
            title="Quando ativo, comandos falados seguros são enviados automaticamente após pausar a fala."
          >
            Hands-Free {handsFree ? 'ON' : 'OFF'}
          </button>

          <button
            type="button"
            onClick={() => setTtsEnabled((t) => !t)}
            className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border inline-flex items-center gap-1 transition-colors cursor-pointer ${
              ttsEnabled
                ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                : 'bg-white border-[#DCE8FF] text-[#5A6B85] hover:text-[#0B1B33]'
            }`}
            title="Ativar síntese de voz (TTS) para respostas curtas"
          >
            {ttsEnabled ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
            Voz TTS
          </button>

          <label htmlFor="chat-model-select" className="text-xs font-medium text-[#5A6B85]">
            Modelo:
          </label>
          <select
            id="chat-model-select"
            value={selectedModel}
            onChange={(e) => onSelectModel(e.target.value)}
            className="text-xs font-medium text-[#0B1B33] bg-white border border-[#DCE8FF] rounded-lg px-2.5 py-1.5 focus:outline-none focus:border-[#0A5CFF]"
          >
            {(availableModels.length > 0
              ? availableModels
              : ['auto', 'deepseek-api', 'gemini-flash', 'gemma4-local']
            ).map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Lista de mensagens */}
      <div className="flex-1 overflow-y-auto p-5 space-y-4">
        {messages.length === 0 ? (
          <div className="max-w-xl mx-auto my-8 text-center">
            <img src="/logo-mark.svg" alt="" className="w-12 h-12 mx-auto mb-3 opacity-90" />
            <h3 className="text-base font-bold text-[#0B1B33] mb-1">
              Pronto para receber ordens em linguagem natural
            </h3>
            <p className="text-sm text-[#5A6B85] mb-5">
              Sem editar arquivos JSON nem depender do Google Drive. Escolha um exemplo abaixo ou digite sua instrução.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-left">
              {SUGGESTIONS.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => setInput(item)}
                  className="p-3 rounded-xl border border-[#DCE8FF] bg-[#EEF4FF]/60 hover:bg-[#EEF4FF] text-xs font-medium text-[#0B1B33] transition-colors text-left cursor-pointer"
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((msg) => {
            const isUser = msg.role === 'user'
            const linkedTask = msg.task_id ? tasksMap[msg.task_id] : undefined
            const activeState = linkedTask?.state
            const isRunning = activeState === 'queued' || activeState === 'running'
            const statusText = linkedTask?.status || msg.status || ''
            const mediaList = (linkedTask?.media || []).filter((m) => m.url)
            const steps = linkedTask?.steps || []
            const confirmDismissed = dismissedConfirms[msg.id]

            return (
              <div
                key={msg.id}
                className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}
              >
                <div
                  className={`max-w-3xl w-full sm:w-auto rounded-2xl px-4 py-3.5 border ${
                    isUser
                      ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white sm:min-w-[260px]'
                      : 'bg-[#F8FAFF] border-[#E4EAF3] text-[#0B1B33] sm:min-w-[420px]'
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
                      <div className="flex flex-wrap items-center gap-3 text-[#5A6B85]">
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

                  {/* Confirmação para ações destrutivas */}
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
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={async () => {
                            setDismissedConfirms((prev) => ({ ...prev, [msg.id]: true }))
                            await onConfirmOrder(msg.order!)
                          }}
                          className="px-3 py-1.5 rounded-lg bg-[#0A5CFF] hover:bg-[#0047E0] text-white font-semibold cursor-pointer"
                        >
                          Confirmar e Executar
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setDismissedConfirms((prev) => ({ ...prev, [msg.id]: true }))
                          }
                          className="px-3 py-1.5 rounded-lg bg-white border border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33] font-medium cursor-pointer"
                        >
                          Cancelar
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Progresso passo a passo ao vivo */}
                  {!isUser && steps.length > 0 && (
                    <div className="mt-3 bg-white border border-[#E4EAF3] rounded-xl p-3 space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-[#5A6B85]">
                        <span>Progresso em tempo real</span>
                        <span className="font-mono tabular-nums">
                          {steps.length} passo(s)
                        </span>
                      </div>
                      <div className="space-y-1.5 max-h-44 overflow-y-auto">
                        {steps.slice(-6).map((st) => (
                          <div
                            key={`${st.step}-${st.timestamp}`}
                            className="flex items-start justify-between gap-3 text-xs py-1 border-b border-[#F1F5F9] last:border-0"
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
                              <img
                                src={mediaUrlWithToken(st.thumbnail, token)}
                                alt={`Passo ${st.step}`}
                                className="w-14 h-10 object-cover rounded border border-[#E4EAF3] shrink-0"
                              />
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Resultado final resumido ou erro */}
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

                  {/* Prints e Vídeos renderizados INLINE */}
                  {!isUser && mediaList.length > 0 && (
                    <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {mediaList.map((m) => {
                        const src = mediaUrlWithToken(m.url, token)
                        if (m.kind === 'image') {
                          return (
                            <button
                              key={m.name}
                              type="button"
                              onClick={() => onOpenMedia(m)}
                              className="group block text-left rounded-xl overflow-hidden border border-[#E4EAF3] bg-white hover:border-[#0A5CFF] transition-colors cursor-pointer"
                            >
                              <img
                                src={src}
                                alt={m.name}
                                className="w-full h-40 object-cover"
                              />
                              <div className="px-2.5 py-1.5 text-[11px] font-mono text-[#5A6B85] truncate">
                                {m.name}
                              </div>
                            </button>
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
                                className="w-full h-40 bg-[#0B1B33]"
                              />
                              <div className="px-2.5 py-1.5 text-[11px] font-mono text-[#5A6B85] truncate">
                                {m.name}
                              </div>
                            </div>
                          )
                        }
                        return null
                      })}
                    </div>
                  )}

                  {/* Botão de cancelar em execução */}
                  {!isUser && isRunning && msg.task_id && (
                    <div className="mt-3">
                      <button
                        type="button"
                        onClick={() => onCancelTask(msg.task_id!)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-[#DC2626] bg-[#FEF2F2] hover:bg-[#FEE2E2] border border-[#FECACA] cursor-pointer"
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

      {/* Aviso de confirmação de segurança por voz */}
      {pendingVoiceConfirm && (
        <div className="mx-4 mb-2 p-3 rounded-xl bg-[#FFFBEB] border border-[#FDE68A] text-xs text-[#92400E] flex flex-wrap items-center justify-between gap-3">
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
              className="px-3 py-1.5 rounded-lg bg-[#0A5CFF] hover:bg-[#0047E0] text-white font-semibold cursor-pointer"
            >
              Confirmar e Executar
            </button>
            <button
              type="button"
              onClick={() => {
                setInput(pendingVoiceConfirm.text)
                setPendingVoiceConfirm(null)
              }}
              className="px-3 py-1.5 rounded-lg bg-white border border-[#FDE68A] text-[#78350F] font-medium cursor-pointer"
            >
              Editar / Cancelar
            </button>
          </div>
        </div>
      )}

      {/* Feedback de gravação / transcrição / erro de voz */}
      {(listening || transcribing || voiceError) && (
        <div className="px-4 py-1.5 border-t border-[#E4EAF3] bg-[#EEF4FF]/60 flex items-center justify-between text-xs">
          {listening ? (
            <div className="flex items-center gap-2 text-[#0047E0] font-medium">
              <span className="inline-flex items-end gap-0.5 h-3.5" aria-hidden="true">
                <span className="w-1 bg-[#0A5CFF] rounded-full animate-pulse h-2" />
                <span className="w-1 bg-[#0A5CFF] rounded-full animate-pulse h-3.5" />
                <span className="w-1 bg-[#0A5CFF] rounded-full animate-pulse h-2.5" />
                <span className="w-1 bg-[#0A5CFF] rounded-full animate-pulse h-3" />
              </span>
              Ouvindo comando de voz em português... clique no microfone para parar.
            </div>
          ) : transcribing ? (
            <span className="text-[#0047E0] font-medium">Transcrevendo áudio no servidor...</span>
          ) : (
            <span className="text-[#DC2626]">{voiceError}</span>
          )}
        </div>
      )}

      {/* Caixa de envio + Microfone */}
      <form
        onSubmit={submitText}
        className="p-4 border-t border-[#E4EAF3] bg-[#F8FAFF] flex items-end gap-2.5"
      >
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
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void submitText(e)
            }
          }}
          placeholder="Descreva ou fale a tarefa para o Climo executar no seu PC..."
          className="flex-1 resize-none bg-white border border-[#DCE8FF] rounded-xl px-3.5 py-2.5 text-sm text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
        />
        <button
          type="submit"
          disabled={sending || !input.trim()}
          className="h-11 px-4 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm flex items-center gap-1.5 shrink-0 transition-colors cursor-pointer whitespace-nowrap"
        >
          <ArrowUp className="w-4 h-4" />
          {sending ? 'Enviando...' : 'Enviar'}
        </button>
      </form>
    </div>
  )
}

