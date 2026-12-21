import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  Image as ImageIcon,
  MessageSquare,
  Monitor,
  Shield,
  Sparkles,
  Square,
} from 'lucide-react'
import { ApiError, controlApi, getSavedToken, getWsUrl, saveToken } from './api'
import { ActiveJobsTray } from './components/ActiveJobsTray'
import { AuthGateView } from './components/AuthGateView'
import { ChatView } from './components/ChatView'
import { ClimoMascot } from './components/ClimoMascot'
import { OfflineIndicator, PWAInstallButton } from './components/PWAInstallButton'
import { MotionProvider, useMotion } from './context/MotionContext'

const LiveStreamView = lazy(() =>
  import('./components/LiveStreamView').then((m) => ({ default: m.LiveStreamView })),
)
const MediaGalleryView = lazy(() =>
  import('./components/MediaGalleryView').then((m) => ({ default: m.MediaGalleryView })),
)
const SecurityPanelView = lazy(() =>
  import('./components/SecurityPanelView').then((m) => ({ default: m.SecurityPanelView })),
)
const TimelineView = lazy(() =>
  import('./components/TimelineView').then((m) => ({ default: m.TimelineView })),
)
import {
  DEMO_MEDIA,
  DEMO_MESSAGES,
  DEMO_MODELS,
  DEMO_SETTINGS,
  DEMO_SHIELD,
  DEMO_SKILLS,
  DEMO_TASKS,
  DEMO_USER,
} from './demoData'
import type {
  AuthUser,
  BackgroundJob,
  BusEvent,
  ChatMessage,
  ClimoTask,
  ControlSettings,
  ConversationTab,
  MediaArtifact,
  ModelsStatus,
  SettingsUpdatePayload,
  ShieldState,
  SkillItem,
  TaskStep,
  ViewKey,
} from './types'

const ACTIVE_CONV_KEY = 'climo_active_conversation'

function getSavedConversationId(): string {
  try {
    return localStorage.getItem(ACTIVE_CONV_KEY) || 'default'
  } catch {
    return 'default'
  }
}

function saveConversationId(id: string): void {
  try {
    if (id.trim()) {
      localStorage.setItem(ACTIVE_CONV_KEY, id.trim())
    }
  } catch {
    // ignore storage blocks
  }
}

const NAV_ITEMS: Array<{ key: ViewKey; label: string; shortLabel: string; icon: typeof MessageSquare }> = [
  { key: 'chat', label: 'Chat Jarvis', shortLabel: 'Chat', icon: MessageSquare },
  { key: 'live', label: 'Tela ao Vivo', shortLabel: 'Ao Vivo', icon: Monitor },
  { key: 'timeline', label: 'Timeline & Logs', shortLabel: 'Logs', icon: Activity },
  { key: 'media', label: 'Mídias & Relatórios', shortLabel: 'Mídias', icon: ImageIcon },
  { key: 'security', label: 'Segurança & Modelos', shortLabel: 'Sistema', icon: Shield },
]

function ViewLoadingFallback() {
  return (
    <div className="bg-white border border-[#E4EAF3] rounded-2xl p-8 flex flex-col items-center justify-center gap-3 min-h-[240px]">
      <ClimoMascot mood="thinking" size="md" interactive={false} label="Carregando tela" />
      <span className="text-xs font-medium text-[#5A6B85]">Carregando painel...</span>
    </div>
  )
}

