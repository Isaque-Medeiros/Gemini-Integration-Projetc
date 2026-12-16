import type {
  ChatMessage,
  ClimoTask,
  ControlSettings,
  MediaArtifact,
  ModelsStatus,
  ShieldState,
  SkillItem,
} from './types'

const TOKEN_STORAGE_KEY = 'climo_control_token'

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
  if (!token) return url
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}token=${encodeURIComponent(token)}`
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
  const resp = await fetch(path, { ...init, headers })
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

  getChat: (token: string) =>
    requestJson<{ messages: ChatMessage[] }>('/api/chat', token),

  sendChat: (
    token: string,
    payload: {
      message?: string
      modelo?: string
      confirmar?: boolean
      pending_order?: Record<string, unknown>
    },
  ) =>
    requestJson<{
      ok: boolean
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

  listMedia: (token: string) =>
    requestJson<{ media: MediaArtifact[] }>('/api/media', token),

  listSkills: (token: string) =>
    requestJson<{ skills: SkillItem[] }>('/api/skills', token),

  getModels: (token: string) => requestJson<ModelsStatus>('/api/models', token),

  getSettings: (token: string) =>
    requestJson<ControlSettings>('/api/settings', token),

  updateSettings: (
    token: string,
    payload: Partial<Pick<ControlSettings, 'seguranca_restrita' | 'default_model' | 'token_economy_modo'>>,
  ) =>
    requestJson<ControlSettings>('/api/settings', token, {
      method: 'POST',
      body: JSON.stringify(payload),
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
}
