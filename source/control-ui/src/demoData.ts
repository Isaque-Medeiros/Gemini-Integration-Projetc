import type {
  AuthProvidersStatus,
  AuthSession,
  AuthUser,
  ChatMessage,
  ClimoTask,
  ControlSettings,
  GitHubRepo,
  LinkedRepo,
  MediaArtifact,
  ModelsStatus,
  ShieldState,
  SkillItem,
} from './types'

export const DEMO_SETTINGS: ControlSettings = {
  seguranca_restrita: false,
  modo_seguranca: 'Autônomo',
  default_model: 'gemini-flash',
  token_economy_modo: true,
  host: '0.0.0.0',
  port: 8787,
  has_gemini_key: true,
  has_deepseek_key: true,
  has_openai_key: false,
  gemini_key_hint: 'AIza...9kQ2',
  deepseek_key_hint: 'sk-...7mP1',
  openai_key_hint: '',
  vision_ready: true,
  ai_configured: true,
  lan_ips: ['192.168.1.42'],
  pairing_urls: [
    {
      label: 'Mesmo Wi-Fi local (192.168.1.42)',
      url: 'http://192.168.1.42:8787/?token=climo-preview-exemplo',
      scope: 'lan',
    },
    {
      label: 'Somente neste computador (não abre no celular)',
      url: 'http://127.0.0.1:8787/?token=climo-preview-exemplo',
      scope: 'local',
    },
  ],
  restart_required: false,
}

export const DEMO_MODELS: ModelsStatus = {
  deepseek_api: 'configurado',
  gemini_api: 'configurado',
  openai_api: 'não configurado',
  ollama: 'offline (opcional)',
  vision_enabled: true,
  som_overlay_enabled: true,
  default_model: 'gemini-flash',
  available_choices: ['auto', 'gemini-flash', 'deepseek-api', 'gemma4-local'],
  modelos_locais: { 'gemma4-local': 'gemma4:e4b-it-qat' },
  modelos_nuvem: {
    'gemini-flash': 'gemini-2.5-flash',
    'deepseek-api': 'deepseek-chat',
  },
}

export const DEMO_SHIELD: ShieldState = {
  ativo: false,
  modo: 'liberado',
  motivo: '',
}

export const DEMO_TASKS: ClimoTask[] = [
  {
    id: 'demo-task-01',
    tipo: 'desktop_jarvis',
    modelo: 'gemini-flash',
    engine: 'UI Automation + Visão SoM',
    state: 'completed',
    status: 'SUCESSO',
    duracao_s: 6.4,
    sumario: 'Paint aberto, área branca detectada automaticamente e desenho concluído em 5 traços.',
    steps: [
      {
        step: 1,
        total_steps: 3,
        acao: 'Abrir Microsoft Paint e localizar canvas',
        alvo: 'mspaint.exe',
        modelo: 'gemini-flash',
        engine: 'UI Automation',
        resultado: 'OK',
        motivo: 'Janela maximizada e retângulo útil do canvas detectado.',
        timestamp: new Date(Date.now() - 48_000).toISOString(),
      },
      {
        step: 2,
        total_steps: 3,
        acao: 'Selecionar pincel e executar traços multi-partes',
        alvo: 'Canvas 0..1000',
        modelo: 'gemini-flash',
        engine: 'Desktop Jarvis v2',
        resultado: 'OK',
        motivo: 'Cabeça, orelhas, focinho e sorriso desenhados com mouseUp entre os traços.',
        timestamp: new Date(Date.now() - 43_000).toISOString(),
      },
      {
        step: 3,
        total_steps: 3,
        acao: 'Gerar captura de verificação final',
        alvo: 'print-verificacao.png',
        modelo: 'gemini-flash',
        engine: 'Screen Capture',
        resultado: 'OK',
        motivo: 'Evidência visual salva e anexada ao chat.',
        timestamp: new Date(Date.now() - 41_000).toISOString(),
      },
    ],
    tokens: {
      chamadas_llm: 1,
      tokens_totais: 840,
      tokens_economizados: 1420,
    },
  },
]

export const DEMO_MESSAGES: ChatMessage[] = [
  {
    id: 'demo-msg-1',
    role: 'user',
    text: 'Abra o Paint e desenhe um cachorrinho simples para mim ver aqui no celular',
    timestamp: new Date(Date.now() - 55_000).toISOString(),
  },
  {
    id: 'demo-msg-2',
    role: 'assistant',
    text: 'Pronto! Abri o Paint no seu Windows, detectei a área de desenho e fiz o cachorrinho em traços separados. Você também pode abrir a aba Sistema para copiar o link pronto do seu celular ou trocar sua chave Gemini/DeepSeek.',
    timestamp: new Date(Date.now() - 40_000).toISOString(),
    task_id: 'demo-task-01',
    engine: 'Desktop Jarvis + Visão',
    modelo: 'gemini-flash',
    status: 'SUCESSO',
  },
]

export const DEMO_MEDIA: MediaArtifact[] = [
  {
    name: 'print-verificacao-paint.jpg',
    kind: 'image',
    url: '../assets/showcase-workspace.jpg',
    size_bytes: 521400,
    modified_at: new Date().toISOString(),
  },
  {
    name: 'relatorio_execucao_demo.md',
    kind: 'report',
    url: '../docs/RELATORIO_TESTES_SISTEMA.md?view=1',
    size_bytes: 12400,
    modified_at: new Date().toISOString(),
  },
]