function AppContent() {
  const { animationsEnabled, toggleAnimations, hydrateFromSettings } = useMotion()
  const [token, setToken] = useState<string>(() => {
    const params = new URLSearchParams(window.location.search)
    const urlTok = params.get('token')
    if (urlTok) {
      saveToken(urlTok)
      return urlTok
    }
    return getSavedToken()
  })
  const [demoMode, setDemoMode] = useState<boolean>(() => {
    const params = new URLSearchParams(window.location.search)
    return params.get('demo') === '1'
  })
  const [authReady, setAuthReady] = useState<boolean>(() => {
    const params = new URLSearchParams(window.location.search)
    return params.get('demo') === '1'
  })
  const [authError, setAuthError] = useState('')
  const [connecting, setConnecting] = useState(false)
  const [authUser, setAuthUser] = useState<AuthUser | null>(null)
  const [authMethod, setAuthMethod] = useState('')

  const [view, setView] = useState<ViewKey>(() => {
    const params = new URLSearchParams(window.location.search)
    const v = params.get('view')
    if (v === 'chat' || v === 'live' || v === 'timeline' || v === 'media' || v === 'security') {
      return v
    }
    return 'chat'
  })
  const [wsConnected, setWsConnected] = useState(false)

  const [conversations, setConversations] = useState<ConversationTab[]>([])
  const [activeConversationId, setActiveConversationId] = useState<string>(() =>
    getSavedConversationId(),
  )
  const [demoMessagesByConv, setDemoMessagesByConv] = useState<Record<string, ChatMessage[]>>({})
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [tasks, setTasks] = useState<ClimoTask[]>([])
  const [jobs, setJobs] = useState<BackgroundJob[]>([])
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
    const [
      healthRes,
      convListRes,
      tasksRes,
      mediaRes,
      modelsRes,
      settingsRes,
      skillsRes,
      shieldRes,
      jobsRes,
    ] = await Promise.all([
      controlApi.health(),
      controlApi.listConversations(tok),
      controlApi.listTasks(tok),
      controlApi.listMedia(tok),
      controlApi.getModels(tok),
      controlApi.getSettings(tok),
      controlApi.listSkills(tok),
      controlApi.getShield(tok),
      controlApi.listJobs(tok).catch(() => ({ jobs: [] })),
    ])

    const tabs = convListRes.conversations || []
    setConversations(tabs)
    const savedCid = getSavedConversationId()
    const resolvedCid =
      tabs.some((t) => t.id === savedCid)
        ? savedCid
        : tabs.length > 0
          ? tabs[0].id
          : 'default'
    setActiveConversationId(resolvedCid)
    saveConversationId(resolvedCid)

    const chatRes = await controlApi.getChat(tok, resolvedCid)
    setVersion(healthRes.versao || '3.3.0')
    setMessages(chatRes.messages || [])
    setTasks(tasksRes.tasks || [])
    setJobs(jobsRes.jobs || [])
    setMedia(mediaRes.media || [])
    setModels(modelsRes)
    setSettings(settingsRes)
    setSkills(skillsRes.skills || [])
    setShield(shieldRes.shield || null)
    hydrateFromSettings(settingsRes.animations_enabled)
    if (settingsRes.default_model) {
      setSelectedModel(settingsRes.default_model)
    }
  }, [hydrateFromSettings])

  const refreshAuthMe = useCallback(async (tok: string = '') => {
    try {
      const me = await controlApi.authMe(tok)
      setAuthUser(me.user || null)
      setAuthMethod(me.auth_method || '')
      return me
    } catch {
      return null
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
        await refreshAuthMe(candidateToken)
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
    [loadAll, refreshAuthMe],
  )

  const handleSessionAuthenticated = useCallback(
    async (knownUser?: AuthUser | null) => {
      setConnecting(true)
      setAuthError('')
      try {
        await loadAll('')
        if (knownUser !== undefined) {
          setAuthUser(knownUser)
        } else {
          await refreshAuthMe('')
        }
        saveToken('')
        setToken('')
        setAuthReady(true)
      } catch (err) {
        setAuthError(err instanceof Error ? err.message : 'Falha ao carregar sessão autenticada.')
        setAuthReady(false)
      } finally {
        setConnecting(false)
      }
    },
    [loadAll, refreshAuthMe],
  )

  const handleLogout = useCallback(async () => {
    if (!demoMode) {
      try {
        await controlApi.authLogout(token)
      } catch {
        // limpa estado local mesmo se servidor estiver offline
      }
    }
    saveToken('')
    setToken('')
    setAuthUser(null)
    setAuthMethod('')
    setDemoMode(false)
    setAuthReady(false)
    setWsConnected(false)
  }, [demoMode, token])

  const enterDemoMode = useCallback(() => {
    const nowIso = new Date().toISOString()
    setDemoMode(true)
    setAuthReady(true)
    setWsConnected(true)
    setAuthUser(DEMO_USER)
    setAuthMethod('google')
    setConversations([
      {
        id: 'default',
        title: 'Conversa principal',
        created_at: nowIso,
        updated_at: nowIso,
        message_count: DEMO_MESSAGES.length,
        preview: DEMO_MESSAGES[DEMO_MESSAGES.length - 1]?.text.slice(0, 80) || '',
      },
    ])
    setActiveConversationId('default')
    setDemoMessagesByConv({ default: DEMO_MESSAGES })
    setMessages(DEMO_MESSAGES)
    setTasks(DEMO_TASKS)
    setMedia(DEMO_MEDIA)
    setModels(DEMO_MODELS)
    setSettings(DEMO_SETTINGS)
    setSkills(DEMO_SKILLS)
    setShield(DEMO_SHIELD)
    setSelectedModel(DEMO_SETTINGS.default_model)
  }, [])

  useEffect(() => {
    if (demoMode) {
      enterDemoMode()
      return
    }
    if (token) {
      void tryConnect(token)
      return
    }
    // Tenta restaurar sessão HttpOnly existente (ex.: login por Gmail/OAuth)
    void (async () => {
      try {
        const me = await controlApi.authMe('')
        if (me && me.authenticated) {
          setAuthUser(me.user || null)
          setAuthMethod(me.auth_method || '')
          await loadAll('')
          setAuthReady(true)
        }
      } catch {
        // Sem sessão ativa — permanece no AuthGateView
      }
    })()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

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
      if (type === 'job.updated') {
        const job = data.job as BackgroundJob | undefined
        if (job && job.id) {
          setJobs((prev) => {
            const idx = prev.findIndex((j) => j.id === job.id)
            if (idx >= 0) {
              const next = [...prev]
              next[idx] = job
              return next
            }
            return [job, ...prev]
          })
        }
        return
      }
      if (type === 'chat.delta') {
        const msgId = String(data.message_id || '')
        const delta = String(data.delta || '')
        if (!msgId || !delta) return
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.id === msgId)
          if (idx >= 0) {
            const next = [...prev]
            next[idx] = { ...next[idx], text: `${next[idx].text || ''}${delta}` }
            return next
          }
          return [
            ...prev,
            {
              id: msgId,
              conversation_id: String(data.conversation_id || activeConversationId || 'default'),
              role: 'assistant',
              text: delta,
              timestamp: String(ev.timestamp || new Date().toISOString()),
              status: 'STREAMING',
            },
          ]
        })
        return
      }
      if (type === 'chat.completed') {
        const finalMsg = data.message as ChatMessage | undefined
        const msgId = String(data.message_id || finalMsg?.id || '')
        if (finalMsg) {
          setMessages((prev) => {
            const idx = prev.findIndex((m) => m.id === msgId)
            if (idx >= 0) {
              const next = [...prev]
              next[idx] = finalMsg
              return next
            }
            return [...prev, finalMsg]
          })
          setConversations((prev) =>
            prev.map((c) =>
              c.id === (finalMsg.conversation_id || activeConversationId)
                ? {
                    ...c,
                    message_count: c.message_count + 1,
                    preview: (finalMsg.text || '').slice(0, 80),
                    updated_at: finalMsg.timestamp,
                  }
                : c,
            ),
          )
        }
        setSendingChat(false)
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
    [token, activeConversationId],
  )

  useEffect(() => {
    if (!authReady || demoMode) return
    let active = true
    let retryTimer: number | undefined

    const connectWs = () => {
      if (!active) return
      const wsUrl = getWsUrl('/ws/events', token)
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
          // ignore keepalive frames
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

  const refreshConversationsAndChat = async (targetCid: string) => {
    const [convRes, chatRes] = await Promise.all([
      controlApi.listConversations(token),
      controlApi.getChat(token, targetCid),
    ])
    setConversations(convRes.conversations || [])
    setMessages(chatRes.messages || [])
  }

  const handleSelectConversation = async (cid: string) => {
    setActiveConversationId(cid)
    saveConversationId(cid)
    if (demoMode) {
      setMessages(demoMessagesByConv[cid] || [])
      return
    }
    const chatRes = await controlApi.getChat(token, cid)
    setMessages(chatRes.messages || [])
  }

  const handleCreateConversation = async () => {
    if (demoMode) {
      const nowIso = new Date().toISOString()
      const cid = `conv_demo_${Date.now()}`
      const nova: ConversationTab = {
        id: cid,
        title: 'Nova conversa',
        created_at: nowIso,
        updated_at: nowIso,
        message_count: 0,
        preview: '',
      }
      setConversations((prev) => [nova, ...prev])
      setDemoMessagesByConv((prev) => ({ ...prev, [cid]: [] }))
      setActiveConversationId(cid)
      setMessages([])
      return
    }
    const res = await controlApi.createConversation(token)
    const nova = res.conversation
    setActiveConversationId(nova.id)
    saveConversationId(nova.id)
    await refreshConversationsAndChat(nova.id)
  }

  const handleRenameConversation = async (cid: string, title: string) => {
    if (demoMode) {
      setConversations((prev) =>
        prev.map((t) => (t.id === cid ? { ...t, title, updated_at: new Date().toISOString() } : t)),
      )
      return
    }
    await controlApi.renameConversation(token, cid, title)
    const convRes = await controlApi.listConversations(token)
    setConversations(convRes.conversations || [])
  }

  const handleClearConversation = async (cid: string) => {
    if (demoMode) {
      setDemoMessagesByConv((prev) => ({ ...prev, [cid]: [] }))
      setConversations((prev) =>
        prev.map((t) =>
          t.id === cid
            ? { ...t, message_count: 0, preview: '', updated_at: new Date().toISOString() }
            : t,
        ),
      )
      if (cid === activeConversationId) setMessages([])
      return
    }
    await controlApi.clearConversation(token, cid)
    await refreshConversationsAndChat(cid)
  }

  const handleDeleteConversation = async (cid: string) => {
    if (demoMode) {
      const nextMap = { ...demoMessagesByConv }
      delete nextMap[cid]
      setDemoMessagesByConv(nextMap)
      const remaining = conversations.filter((t) => t.id !== cid)
      setConversations(remaining)
      const nextCid =
        cid === activeConversationId
          ? remaining.length > 0
            ? remaining[0].id
            : 'default'
          : activeConversationId
      setActiveConversationId(nextCid)
      setMessages(nextMap[nextCid] || [])
      return
    }
    await controlApi.deleteConversation(token, cid)
    const convRes = await controlApi.listConversations(token)
    const remaining = convRes.conversations || []
    setConversations(remaining)
    const nextCid =
      cid === activeConversationId
        ? remaining.length > 0
          ? remaining[0].id
          : 'default'
        : activeConversationId
    setActiveConversationId(nextCid)
    saveConversationId(nextCid)
    const chatRes = await controlApi.getChat(token, nextCid)
    setMessages(chatRes.messages || [])
  }

  const handleDeleteAllConversations = async () => {
    if (demoMode) {
      setDemoMessagesByConv({})
      setConversations([])
      setMessages([])
      setActiveConversationId('default')
      return
    }
    await controlApi.deleteAllConversations(token)
    setConversations([])
    setMessages([])
    setActiveConversationId('default')
    saveConversationId('default')
  }

  const handleSendChat = async (text: string) => {
    if (demoMode) {
      const cid = activeConversationId || 'default'
      const nowIso = new Date().toISOString()
      const userId = `demo-u-${Date.now()}`
      const botId = `demo-a-${Date.now() + 1}`
      const userMsg: ChatMessage = {
        id: userId,
        conversation_id: cid,
        role: 'user',
        text,
        timestamp: nowIso,
      }
      setSendingChat(true)
      setDemoMessagesByConv((prev) => ({
        ...prev,
        [cid]: [...(prev[cid] || []), userMsg],
      }))
      setMessages((prev) => [...prev, userMsg])
      setConversations((prev) => {
        const exists = prev.some((t) => t.id === cid)
        if (!exists) {
          return [
            {
              id: cid,
              title: text.slice(0, 42) + (text.length > 42 ? '...' : ''),
              created_at: nowIso,
              updated_at: nowIso,
              message_count: 1,
              preview: text.slice(0, 80),
            },
            ...prev,
          ]
        }
        return prev.map((t) =>
          t.id === cid
            ? {
                ...t,
                title: t.title === 'Nova conversa' ? text.slice(0, 42) : t.title,
                message_count: t.message_count + 1,
                preview: text.slice(0, 80),
                updated_at: nowIso,
              }
            : t,
        )
      })
      window.setTimeout(() => {
        const botMsg: ChatMessage = {
          id: botId,
          conversation_id: cid,
          role: 'assistant',
          text: `Simulação (Preview): recebi "${text}". Quando você rodar no seu Windows em casa, eu executo essa ordem de verdade no PC e anexo os prints aqui.`,
          timestamp: new Date().toISOString(),
          engine: 'Modo Preview Interativo',
          modelo: selectedModel,
          status: 'PREVIEW',
        }
        setDemoMessagesByConv((prev) => ({
          ...prev,
          [cid]: [...(prev[cid] || []), botMsg],
        }))
        setMessages((prev) => [...prev, botMsg])
        setConversations((prev) =>
          prev.map((t) =>
            t.id === cid
              ? {
                  ...t,
                  message_count: t.message_count + 1,
                  preview: botMsg.text.slice(0, 80),
                  updated_at: botMsg.timestamp,
                }
              : t,
          ),
        )
        setSendingChat(false)
      }, 450)
      return
    }
    const cid = activeConversationId || 'default'
    const optimisticId = `opt-u-${Date.now()}`
    const nowIso = new Date().toISOString()
    const optimisticMsg: ChatMessage = {
      id: optimisticId,
      conversation_id: cid,
      role: 'user',
      text,
      timestamp: nowIso,
    }
    setMessages((prev) => [...prev, optimisticMsg])
    setConversations((prev) => {
      const exists = prev.some((c) => c.id === cid)
      if (!exists) {
        return [
          {
            id: cid,
            title: text.slice(0, 42) + (text.length > 42 ? '...' : ''),
            created_at: nowIso,
            updated_at: nowIso,
            message_count: 1,
            preview: text.slice(0, 80),
          },
          ...prev,
        ]
      }
      return prev.map((c) =>
        c.id === cid
          ? {
              ...c,
              message_count: c.message_count + 1,
              preview: text.slice(0, 80),
              updated_at: nowIso,
            }
          : c,
      )
    })

    setSendingChat(true)
    try {
      const res = await controlApi.sendChat(token, {
        conversation_id: cid,
        message: text,
        modelo: selectedModel,
        async_ack: wsConnected,
      })
      if (res.user_message) {
        setMessages((prev) => prev.map((m) => (m.id === optimisticId ? res.user_message! : m)))
      }
      if (res.accepted && res.async_ack) {
        // Resposta chegará via WS chat.delta / chat.completed (sem round-trip GET redundante)
        return
      }
      if (res.message) {
        setMessages((prev) => [...prev, res.message!])
        setConversations((prev) =>
          prev.map((c) =>
            c.id === cid
              ? {
                  ...c,
                  message_count: c.message_count + 1,
                  preview: (res.message!.text || '').slice(0, 80),
                  updated_at: res.message!.timestamp,
                }
              : c,
          ),
        )
      }
      setSendingChat(false)
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== optimisticId))
      setSendingChat(false)
      throw err
    }
  }

  const handleConfirmOrder = async (order: Record<string, unknown>) => {
    if (demoMode) return
    setSendingChat(true)
    try {
      await controlApi.sendChat(token, {
        conversation_id: activeConversationId,
        pending_order: order,
        confirmar: true,
      })
      await refreshConversationsAndChat(activeConversationId)
    } finally {
      setSendingChat(false)
    }
  }

  const handleCancelTask = async (taskId: string) => {
    if (demoMode) return
    await controlApi.cancelTask(token, taskId)
    const res = await controlApi.listTasks(token)
    setTasks(res.tasks || [])
  }

  const handlePauseJob = async (jobId: string) => {
    if (demoMode) {
      setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, status: 'paused', stage: 'Pausado' } : j)))
      return
    }
    const res = await controlApi.pauseJob(token, jobId)
    setJobs((prev) => prev.map((j) => (j.id === jobId ? res.job : j)))
  }

  const handleResumeJob = async (jobId: string) => {
    if (demoMode) {
      setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, status: 'running', stage: 'Em execução' } : j)))
      return
    }
    const res = await controlApi.resumeJob(token, jobId)
    setJobs((prev) => prev.map((j) => (j.id === jobId ? res.job : j)))
  }

  const handleCancelJob = async (jobId: string) => {
    if (demoMode) {
      setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, status: 'cancelled', stage: 'Cancelado' } : j)))
      return
    }
    const res = await controlApi.cancelJob(token, jobId)
    setJobs((prev) => prev.map((j) => (j.id === jobId ? res.job : j)))
  }

  const handleUpdateSettings = async (patch: SettingsUpdatePayload) => {
    if (demoMode) {
      setSettings((prev) => {
        const base = prev || DEMO_SETTINGS
        const nextHost = patch.inbox_host ?? base.host
        return {
          ...base,
          seguranca_restrita: patch.seguranca_restrita ?? base.seguranca_restrita,
          modo_seguranca:
            (patch.seguranca_restrita ?? base.seguranca_restrita) ? 'Restrito' : 'Autônomo',
          token_economy_modo: patch.token_economy_modo ?? base.token_economy_modo,
          animations_enabled: patch.animations_enabled ?? base.animations_enabled,
          host: nextHost,
          has_gemini_key: patch.gemini_api_key ? true : base.has_gemini_key,
          has_deepseek_key: patch.deepseek_api_key ? true : base.has_deepseek_key,
          has_openai_key: patch.openai_api_key ? true : base.has_openai_key,
          pairing_urls:
            nextHost === '0.0.0.0'
              ? DEMO_SETTINGS.pairing_urls
              : [DEMO_SETTINGS.pairing_urls![1]],
        }
      })
      return
    }
    const updated = await controlApi.updateSettings(token, patch)
    setSettings(updated)
    if (updated.default_model) setSelectedModel(updated.default_model)
    try {
      const freshModels = await controlApi.getModels(token)
      setModels(freshModels)
    } catch {
      // ignore transient models refresh failure
    }
  }

  const handleUnlockShield = async (pin: string): Promise<string> => {
    if (demoMode) {
      setShield({ ativo: false, modo: 'liberado' })
      return ''
    }
    try {
      const res = await controlApi.unlockShield(token, pin)
      setShield(res.shield)
      return ''
    } catch (err) {
      return err instanceof Error ? err.message : 'Erro ao desbloquear.'
    }
  }

  const handleLockShield = async (pin: string, motivo: string) => {
    if (demoMode) {
      setShield({ ativo: true, modo: 'bloqueado', motivo })
      return
    }
    const res = await controlApi.lockShield(token, pin, motivo)
    setShield(res.shield)
  }

  if (!authReady) {
    return (
      <AuthGateView
        onConnectToken={tryConnect}
        onAuthenticated={handleSessionAuthenticated}
        onEnterDemo={enterDemoMode}
        error={authError}
        connecting={connecting}
      />
    )
  }

  const activeNav = NAV_ITEMS.find((n) => n.key === view) || NAV_ITEMS[0]

  return (
    <div
      className={`bg-[#F4F7FC] flex flex-col lg:flex-row ${
        view === 'chat' ? 'h-dvh overflow-hidden' : 'min-h-dvh lg:h-dvh lg:overflow-hidden'
      }`}
    >
      {/* Sidebar Desktop (256px) */}
      <aside className="hidden lg:flex w-64 shrink-0 bg-white border-r border-[#E4EAF3] flex-col lg:h-full">
        <div className="h-14 px-5 border-b border-[#E4EAF3] flex items-center justify-between gap-2.5">
          <div className="flex items-center gap-2.5">
            <ClimoMascot
              mood={runningTasks.length > 0 ? 'thinking' : wsConnected ? 'idle' : 'alert'}
              size="xs"
              label="Climo"
            />
            <div className="flex items-baseline gap-2">
              <span className="text-base font-bold text-[#0B1B33] leading-none">Climo</span>
              <span className="text-[11px] font-mono text-[#5A6B85] tabular-nums">v{version}</span>
            </div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1" aria-label="Navegação desktop">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = view === item.key
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setView(item.key)}
                className={`w-full min-h-[44px] flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-[#EEF4FF] text-[#0047E0] font-semibold'
                    : 'text-[#5A6B85] hover:bg-[#F8FAFF] hover:text-[#0B1B33]'
                }`}
              >
                <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-[#0A5CFF]' : 'text-[#5A6B85]'}`} />
                <span className="truncate">{item.label}</span>
              </button>
            )
          })}
        </nav>

        <div className="p-4 border-t border-[#E4EAF3] text-xs space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[#5A6B85]">Tempo real</span>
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
          {authUser && (
            <div className="pt-2.5 mt-1 border-t border-[#E4EAF3] flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-xs font-semibold text-[#0B1B33] truncate">{authUser.name}</div>
                <div className="text-[11px] text-[#5A6B85] truncate">{authUser.email}</div>
              </div>
              <button
                type="button"
                onClick={() => void handleLogout()}
                className="text-[11px] font-semibold text-[#5A6B85] hover:text-[#DC2626] shrink-0 cursor-pointer"
              >
                Sair
              </button>
            </div>
          )}
        </div>
      </aside>

      {/* Área Principal */}
      <div
        className={`flex-1 flex flex-col min-w-0 ${
          view === 'chat' ? 'min-h-0 h-full' : 'min-h-dvh lg:min-h-0 lg:h-full'
        }`}
      >
        <header className="sticky top-0 z-30 h-13 lg:h-14 shrink-0 bg-white/95 backdrop-blur-md border-b border-[#E4EAF3] px-4 sm:px-6 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="lg:hidden shrink-0">
              <ClimoMascot
                mood={runningTasks.length > 0 ? 'thinking' : wsConnected ? 'idle' : 'alert'}
                size="xs"
                label="Climo"
              />
            </div>
            <div className="text-sm text-[#5A6B85] truncate">
              <span className="font-semibold text-[#0B1B33] lg:font-normal lg:text-[#5A6B85]">
                Climo
              </span>
              <span className="mx-1.5 text-[#CBD5E1]">/</span>
              <span className="font-semibold text-[#0B1B33]">{activeNav.label}</span>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => {
                const next = !animationsEnabled
                toggleAnimations()
                if (authReady && !demoMode) {
                  void controlApi.updateSettings(token, { animations_enabled: next }).catch(() => {})
                }
              }}
              aria-pressed={animationsEnabled}
              aria-label={animationsEnabled ? 'Desativar animações' : 'Ativar animações'}
              title={animationsEnabled ? 'Animações ON (toque para modo leve)' : 'Animações OFF (modo leve)'}
              className={`min-h-[38px] min-w-[38px] px-2.5 py-1.5 rounded-xl border text-xs font-semibold inline-flex items-center justify-center gap-1 transition-colors cursor-pointer ${
                animationsEnabled
                  ? 'bg-[#EEF4FF] border-[#DCE8FF] text-[#0A5CFF]'
                  : 'bg-white border-[#E4EAF3] text-[#7A8AA3] hover:text-[#0B1B33]'
              }`}
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span className="hidden md:inline">{animationsEnabled ? 'Animado' : 'Leve'}</span>
            </button>
            <PWAInstallButton compact />
            <span
              className={`lg:hidden font-mono text-[11px] font-semibold ${
                wsConnected ? 'text-[#16A34A]' : 'text-[#D97706]'
              }`}
            >
              {wsConnected ? 'ON' : 'OFF'}
            </span>
            {runningTasks.length > 0 && (
              <button
                type="button"
                onClick={() => handleCancelTask(runningTasks[0].id)}
                className="min-h-[38px] px-3 py-1.5 rounded-xl bg-[#FEF2F2] hover:bg-[#FEE2E2] border border-[#FECACA] text-xs font-semibold text-[#DC2626] inline-flex items-center gap-1.5 whitespace-nowrap cursor-pointer"
              >
                <Square className="w-3 h-3 fill-current" />
                Failsafe ({runningTasks.length})
              </button>
            )}
          </div>
        </header>

        <main
          className={`flex-1 min-h-0 p-3 sm:p-5 lg:p-6 pb-20 lg:pb-6 ${
            view === 'chat' ? 'flex flex-col overflow-hidden' : 'overflow-y-auto'
          }`}
        >
          <div
            className={`max-w-7xl w-full mx-auto ${
              view === 'chat' ? 'flex-1 min-h-0 flex flex-col' : ''
            }`}
          >
            {demoMode && (
              <div className="mb-3 shrink-0 bg-[#EEF4FF] border border-[#DCE8FF] rounded-2xl px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-[#0B1B33]">
                <span>
                  <strong className="text-[#0A5CFF]">Modo Preview Interativo:</strong> você está vendo a interface exata que abre no Windows e no celular.
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setDemoMode(false)
                    setAuthReady(false)
                  }}
                  className="px-3 py-1.5 rounded-lg bg-white border border-[#DCE8FF] text-[#0A5CFF] font-semibold hover:bg-[#F8FAFF] cursor-pointer"
                >
                  Conectar a um PC real
                </button>
              </div>
            )}
            {view === 'chat' && (
              <div className="space-y-3 flex-1 min-h-0 flex flex-col">
                {settings && settings.ai_configured === false && (
                  <div className="bg-[#FFF7E6] border border-[#FCD34D] rounded-2xl px-4 py-3 flex flex-wrap items-center justify-between gap-3 shrink-0">
                    <div className="text-xs sm:text-sm text-[#78350F]">
                      <strong className="font-semibold">Falta só um passo:</strong> cole sua
                      chave de IA (Google Gemini ou DeepSeek) para o Climo enxergar a tela e
                      executar comandos.
                    </div>
                    <button
                      type="button"
                      onClick={() => setView('security')}
                      className="min-h-[40px] px-4 py-1.5 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white text-xs font-semibold shrink-0 cursor-pointer"
                    >
                      Configurar IA agora
                    </button>
                  </div>
                )}
                <ActiveJobsTray
                  jobs={jobs}
                  onPause={handlePauseJob}
                  onResume={handleResumeJob}
                  onCancel={handleCancelJob}
                />
                <div className="flex-1 min-h-0">
                  <ChatView
                    token={token}
                    conversations={conversations}
                    activeConversationId={activeConversationId}
                    messages={messages}
                    tasksMap={tasksMap}
                    media={media}
                    selectedModel={selectedModel}
                    availableModels={models?.available_choices || []}
                    sending={sendingChat}
                    demoMode={demoMode}
                    onSelectConversation={handleSelectConversation}
                    onCreateConversation={handleCreateConversation}
                    onRenameConversation={handleRenameConversation}
                    onClearConversation={handleClearConversation}
                    onDeleteConversation={handleDeleteConversation}
                    onDeleteAllConversations={handleDeleteAllConversations}
                    onSelectModel={setSelectedModel}
                    onSendMessage={handleSendChat}
                    onConfirmOrder={handleConfirmOrder}
                    onCancelTask={handleCancelTask}
                    onMediaCreated={(item) => {
                      setMedia((prev) => [item, ...prev.filter((m) => m.name !== item.name)])
                    }}
                    onOpenMedia={(item) => {
                      setSelectedMedia(item)
                      setView('media')
                    }}
                    onOpenLive={() => setView('live')}
                    onRefreshChat={async () => {
                      if (demoMode) return
                      await refreshConversationsAndChat(activeConversationId)
                    }}
                  />
                </div>
              </div>
            )}

            {view === 'live' && (
              <Suspense fallback={<ViewLoadingFallback />}>
                <LiveStreamView
                  token={token}
                  shield={shield}
                  segurancaRestrita={Boolean(settings?.seguranca_restrita)}
                  demoMode={demoMode}
                  onMediaCreated={(item) => {
                    setMedia((prev) => [item, ...prev.filter((m) => m.name !== item.name)])
                  }}
                  onOpenMedia={(item) => {
                    setSelectedMedia(item)
                    setView('media')
                  }}
                />
              </Suspense>
            )}

            {view === 'timeline' && (
              <Suspense fallback={<ViewLoadingFallback />}>
                <TimelineView
                  token={token}
                  tasks={tasks}
                  selectedTaskId={selectedTaskId}
                  onSelectTask={setSelectedTaskId}
                  onCancelTask={handleCancelTask}
                />
              </Suspense>
            )}

            {view === 'media' && (
              <Suspense fallback={<ViewLoadingFallback />}>
                <MediaGalleryView
                  token={token}
                  media={media}
                  selectedMedia={selectedMedia}
                  onSelectMedia={setSelectedMedia}
                  onRefresh={async () => {
                    if (demoMode) return
                    const res = await controlApi.listMedia(token)
                    setMedia(res.media || [])
                  }}
                />
              </Suspense>
            )}

            {view === 'security' && (
              <Suspense fallback={<ViewLoadingFallback />}>
                <SecurityPanelView
                  token={token}
                  demoMode={demoMode}
                  settings={settings}
                  shield={shield}
                  models={models}
                  skills={skills}
                  runningTasks={runningTasks}
                  user={authUser}
                  authMethod={authMethod}
                  onUserChange={setAuthUser}
                  onRefreshAuth={async () => {
                    if (demoMode) return
                    await refreshAuthMe(token)
                  }}
                  onLogout={handleLogout}
                  onUpdateSettings={handleUpdateSettings}
                  onRefreshSettings={async () => {
                    if (demoMode) return
                    const updated = await controlApi.getSettings(token)
                    setSettings(updated)
                  }}
                  onUnlockShield={handleUnlockShield}
                  onLockShield={handleLockShield}
                  onCancelTask={handleCancelTask}
                  onDisconnect={() => {
                    void handleLogout()
                  }}
                />
              </Suspense>
            )}
          </div>
        </main>
      </div>

      {/* Bottom Tab Bar Mobile (Thumb Zone <= 64px) */}
      <nav
        aria-label="Navegação móvel"
        className="lg:hidden fixed bottom-0 left-0 right-0 z-40 bg-white/95 backdrop-blur-md border-t border-[#E4EAF3] pb-safe"
      >
        <div className="grid grid-cols-5 h-16">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = view === item.key
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setView(item.key)}
                className={`relative min-h-[44px] flex flex-col items-center justify-center gap-0.5 cursor-pointer transition-colors ${
                  active ? 'text-[#0A5CFF]' : 'text-[#5A6B85]'
                }`}
              >
                {active && (
                  <span className="absolute top-0 left-1/2 -translate-x-1/2 w-8 h-0.5 bg-[#0A5CFF] rounded-b" />
                )}
                <Icon className="w-5 h-5" />
                <span className="text-[10px] font-semibold tracking-tight leading-none">
                  {item.shortLabel}
                </span>
              </button>
            )
          })}
        </div>
      </nav>
      <OfflineIndicator />
    </div>
  )
}

export function App() {
  return (
    <MotionProvider>
      <AppContent />
    </MotionProvider>
  )
}

export default App
