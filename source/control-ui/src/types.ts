export type ViewKey = 'chat' | 'live' | 'timeline' | 'media' | 'security'

export interface MediaArtifact {
  name: string
  kind: 'image' | 'video' | 'report' | 'artifact'
  url: string
  size_bytes?: number
  modified_at?: string
}

export interface TaskStep {
  step: number
  total_steps: number
  acao: string
  alvo: string
  modelo: string
  engine: string
  resultado: string
  motivo?: string
  thumbnail?: string
  timestamp: string
}

export interface TokenTelemetry {
  chamadas_llm?: number
  chamadas_locais?: number
  chamadas_nuvem?: number
  chamadas_economizadas?: number
  tokens_entrada?: number
  tokens_saida?: number
  tokens_cache?: number
  tokens_totais?: number
  tokens_economizados?: number
}

export interface ClimoTask {
  id: string
  tipo: string
  modelo: string
  engine?: string
  state?: 'queued' | 'running' | 'completed' | 'failed'
  status: string
  resumo?: string
  sumario?: string
  erro?: string
  detalhes?: string
  duracao_s?: number
  inicio?: string
  fim?: string
  atualizado_em?: string
  steps?: TaskStep[]
  artefatos?: string[]
  media?: MediaArtifact[]
  tokens?: TokenTelemetry
  cancel_requested?: boolean
  report_markdown?: string
}

export interface ChatMessage {
  id: string
  conversation_id?: string
  role: 'user' | 'assistant'
  text: string
  timestamp: string
  task_id?: string
  order?: Record<string, unknown>
  plan?: string
  engine?: string
  modelo?: string
  status?: string
  error?: boolean
  confirmation_required?: boolean
  confirmation_reason?: string
  intent_mode?: 'chat_opinion' | 'conversation' | 'quick_action' | 'background_job' | 'scheduled_task' | string
  resource_lock?: string
}

export interface BackgroundJob {
  id: string
  task_id?: string
  title: string
  category?: string
  resource_lock: string
  conversation_id?: string
  status: 'queued' | 'running' | 'paused' | 'completed' | 'failed' | 'cancelled' | 'interrupted' | string
  progress: number
  stage?: string
  error?: string
  result_summary?: string
  created_at?: string
  updated_at?: string
  started_at?: string
  finished_at?: string
  exclusive_lock?: boolean
}

export interface ConversationTab {
  id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
  preview?: string
}

export interface SkillItem {
  slug: string
  nome: string
  padrao_instrucao: string
  placeholders: string[]
  sucessos: number
  falhas: number
  taxa_sucesso: number
  tempo_medio_s: number
  origem: string
  atualizado_em: string
}

export interface ModelQuotaStatus {
  model_key: string
  provider: string
  status: 'available' | 'cooldown' | 'exhausted' | 'unconfigured' | string
  cooldown_until: number
  cooldown_remaining_s: number
  last_error_kind: string
  last_retry_after_s: number | null
  tokens_used_today: number
  requests_today: number
  avg_latency_ms: number
  consecutive_failures: number
}

export interface ModelsStatus {
  deepseek_api: string
  gemini_api: string
  openai_api: string
  ollama: string
  vision_enabled: boolean
  som_overlay_enabled: boolean
  default_model: string
  available_choices: string[]
  modelos_locais: Record<string, string>
  modelos_nuvem: Record<string, string>
  quotas?: Record<string, ModelQuotaStatus>
}

export interface PairingUrlItem {
  label: string
  url: string
  scope?: 'internet' | 'tailscale' | 'lan' | 'local'
}

export interface TunnelStatus {
  active: boolean
  running: boolean
  provider: string
  url: string
  error: string
  started_at: string
  cloudflared_installed: boolean
  cloudflared_path: string
  tailscale_installed: boolean
  tailscale_ip: string
  tailscale_dns: string
  tailscale_url: string
  pairing_urls?: PairingUrlItem[]
  ok?: boolean
}

export interface ControlSettings {
  seguranca_restrita: boolean
  modo_seguranca: string
  default_model: string
  token_economy_modo: boolean
  host: string
  port: number
  has_gemini_key?: boolean
  has_deepseek_key?: boolean
  has_openai_key?: boolean
  gemini_key_hint?: string
  deepseek_key_hint?: string
  openai_key_hint?: string
  vision_ready?: boolean
  ai_configured?: boolean
  lan_ips?: string[]
  pairing_urls?: PairingUrlItem[]
  tunnel?: TunnelStatus
  restart_required?: boolean
  animations_enabled?: boolean
}