export const DEMO_SKILLS: SkillItem[] = [
  {
    slug: 'abrir-paint-desenhar',
    nome: 'Abrir Paint e desenhar por coordenadas relativas',
    padrao_instrucao: 'Abrir mspaint e executar strokes em coord_mode canvas',
    placeholders: ['objeto'],
    sucessos: 4,
    falhas: 0,
    taxa_sucesso: 100,
    tempo_medio_s: 6.2,
    origem: 'Desktop Jarvis v2',
    atualizado_em: new Date().toISOString(),
  },
]

export const DEMO_AUTH_PROVIDERS: AuthProvidersStatus = {
  email_verification_enabled: true,
  smtp_configured: true,
  redirect_uri: 'https://climo.local/auth/callback',
  providers: {
    google: {
      provider: 'google',
      label: 'Google / Gmail',
      configured: true,
      client_id_env: 'GOOGLE_CLIENT_ID',
      client_secret_env: 'GOOGLE_CLIENT_SECRET',
    },
    microsoft: {
      provider: 'microsoft',
      label: 'Microsoft',
      configured: true,
      client_id_env: 'MICROSOFT_CLIENT_ID',
      client_secret_env: 'MICROSOFT_CLIENT_SECRET',
    },
    github: {
      provider: 'github',
      label: 'GitHub',
      configured: true,
      client_id_env: 'GITHUB_CLIENT_ID',
      client_secret_env: 'GITHUB_CLIENT_SECRET',
    },
  },
}

export const DEMO_USER: AuthUser = {
  id: 'usr_demo_01',
  email: 'medeiros@gmail.com',
  name: 'Isaque Medeiros',
  avatar_url: '',
  email_verified: true,
  has_password: true,
  role: 'owner',
  providers: {
    google: {
      connected: true,
      email: 'medeiros@gmail.com',
      username: 'medeiros@gmail.com',
      connected_at: new Date(Date.now() - 86_400_000 * 3).toISOString(),
    },
    microsoft: { connected: false },
    github: {
      connected: true,
      email: 'medeiros@gmail.com',
      username: 'isaquemedeiros',
      connected_at: new Date(Date.now() - 86_400_000 * 2).toISOString(),
    },
  },
  created_at: new Date(Date.now() - 86_400_000 * 10).toISOString(),
  last_login_at: new Date(Date.now() - 120_000).toISOString(),
}

export const DEMO_SESSIONS: AuthSession[] = [
  {
    id: 'ses_demo_atual',
    auth_method: 'google',
    device_label: 'Windows · Chrome',
    created_at: new Date(Date.now() - 3_600_000 * 2).toISOString(),
    expires_at: new Date(Date.now() + 86_400_000 * 7).toISOString(),
    last_seen_at: new Date().toISOString(),
    current: true,
  },
  {
    id: 'ses_demo_mobile',
    auth_method: 'email_code',
    device_label: 'Android · Chrome',
    created_at: new Date(Date.now() - 86_400_000).toISOString(),
    expires_at: new Date(Date.now() + 86_400_000 * 6).toISOString(),
    last_seen_at: new Date(Date.now() - 600_000).toISOString(),
    current: false,
  },
]

export const DEMO_GITHUB_REPOS: GitHubRepo[] = [
  {
    owner: 'isaquemedeiros',
    repo: 'climo-assistant',
    full_name: 'isaquemedeiros/climo-assistant',
    description: 'Agente autônomo Climo para Windows, visão computacional e app móvel.',
    default_branch: 'main',
    private: false,
    language: 'Python',
    html_url: 'https://github.com/isaquemedeiros/climo-assistant',
    updated_at: new Date(Date.now() - 1_800_000).toISOString(),
    linked: true,
  },
  {
    owner: 'isaquemedeiros',
    repo: 'climo-landing',
    full_name: 'isaquemedeiros/climo-landing',
    description: 'Site oficial e central de downloads do Climo v3.3.',
    default_branch: 'main',
    private: false,
    language: 'TypeScript',
    html_url: 'https://github.com/isaquemedeiros/climo-landing',
    updated_at: new Date(Date.now() - 86_400_000).toISOString(),
    linked: false,
  },
  {
    owner: 'isaquemedeiros',
    repo: 'automacoes-pessoais',
    full_name: 'isaquemedeiros/automacoes-pessoais',
    description: 'Scripts privados de produtividade e integração diária.',
    default_branch: 'develop',
    private: true,
    language: 'TypeScript',
    html_url: 'https://github.com/isaquemedeiros/automacoes-pessoais',
    updated_at: new Date(Date.now() - 86_400_000 * 4).toISOString(),
    linked: false,
  },
]

export const DEMO_LINKED_REPOS: LinkedRepo[] = [
  {
    id: 'repo_demo_01',
    owner: 'isaquemedeiros',
    repo: 'climo-assistant',
    full_name: 'isaquemedeiros/climo-assistant',
    default_branch: 'main',
    auto_pr: true,
    private: false,
    description: 'Agente autônomo Climo para Windows, visão computacional e app móvel.',
    html_url: 'https://github.com/isaquemedeiros/climo-assistant',
    linked_at: new Date(Date.now() - 86_400_000).toISOString(),
    updated_at: new Date(Date.now() - 3_600_000).toISOString(),
  },
]

