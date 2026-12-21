import type {
  AuthMeResponse,
  AuthProviderName,
  AuthProvidersStatus,
  AuthSession,
  AuthUser,
  BackgroundJob,
  ChatMessage,
  ClimoTask,
  ControlSettings,
  ConversationTab,
  GitHubRepo,
  LinkedRepo,
  MediaArtifact,
  ModelsStatus,
  SettingsUpdatePayload,
  ShieldState,
  SkillItem,
  StreamStatus,
  TunnelStatus,
  VoiceCommandResponse,
  VoiceStatus,
  VoiceTtsResponse,
} from './types'

const TOKEN_STORAGE_KEY = 'climo_control_token'
const SERVER_URL_STORAGE_KEY = 'climo_server_url'

export function normalizeServerUrl(raw: string): string {
  const clean = raw.trim().replace(/\/+$/, '')
  if (!clean) return ''
  try {
    const parsed = new URL(clean)
    return `${parsed.protocol}//${parsed.host}`
  } catch {
    return clean
  }
}

export function getSavedServerUrl(): string {
  try {
    return normalizeServerUrl(localStorage.getItem(SERVER_URL_STORAGE_KEY) || '')
  } catch {
    return ''
  }
}

export function saveServerUrl(url: string): void {
  try {
    const norm = normalizeServerUrl(url)
    if (norm) {
      localStorage.setItem(SERVER_URL_STORAGE_KEY, norm)
    } else {
      localStorage.removeItem(SERVER_URL_STORAGE_KEY)
    }
  } catch {
    // ignore storage blocks
  }
}

