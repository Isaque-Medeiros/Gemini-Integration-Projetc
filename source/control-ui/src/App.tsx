import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  Image as ImageIcon,
  Menu,
  MessageSquare,
  Monitor,
  Shield,
  Square,
  X,
} from 'lucide-react'
import { ApiError, controlApi, getSavedToken, saveToken } from './api'
import { ChatView } from './components/ChatView'
import { LiveStreamView } from './components/LiveStreamView'
import { MediaGalleryView } from './components/MediaGalleryView'
import { SecurityPanelView } from './components/SecurityPanelView'
import { TimelineView } from './components/TimelineView'
import { TokenPairGate } from './components/TokenPairGate'
import type {
  BusEvent,
  ChatMessage,
  ClimoTask,
  ControlSettings,
  MediaArtifact,
  ModelsStatus,
  ShieldState,
  SkillItem,
  TaskStep,
  ViewKey,
} from './types'

const NAV_ITEMS: Array<{ key: ViewKey; label: string; icon: typeof MessageSquare }> = [
  { key: 'chat', label: 'Chat Jarvis', icon: MessageSquare },
  { key: 'live', label: 'Tela ao Vivo', icon: Monitor },
  { key: 'timeline', label: 'Timeline & Logs', icon: Activity },
  { key: 'media', label: 'Mídias & Relatórios', icon: ImageIcon },
  { key: 'security', label: 'Segurança & Modelos', icon: Shield },
]

