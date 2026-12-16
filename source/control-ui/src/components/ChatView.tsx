import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  AlertTriangle,
  ArrowUp,
  CheckCircle2,
  Cpu,
  Square,
  Terminal,
  XCircle,
} from 'lucide-react'
import { mediaUrlWithToken } from '../api'
import type { ChatMessage, ClimoTask, MediaArtifact } from '../types'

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
}: ChatViewProps) {
  const [input, setInput] = useState('')
  const [dismissedConfirms, setDismissedConfirms] = useState<Record<string, boolean>>({})
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length])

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
            Descreva o que deseja em português; o Climo planeja, escolhe o motor e devolve prints e vídeos aqui.
          </p>
        </div>
        <div className="flex items-center gap-2">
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

      {/* Caixa de envio */}
      <form
        onSubmit={submitText}
        className="p-4 border-t border-[#E4EAF3] bg-[#F8FAFF] flex items-end gap-2.5"
      >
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
          placeholder="Descreva a tarefa para o Climo executar no seu PC..."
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