export interface SettingsUpdatePayload {
  seguranca_restrita?: boolean
  default_model?: string
  token_economy_modo?: boolean
  animations_enabled?: boolean
  inbox_host?: string
  gemini_api_key?: string
  deepseek_api_key?: string
  openai_api_key?: string
}

export interface ShieldState {
  ativo: boolean
  modo: string
  motivo?: string
  ativado_em?: string
  desbloqueado_em?: string
  ja_desbloqueado?: boolean
}

export interface BusEvent {
  seq?: number
  type: string
  timestamp?: string
  data?: Record<string, unknown>
  events?: BusEvent[]
  shield?: ShieldState
}

export interface MonitorOption {
  index: number
  label: string
  left: number
  top: number
  width: number
  height: number
  scale: number
  is_primary: boolean
}

export interface SomTelemetryBox {
  id?: number | string
  label?: string
  x: number
  y: number
  width: number
  height: number
}

export interface StreamTelemetry {
  cursor_x: number | null
  cursor_y: number | null
  active_task_id: string
  active_step: string
  active_action: string
  som_boxes: SomTelemetryBox[]
  updated_at: number
}

export interface StreamStatus {
  monitor_index: number
  fps: number
  scale: number
  quality: number
  image_format: 'jpeg' | 'webp'
  remote_control_enabled: boolean
  backend: string
  dxcam_available: boolean
  webrtc_available: boolean
  frames_captured: number
  frames_sent: number
  frames_skipped: number
  last_capture_ms: number
  last_dimensions: { width: number; height: number }
  monitors: MonitorOption[]
  telemetry: StreamTelemetry
}

export interface StreamFrameMeta {
  type?: string
  skipped?: boolean
  monitor_index?: number
  width?: number
  height?: number
  format?: string
  size_bytes?: number
  capture_ms?: number
  frames_captured?: number
  frames_sent?: number
  frames_skipped?: number
  telemetry?: StreamTelemetry
}

export interface VoiceStatus {
  stt_backend: string
  stt_model: string
  language: string
  faster_whisper_available: boolean
  cloud_stt_available: boolean
  browser_web_speech_supported: boolean
  tts_voice: string
  edge_tts_available: boolean
  safety_lock_enabled: boolean
}

export interface VoiceSafety {
  text: string
  risk_level: 'safe' | 'high' | 'critical'
  requires_confirmation: boolean
  confirmation_reason: string
  confirmed_by_phrase: boolean
  safe_to_auto_execute: boolean
}

export interface VoiceCommandResponse {
  ok: boolean
  text: string
  backend?: string
  safety: VoiceSafety
  requires_confirmation?: boolean
  confirmation_reason?: string
  dispatched?: boolean
  chat?: {
    ok?: boolean
    requires_confirmation?: boolean
    confirmation_reason?: string
    task_id?: string
    plan?: string
    order?: Record<string, unknown>
    message?: ChatMessage
  }
}

export interface VoiceTtsResponse {
  ok: boolean
  backend: string
  voice: string
  mime_type: string
  audio_base64: string
  fallback_browser_tts: boolean
  text: string
}

// -- Autenticação, Contas Conectadas e GitHub (Dia 7) -----------------------

export type AuthProviderName = 'google' | 'microsoft' | 'github'

export interface AuthProviderConnection {
  connected: boolean
  email?: string
  username?: string
  connected_at?: string
}

export interface AuthUser {
  id: string
  email: string
  name: string
  avatar_url: string
  email_verified: boolean
  has_password: boolean
  role: string
  providers: Record<AuthProviderName, AuthProviderConnection>
  created_at: string
  last_login_at: string
}

export interface AuthSession {
  id: string
  auth_method: string
  device_label: string
  created_at: string
  expires_at: string
  last_seen_at: string
  current: boolean
}

export interface AuthProviderMeta {
  provider: AuthProviderName
  label: string
  configured: boolean
  client_id_env: string
  client_secret_env: string
}

export interface AuthProvidersStatus {
  email_verification_enabled: boolean
  smtp_configured: boolean
  redirect_uri: string
  providers: Record<AuthProviderName, AuthProviderMeta>
}

export interface AuthMeResponse {
  authenticated: boolean
  auth_method: string
  user: AuthUser | null
  session: AuthSession | null
}

export interface GitHubRepo {
  owner: string
  repo: string
  full_name: string
  description: string
  default_branch: string
  private: boolean
  language: string
  html_url: string
  updated_at: string
  linked: boolean
}

export interface LinkedRepo {
  id: string
  user_id?: string
  owner: string
  repo: string
  full_name: string
  default_branch: string
  auto_pr: boolean
  private: boolean
  description: string
  html_url: string
  linked_at: string
  updated_at: string
}