export function App() {
  const [token, setToken] = useState<string>(() => {
    const params = new URLSearchParams(window.location.search)
    const urlTok = params.get('token')
    if (urlTok) {
      saveToken(urlTok)
      return urlTok
    }
    return getSavedToken()
  })
  const [authReady, setAuthReady] = useState(false)
  const [authError, setAuthError] = useState('')
  const [connecting, setConnecting] = useState(false)

  const [view, setView] = useState<ViewKey>('chat')
  const [mobileMenu, setMobileMenu] = useState(false)
  const [wsConnected, setWsConnected] = useState(false)

  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [tasks, setTasks] = useState<ClimoTask[]>([])
  const [media, setMedia] = useState<MediaArtifact[]>([])
  const [skills, setSkills] = useState<SkillItem[]>([])
  const [models, setModels] = useState<ModelsStatus | null>(null)
  const [settings, setSettings] = useState<ControlSettings | null>(null)
  const [shield, setShield] = useState<ShieldState | null>(null)

  const [selectedModel, setSelectedModel] = useState('auto')
  const [sendingChat, setSendingChat] = useState(false)
  const [selectedTaskId, setSelectedTaskId] = useState('')
  const [selectedMedia, setSelectedMedia] = useState<MediaArtifact | null>(null)
  const [version, setVersion] = useState('3.3.0')

  const wsRef = useRef<WebSocket | null>(null)

  const loadAll = useCallback(async (tok: string) => {
    const [healthRes, chatRes, tasksRes, mediaRes, modelsRes, settingsRes, skillsRes, shieldRes] =
      await Promise.all([
        controlApi.health(),
        controlApi.getChat(tok),
        controlApi.listTasks(tok),
        controlApi.listMedia(tok),
        controlApi.getModels(tok),
        controlApi.getSettings(tok),
        controlApi.listSkills(tok),
        controlApi.getShield(tok),
      ])

    setVersion(healthRes.versao || '3.3.0')
    setMessages(chatRes.messages || [])
    setTasks(tasksRes.tasks || [])
    setMedia(mediaRes.media || [])
    setModels(modelsRes)
    setSettings(settingsRes)
    setSkills(skillsRes.skills || [])
    setShield(shieldRes.shield || null)
    if (settingsRes.default_model) {
      setSelectedModel(settingsRes.default_model)
    }
  }, [])

  const tryConnect = useCallback(
    async (candidateToken: string) => {
      setConnecting(true)
      setAuthError('')
      try {
        await loadAll(candidateToken)
        saveToken(candidateToken)
        setToken(candidateToken)
        setAuthReady(true)
      } catch (err) {
        if (err instanceof ApiError && (err.status === 401 || err.status === 429)) {
          setAuthError(err.message)
        } else {
          setAuthError(err instanceof Error ? err.message : 'Falha ao conectar.')
        }
        setAuthReady(false)
      } finally {
        setConnecting(false)
      }
    },
    [loadAll],
  )

  useEffect(() => {
    if (token) {
      void tryConnect(token)
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Aplica evento em tempo real recebido por WS /ws/events
  const applyBusEvent = useCallback(
    (ev: BusEvent) => {
      const type = ev.type
      const data = ev.data || {}
      if (type === 'hello') {
        if (ev.shield) setShield(ev.shield)
        return
      }
      if (type === 'screen.shield_changed') {
        setShield(data as unknown as ShieldState)
        return
      }

      const taskId = String(data.id || '')
      if (!taskId || !type.startsWith('task.')) return

      setTasks((prev) => {
        const idx = prev.findIndex((t) => t.id === taskId)
        const current: ClimoTask =
          idx >= 0
            ? { ...prev[idx], steps: [...(prev[idx].steps || [])] }
            : {
                id: taskId,
                tipo: String(data.tipo || ''),
                modelo: String(data.modelo || ''),
                engine: String(data.engine || ''),
                state: 'queued',
                status: 'NA_FILA',
                steps: [],
              }

        if (data.tipo) current.tipo = String(data.tipo)
        if (data.modelo) current.modelo = String(data.modelo)
        if (data.engine) current.engine = String(data.engine)

        if (type === 'task.queued') {
          current.state = 'queued'
          current.status = 'NA_FILA'
        } else if (type === 'task.started') {
          current.state = 'running'
          current.status = 'EXECUTANDO'
        } else if (type === 'task.step') {
          current.state = 'running'
          current.status = 'EXECUTANDO'
          const stepObj: TaskStep = {
            step: Number(data.step || (current.steps?.length || 0) + 1),
            total_steps: Number(data.total_steps || 0),
            acao: String(data.acao || ''),
            alvo: String(data.alvo || ''),
            modelo: String(data.modelo || current.modelo || ''),
            engine: String(data.engine || current.engine || ''),
            resultado: String(data.resultado || ''),
            motivo: String(data.motivo || ''),
            thumbnail: String(data.thumbnail || ''),
            timestamp: String(ev.timestamp || ''),
          }
          current.steps = [...(current.steps || []), stepObj]
        } else if (type === 'task.completed' || type === 'task.failed') {
          current.state = type === 'task.completed' ? 'completed' : 'failed'
          current.status = String(data.status || (type === 'task.completed' ? 'SUCESSO' : 'ERRO'))
          current.duracao_s = Number(data.duracao_s || 0)
          current.sumario = String(data.sumario || '')
          current.erro = String(data.erro || '')
          current.detalhes = String(data.detalhes || '')
          if (Array.isArray(data.media)) {
            current.media = data.media as MediaArtifact[]
          }
          if (data.tokens && typeof data.tokens === 'object') {
            current.tokens = data.tokens as ClimoTask['tokens']
          }
          // Atualiza galeria de mídia ao finalizar tarefa com artefatos
          void controlApi.listMedia(token).then((r) => setMedia(r.media || [])).catch(() => {})
        }

        const next = [...prev]
        if (idx >= 0) {
          next[idx] = current
        } else {
          next.unshift(current)
        }
        return next
      })
    },
    [token],
  )

  // Conexão WebSocket /ws/events com reconexão automática
  useEffect(() => {
    if (!authReady || !token) return
    let active = true
    let retryTimer: number | undefined

    const connectWs = () => {
      if (!active) return
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      const wsUrl = `${proto}//${window.location.host}/ws/events?token=${encodeURIComponent(token)}`
      const ws = new WebSocket(wsUrl)
      wsRef.current = ws

      ws.onopen = () => {
        if (active) setWsConnected(true)
      }
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data) as BusEvent
          applyBusEvent(parsed)
        } catch {
          // ignore malformed keepalives
        }
      }
      ws.onclose = () => {
        if (!active) return
        setWsConnected(false)
        retryTimer = window.setTimeout(connectWs, 2500)
      }
      ws.onerror = () => {
        ws.close()
      }
    }

    connectWs()
    return () => {
      active = false
      if (retryTimer) window.clearTimeout(retryTimer)
      wsRef.current?.close()
    }
  }, [authReady, token, applyBusEvent])

  const tasksMap = useMemo(() => {
    const map: Record<string, ClimoTask> = {}
    for (const t of tasks) {
      map[t.id] = t
    }
    return map
  }, [tasks])

  const runningTasks = useMemo(
    () => tasks.filter((t) => t.state === 'running' || t.state === 'queued'),
    [tasks],
  )

  const handleSendChat = async (text: string) => {
    setSendingChat(true)
    try {
      await controlApi.sendChat(token, { message: text, modelo: selectedModel })
      const refreshed = await controlApi.getChat(token)
      setMessages(refreshed.messages || [])
    } finally {
      setSendingChat(false)
    }
  }

  const handleConfirmOrder = async (order: Record<string, unknown>) => {
    setSendingChat(true)
    try {
      await controlApi.sendChat(token, { pending_order: order, confirmar: true })
      const refreshed = await controlApi.getChat(token)
      setMessages(refreshed.messages || [])
    } finally {
      setSendingChat(false)
    }
  }

  const handleCancelTask = async (taskId: string) => {
    await controlApi.cancelTask(token, taskId)
    const res = await controlApi.listTasks(token)
    setTasks(res.tasks || [])
  }

  const handleUpdateSettings = async (patch: Partial<ControlSettings>) => {
    const updated = await controlApi.updateSettings(token, patch)
    setSettings(updated)
    if (updated.default_model) setSelectedModel(updated.default_model)
  }

  const handleUnlockShield = async (pin: string): Promise<string> => {
    try {
      const res = await controlApi.unlockShield(token, pin)
      setShield(res.shield)
      return ''
    } catch (err) {
      return err instanceof Error ? err.message : 'Erro ao desbloquear.'
    }
  }

  const handleLockShield = async (pin: string, motivo: string) => {
    const res = await controlApi.lockShield(token, pin, motivo)
    setShield(res.shield)
  }

  if (!authReady) {
    return (
      <TokenPairGate
        onConnect={tryConnect}
        error={authError}
        connecting={connecting}
      />
    )
  }

  const activeNav = NAV_ITEMS.find((n) => n.key === view) || NAV_ITEMS[0]

  return (
    <div className="min-h-screen bg-[#EEF4FF] flex">
      {/* Sidebar fixa no desktop / drawer no mobile */}
      <aside
        className={`fixed inset-y-0 left-0 z-30 w-64 bg-white border-r border-[#E4EAF3] flex flex-col transition-transform lg:static lg:translate-x-0 ${
          mobileMenu ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="h-16 px-5 border-b border-[#E4EAF3] flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <img src="/logo-mark.svg" alt="Climo" className="w-8 h-8" />
            <div>
              <div className="text-base font-bold text-[#0B1B33] leading-none">Climo</div>
              <div className="text-[11px] font-mono text-[#5A6B85] mt-0.5">v{version}</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setMobileMenu(false)}
            className="lg:hidden p-1.5 text-[#5A6B85] hover:text-[#0B1B33]"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = view === item.key
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => {
                  setView(item.key)
                  setMobileMenu(false)
                }}
                className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-[#EEF4FF] text-[#0047E0] font-semibold'
                    : 'text-[#5A6B85] hover:bg-[#F8FAFF] hover:text-[#0B1B33]'
                }`}
              >
                <Icon className={`w-4 h-4 ${active ? 'text-[#0A5CFF]' : 'text-[#5A6B85]'}`} />
                <span>{item.label}</span>
              </button>
            )
          })}
        </nav>

        <div className="p-4 border-t border-[#E4EAF3] text-xs space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="text-[#5A6B85]">Tempo real (WS)</span>
            <span
              className={`font-mono font-semibold ${
                wsConnected ? 'text-[#16A34A]' : 'text-[#D97706]'
              }`}
            >
              {wsConnected ? 'Conectado' : 'Reconectando'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-[#5A6B85]">Modo</span>
            <span className="font-mono font-semibold text-[#0B1B33]">
              {settings?.modo_seguranca || 'Autônomo'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-[#5A6B85]">Screen Shield</span>
            <span
              className={`font-mono font-semibold ${
                shield?.ativo ? 'text-[#DC2626]' : 'text-[#16A34A]'
              }`}
            >
              {shield?.ativo ? 'Ativo' : 'Liberado'}
            </span>
          </div>
        </div>
      </aside>

      {/* Conteúdo principal */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-16 bg-white border-b border-[#E4EAF3] px-4 sm:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenu(true)}
              className="lg:hidden p-2 rounded-lg border border-[#E4EAF3] text-[#0B1B33]"
            >
              <Menu className="w-4 h-4" />
            </button>
            <div className="text-sm text-[#5A6B85] truncate">
              Climo <span className="mx-1.5 text-[#CBD5E1]">/</span>{' '}
              <span className="font-semibold text-[#0B1B33]">{activeNav.label}</span>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {runningTasks.length > 0 && (
              <button
                type="button"
                onClick={() => handleCancelTask(runningTasks[0].id)}
                className="px-3 py-1.5 rounded-xl bg-[#FEF2F2] hover:bg-[#FEE2E2] border border-[#FECACA] text-xs font-semibold text-[#DC2626] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
              >
                <Square className="w-3 h-3 fill-current" />
                Failsafe ({runningTasks.length})
              </button>
            )}
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 overflow-y-auto">
          <div className="max-w-7xl mx-auto h-full">
            {view === 'chat' && (
              <div className="h-[calc(100vh-8rem)] min-h-[540px]">
                <ChatView
                  token={token}
                  messages={messages}
                  tasksMap={tasksMap}
                  selectedModel={selectedModel}
                  availableModels={models?.available_choices || []}
                  sending={sendingChat}
                  onSelectModel={setSelectedModel}
                  onSendMessage={handleSendChat}
                  onConfirmOrder={handleConfirmOrder}
                  onCancelTask={handleCancelTask}
                  onOpenMedia={(item) => {
                    setSelectedMedia(item)
                    setView('media')
                  }}
                  onRefreshChat={async () => {
                    const refreshed = await controlApi.getChat(token)
                    setMessages(refreshed.messages || [])
                  }}
                />
              </div>
            )}

            {view === 'live' && (
              <LiveStreamView
                token={token}
                shield={shield}
                segurancaRestrita={Boolean(settings?.seguranca_restrita)}
                onMediaCreated={(item) => {
                  setMedia((prev) => [item, ...prev.filter((m) => m.name !== item.name)])
                }}
                onOpenMedia={(item) => {
                  setSelectedMedia(item)
                  setView('media')
                }}
              />
            )}

            {view === 'timeline' && (
              <TimelineView
                token={token}
                tasks={tasks}
                selectedTaskId={selectedTaskId}
                onSelectTask={setSelectedTaskId}
                onCancelTask={handleCancelTask}
              />
            )}

            {view === 'media' && (
              <MediaGalleryView
                token={token}
                media={media}
                selectedMedia={selectedMedia}
                onSelectMedia={setSelectedMedia}
                onRefresh={async () => {
                  const res = await controlApi.listMedia(token)
                  setMedia(res.media || [])
                }}
              />
            )}

            {view === 'security' && (
              <SecurityPanelView
                settings={settings}
                shield={shield}
                models={models}
                skills={skills}
                runningTasks={runningTasks}
                onUpdateSettings={handleUpdateSettings}
                onUnlockShield={handleUnlockShield}
                onLockShield={handleLockShield}
                onCancelTask={handleCancelTask}
                onDisconnect={() => {
                  saveToken('')
                  setToken('')
                  setAuthReady(false)
                }}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  )
}

export default App
