export type ViewKey = 'chat' | 'timeline' | 'media' | 'security'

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
}

export interface ControlSettings {
  seguranca_restrita: boolean
  modo_seguranca: string
  default_model: string
  token_economy_modo: boolean
  host: string
  port: number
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
