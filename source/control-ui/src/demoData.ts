import type {
  ChatMessage,
  ClimoTask,
  ControlSettings,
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