export function getWsUrl(path: string, token: string): string {
  const base = getSavedServerUrl()
  const qs = token ? `?token=${encodeURIComponent(token)}` : ''
  if (base) {
    const parsed = new URL(base)
    const wsProto = parsed.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${wsProto}//${parsed.host}${path}${qs}`
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.host}${path}${qs}`
}

export function getSavedToken(): string {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

export function saveToken(token: string): void {
  try {
    if (token.trim()) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token.trim())
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY)
    }
  } catch {
    // ignore storage blocks
  }
}

export function mediaUrlWithToken(url: string, token: string): string {
  if (!url) return ''
  if (url.startsWith('./') || url.startsWith('../')) return url
  const base = getSavedServerUrl()
  const full = url.startsWith('http://') || url.startsWith('https://') ? url : `${base}${url}`
  if (!token) return full
  const sep = full.includes('?') ? '&' : '?'
  return `${full}${sep}token=${encodeURIComponent(token)}`
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function requestJson<T>(
  path: string,
  token: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const method = (init.method || 'GET').toUpperCase()
  if (method !== 'GET' && method !== 'HEAD') {
    headers.set('X-Requested-With', 'Climo')
  }
  const base = getSavedServerUrl()
  const url = `${base}${path}`
  let resp: Response
  try {
    resp = await fetch(url, { ...init, headers, credentials: 'include' })
  } catch (err) {
    if (
      window.location.protocol === 'https:' &&
      base.startsWith('http://')
    ) {
      throw new Error(
        `Bloqueado pelo navegador (HTTPS não acessa endereço HTTP local). Abra diretamente ${base} no navegador do celular (ou use um endereço HTTPS/Tailscale).`,
      )
    }
    if (base.includes('127.0.0.1') || base.includes('localhost')) {
      throw new Error(
        'O endereço 127.0.0.1 só funciona no próprio PC. No celular, ative o modo "Wi-Fi de casa/escritório" no Climo do PC e use o link com o IP da rede (ex: http://192.168.x.x:8787).',
      )
    }
    const rawMsg = err instanceof Error ? err.message : 'Failed to fetch'
    throw new Error(
      `Não foi possível alcançar o PC (${rawMsg}). Verifique se: (1) o Climo está em modo "Wi-Fi de casa/escritório" (0.0.0.0) e foi reiniciado; (2) celular e PC estão na mesma rede; (3) o Firewall do Windows permite a porta 8787.`,
    )
  }
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    const msg =
      (data && (data.erro || data.message || data.detail)) ||
      `Erro HTTP ${resp.status}`
    throw new ApiError(resp.status, String(msg))
  }
  return data as T
}

export const controlApi = {
  health: () =>
    requestJson<{
      status: string
      versao: string
      modo_seguranca: string
      default_model: string
      auth_required: boolean
    }>('/api/health', ''),

  listConversations: (token: string) =>
    requestJson<{ conversations: ConversationTab[] }>('/api/conversations', token),

  createConversation: (token: string, title?: string) =>
    requestJson<{ ok: boolean; conversation: ConversationTab }>(
      '/api/conversations',
      token,
      { method: 'POST', body: JSON.stringify(title ? { title } : {}) },
    ),

  renameConversation: (token: string, conversationId: string, title: string) =>
    requestJson<{ ok: boolean; conversation: ConversationTab }>(
      `/api/conversations/${encodeURIComponent(conversationId)}`,
      token,
      { method: 'PATCH', body: JSON.stringify({ title }) },
    ),

  clearConversation: (token: string, conversationId: string) =>
    requestJson<{ ok: boolean; id: string; removed_messages: number }>(
      `/api/conversations/${encodeURIComponent(conversationId)}/clear`,
      token,
      { method: 'POST', body: '{}' },
    ),

  deleteConversation: (token: string, conversationId: string) =>
    requestJson<{ ok: boolean; id: string; removed_messages: number }>(
      `/api/conversations/${encodeURIComponent(conversationId)}`,
      token,
      { method: 'DELETE' },
    ),

  deleteAllConversations: (token: string) =>
    requestJson<{ ok: boolean; removed_messages: number; removed_conversations: number }>(
      '/api/conversations',
      token,
      { method: 'DELETE' },
    ),

  getChat: (token: string, conversationId: string = 'default') =>
    requestJson<{ conversation_id?: string; messages: ChatMessage[] }>(
      `/api/chat?conversation_id=${encodeURIComponent(conversationId)}`,
      token,
    ),

  sendChat: (
    token: string,
    payload: {
      conversation_id?: string
      message?: string
      modelo?: string
      confirmar?: boolean
      pending_order?: Record<string, unknown>
      async_ack?: boolean
    },
  ) =>
    requestJson<{
      ok: boolean
      accepted?: boolean
      async_ack?: boolean
      pending_assistant_id?: string
      user_message?: ChatMessage
      ack_ms?: number
      conversational?: boolean
      requires_confirmation?: boolean
      confirmation_reason?: string
      task_id?: string
      plan?: string
      engine?: string
      order?: Record<string, unknown>
      message?: ChatMessage
    }>('/api/chat', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listTasks: (token: string) =>
    requestJson<{ tasks: ClimoTask[] }>('/api/tasks', token),

  getTask: (token: string, id: string) =>
    requestJson<{ task: ClimoTask }>(`/api/tasks/${encodeURIComponent(id)}`, token),

  cancelTask: (token: string, id: string) =>
    requestJson<{ ok: boolean; id: string; cancel_requested: boolean }>(
      `/api/tasks/${encodeURIComponent(id)}/cancel`,
      token,
      { method: 'POST', body: '{}' },
    ),

  listJobs: (token: string, activeOnly = false) =>
    requestJson<{ jobs: BackgroundJob[] }>(
      activeOnly ? '/api/jobs?active_only=true' : '/api/jobs',
      token,
    ),

  pauseJob: (token: string, id: string) =>
    requestJson<{ ok: boolean; job: BackgroundJob }>(
      `/api/jobs/${encodeURIComponent(id)}/pause`,
      token,
      { method: 'POST', body: '{}' },
    ),

  resumeJob: (token: string, id: string) =>
    requestJson<{ ok: boolean; job: BackgroundJob }>(
      `/api/jobs/${encodeURIComponent(id)}/resume`,
      token,
      { method: 'POST', body: '{}' },
    ),

  cancelJob: (token: string, id: string) =>
    requestJson<{ ok: boolean; job: BackgroundJob }>(
      `/api/jobs/${encodeURIComponent(id)}/cancel`,
      token,
      { method: 'POST', body: '{}' },
    ),

  listMedia: (token: string) =>
    requestJson<{ media: MediaArtifact[] }>('/api/media', token),

  listSkills: (token: string) =>
    requestJson<{ skills: SkillItem[] }>('/api/skills', token),

  getModels: (token: string) => requestJson<ModelsStatus>('/api/models', token),

  getSettings: (token: string) =>
    requestJson<ControlSettings>('/api/settings', token),

  updateSettings: (token: string, payload: SettingsUpdatePayload) =>
    requestJson<ControlSettings>('/api/settings', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getTunnelStatus: (token: string) =>
    requestJson<TunnelStatus>('/api/tunnel/status', token),

  startTunnel: (token: string, autoInstall = true) =>
    requestJson<TunnelStatus>('/api/tunnel/start', token, {
      method: 'POST',
      body: JSON.stringify({ auto_install: autoInstall }),
    }),

  stopTunnel: (token: string) =>
    requestJson<TunnelStatus>('/api/tunnel/stop', token, {
      method: 'POST',
      body: '{}',
    }),

  getShield: (token: string) =>
    requestJson<{ shield: ShieldState }>('/api/screen-shield', token),

  unlockShield: (token: string, pin: string) =>
    requestJson<{ ok: boolean; shield: ShieldState }>(
      '/api/screen-shield/unlock',
      token,
      { method: 'POST', body: JSON.stringify({ pin }) },
    ),

  lockShield: (token: string, pin: string, motivo: string) =>
    requestJson<{ ok: boolean; shield: ShieldState }>(
      '/api/screen-shield/lock',
      token,
      { method: 'POST', body: JSON.stringify({ pin, motivo }) },
    ),

  // -- Streaming ao Vivo & Controle Remoto (Fase 6) -----------------------

  getStreamStatus: (token: string) =>
    requestJson<StreamStatus>('/api/stream/status', token),

  configureStream: (
    token: string,
    payload: Partial<{
      monitor_index: number
      fps: number
      scale: number
      quality: number
      image_format: 'jpeg' | 'webp'
      remote_control_enabled: boolean
    }>,
  ) =>
    requestJson<StreamStatus>('/api/stream/config', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  streamSnapshot: (token: string, monitor_index?: number) =>
    requestJson<{ ok: boolean; media: MediaArtifact }>('/api/stream/snapshot', token, {
      method: 'POST',
      body: JSON.stringify(monitor_index !== undefined ? { monitor_index } : {}),
    }),

  streamClip: (token: string, payload?: { duration_s?: number; monitor_index?: number }) =>
    requestJson<{ ok: boolean; media: MediaArtifact }>('/api/stream/clip', token, {
      method: 'POST',
      body: JSON.stringify(payload || { duration_s: 5 }),
    }),

  sendStreamInput: (
    token: string,
    payload: {
      action: string
      nx?: number
      ny?: number
      button?: string
      delta_y?: number
      text?: string
      key?: string
      keys?: string[]
      monitor_index?: number
    },
  ) =>
    requestJson<{ ok: boolean; action?: string; x?: number; y?: number }>(
      '/api/stream/input',
      token,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),

  // -- Pipeline de Voz STT/TTS (Fase 6) ---------------------------------

  getVoiceStatus: (token: string) =>
    requestJson<VoiceStatus>('/api/voice/status', token),

  voiceTranscribe: (
    token: string,
    payload: {
      audio_base64: string
      mime_type?: string
      language?: string
      confirmar?: boolean
      auto_execute?: boolean
      modelo?: string
    },
  ) =>
    requestJson<VoiceCommandResponse>('/api/voice/transcribe', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  voiceCommand: (
    token: string,
    payload: {
      text: string
      confirmar?: boolean
      auto_execute?: boolean
      modelo?: string
    },
  ) =>
    requestJson<VoiceCommandResponse>('/api/voice/command', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  voiceTts: (token: string, payload: { text: string; voice?: string }) =>
    requestJson<VoiceTtsResponse>('/api/voice/tts', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // -- Autenticação, Sessões & OAuth (Dia 7) ------------------------------

  authProviders: () =>
    requestJson<AuthProvidersStatus>('/api/auth/providers', ''),

  authRegisterEmail: (payload: { email: string; name?: string; password?: string }) =>
    requestJson<{
      ok: boolean
      email: string
      expires_in_s: number
      resend_cooldown_s: number
      delivery: string
      message: string
    }>('/api/auth/register-email', '', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  authResendCode: (email: string) =>
    requestJson<{
      ok: boolean
      email: string
      expires_in_s: number
      resend_cooldown_s: number
      message: string
    }>('/api/auth/resend-code', '', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),

  authVerifyEmail: (email: string, code: string) =>
    requestJson<{ ok: boolean; user: AuthUser; session: AuthSession }>(
      '/api/auth/verify-email',
      '',
      {
        method: 'POST',
        body: JSON.stringify({ email, code }),
      },
    ),

  authLoginPassword: (email: string, password: string) =>
    requestJson<{ ok: boolean; user: AuthUser; session: AuthSession }>(
      '/api/auth/login-password',
      '',
      {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      },
    ),

  authStartOAuth: (provider: AuthProviderName, token: string = '') =>
    requestJson<{
      ok: boolean
      provider: AuthProviderName
      url: string
      redirect_uri: string
      expires_in_s: number
    }>(`/api/auth/oauth/${encodeURIComponent(provider)}/start`, token),

  authMe: (token: string = '') =>
    requestJson<AuthMeResponse>('/api/auth/me', token),

  authUpdateProfile: (token: string, name: string) =>
    requestJson<{ ok: boolean; user: AuthUser }>('/api/auth/me', token, {
      method: 'PATCH',
      body: JSON.stringify({ name }),
    }),

  authListSessions: (token: string = '') =>
    requestJson<{ sessions: AuthSession[] }>('/api/auth/sessions', token),

  authRevokeSession: (token: string, sessionId: string) =>
    requestJson<{ ok: boolean; id: string }>(
      `/api/auth/sessions/${encodeURIComponent(sessionId)}`,
      token,
      { method: 'DELETE' },
    ),

  authLogout: (token: string = '') =>
    requestJson<{ ok: boolean }>('/api/auth/logout', token, {
      method: 'POST',
      body: '{}',
    }),

  authUnlinkProvider: (token: string, provider: AuthProviderName) =>
    requestJson<{ ok: boolean; user: AuthUser }>(
      `/api/auth/providers/${encodeURIComponent(provider)}`,
      token,
      { method: 'DELETE' },
    ),

  // -- Integração GitHub Repositórios (Dia 7) -----------------------------

  githubListRepos: (token: string, query: string = '', page: number = 1) => {
    const params = new URLSearchParams()
    if (query.trim()) params.set('q', query.trim())
    if (page > 1) params.set('page', String(page))
    const qs = params.toString()
    return requestJson<{ connected: boolean; repos: GitHubRepo[]; message?: string }>(
      `/api/integrations/github/repos${qs ? `?${qs}` : ''}`,
      token,
    )
  },

  githubListLinked: (token: string) =>
    requestJson<{ repos: LinkedRepo[] }>('/api/integrations/github/linked', token),

  githubLinkRepo: (
    token: string,
    payload: {
      owner: string
      repo: string
      default_branch: string
      auto_pr: boolean
      private?: boolean
      description?: string
    },
  ) =>
    requestJson<{ ok: boolean; repo: LinkedRepo }>('/api/integrations/github/link', token, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  githubUpdateLinked: (
    token: string,
    linkId: string,
    patch: { default_branch?: string; auto_pr?: boolean },
  ) =>
    requestJson<{ ok: boolean; repo: LinkedRepo }>(
      `/api/integrations/github/linked/${encodeURIComponent(linkId)}`,
      token,
      { method: 'PATCH', body: JSON.stringify(patch) },
    ),

  githubUnlinkRepo: (token: string, linkId: string) =>
    requestJson<{ ok: boolean; id: string }>(
      `/api/integrations/github/linked/${encodeURIComponent(linkId)}`,
      token,
      { method: 'DELETE' },
    ),
}
