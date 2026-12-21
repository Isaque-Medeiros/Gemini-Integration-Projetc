import { useState, type FormEvent } from 'react'
import {
  Check,
  Copy,
  Cpu,
  Ear,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Lock,
  LogOut,
  Shield,
  ShieldAlert,
  Smartphone,
  Sparkles,
  Square,
  Unlock,
  UserCircle2,
  Zap,
} from 'lucide-react'
import type {
  AuthUser,
  ClimoTask,
  ControlSettings,
  ModelsStatus,
  SettingsUpdatePayload,
  ShieldState,
  SkillItem,
} from '../types'
import { controlApi } from '../api'
import { useMotion } from '../context/MotionContext'
import { ClimoMascot, type ClimoMascotMood } from './ClimoMascot'
import { ConnectedAccountsView } from './ConnectedAccountsView'
import { PWAInstallButton } from './PWAInstallButton'

type SettingsTabKey = 'appearance' | 'ai' | 'network' | 'security' | 'accounts'

const SETTINGS_TABS: Array<{ key: SettingsTabKey; label: string; icon: typeof Sparkles }> = [
  { key: 'appearance', label: 'Aparência', icon: Sparkles },
  { key: 'ai', label: 'IA & Cotas', icon: Cpu },
  { key: 'network', label: 'Celular & Rede', icon: Smartphone },
  { key: 'security', label: 'Segurança', icon: Shield },
  { key: 'accounts', label: 'Contas & Repos', icon: UserCircle2 },
]

const PREVIEW_MOODS: Array<{ mood: ClimoMascotMood; label: string }> = [
  { mood: 'idle', label: 'Normal' },
  { mood: 'happy', label: 'Feliz' },
  { mood: 'thinking', label: 'Pensando' },
  { mood: 'listening', label: 'Ouvindo' },
  { mood: 'speaking', label: 'Falando' },
  { mood: 'alert', label: 'Alerta' },
]

interface SecurityPanelViewProps {
  token?: string
  demoMode?: boolean
  settings: ControlSettings | null
  shield: ShieldState | null
  models: ModelsStatus | null
  skills: SkillItem[]
  runningTasks: ClimoTask[]
  initialTab?: SettingsTabKey
  user?: AuthUser | null
  authMethod?: string
  onUserChange?: (next: AuthUser | null) => void
  onRefreshAuth?: () => Promise<void>
  onLogout?: () => Promise<void>
  onUpdateSettings: (patch: SettingsUpdatePayload) => Promise<void>
  onRefreshSettings?: () => Promise<void>
  onUnlockShield: (pin: string) => Promise<string>
  onLockShield: (pin: string, motivo: string) => Promise<void>
  onCancelTask: (id: string) => Promise<void>
  onDisconnect: () => void
}

export function SecurityPanelView({
  token = '',
  demoMode = false,
  settings,
  shield,
  models,
  skills,
  runningTasks,
  initialTab = 'appearance',
  user = null,
  authMethod = '',
  onUserChange,
  onRefreshAuth,
  onLogout,
  onUpdateSettings,
  onRefreshSettings,
  onUnlockShield,
  onLockShield,
  onCancelTask,
  onDisconnect,
}: SecurityPanelViewProps) {
  const { animationsEnabled, prefersReducedMotion, setAnimationsEnabled } = useMotion()
  const [activeTab, setActiveTab] = useState<SettingsTabKey>(() => {
    const params = new URLSearchParams(window.location.search)
    const tabParam = params.get('tab')
    if (
      tabParam === 'appearance' ||
      tabParam === 'ai' ||
      tabParam === 'network' ||
      tabParam === 'security' ||
      tabParam === 'accounts'
    ) {
      return tabParam
    }
    return initialTab
  })
  const [previewMood, setPreviewMood] = useState<ClimoMascotMood>('listening')
  const [previewEar, setPreviewEar] = useState(true)
  const [previewAudio, setPreviewAudio] = useState(0.62)

  const [pinInput, setPinInput] = useState('')
  const [lockReason, setLockReason] = useState('Bloqueio remoto pela Central')
  const [shieldFeedback, setShieldFeedback] = useState('')

  const [geminiKey, setGeminiKey] = useState('')
  const [deepseekKey, setDeepseekKey] = useState('')
  const [openaiKey, setOpenaiKey] = useState('')
  const [showKeys, setShowKeys] = useState(false)
  const [savingKeys, setSavingKeys] = useState(false)
  const [configFeedback, setConfigFeedback] = useState('')
  const [copiedUrl, setCopiedUrl] = useState('')
  const [tunnelBusy, setTunnelBusy] = useState(false)

  const handleToggleAnimations = async (next: boolean) => {
    setAnimationsEnabled(next)
    setConfigFeedback(
      next
        ? 'Animações ativadas! O Climo está totalmente vivo.'
        : 'Animações desativadas para máxima leveza e economia de bateria.',
    )
    try {
      await onUpdateSettings({ animations_enabled: next })
    } catch {
      // preferência já aplicada localmente em localStorage
    }
  }

  const handleUnlock = async (e: FormEvent) => {
    e.preventDefault()
    const err = await onUnlockShield(pinInput)
    if (err) {
      setShieldFeedback(err)
    } else {
      setShieldFeedback('Screen Shield desbloqueado com sucesso.')
      setPinInput('')
    }
  }

  const handleLock = async () => {
    await onLockShield(pinInput, lockReason)
    setShieldFeedback('Screen Shield lógico ativado.')
    setPinInput('')
  }

  const handleSaveKeys = async (e: FormEvent) => {
    e.preventDefault()
    const patch: SettingsUpdatePayload = {}
    if (geminiKey.trim()) patch.gemini_api_key = geminiKey.trim()
    if (deepseekKey.trim()) patch.deepseek_api_key = deepseekKey.trim()
    if (openaiKey.trim()) patch.openai_api_key = openaiKey.trim()

    if (Object.keys(patch).length === 0) {
      setConfigFeedback('Cole pelo menos uma nova chave antes de salvar.')
      return
    }

    setSavingKeys(true)
    setConfigFeedback('')
    try {
      await onUpdateSettings(patch)
      setGeminiKey('')
      setDeepseekKey('')
      setOpenaiKey('')
      setConfigFeedback('Chaves salvas com segurança! Já estão prontas para uso.')
    } catch (err) {
      setConfigFeedback(err instanceof Error ? err.message : 'Erro ao salvar chaves.')
    } finally {
      setSavingKeys(false)
    }
  }

  const handleNetworkMode = async (inboxHost: '127.0.0.1' | '0.0.0.0') => {
    setConfigFeedback('')
    try {
      await onUpdateSettings({ inbox_host: inboxHost })
      setConfigFeedback(
        inboxHost === '0.0.0.0'
          ? 'Modo Wi-Fi salvo. Reinicie o Climo no Windows para liberar o acesso na rede local.'
          : 'Modo privado (PC / Tailscale) salvo.',
      )
    } catch (err) {
      setConfigFeedback(err instanceof Error ? err.message : 'Erro ao atualizar modo de rede.')
    }
  }

  const handleCopyUrl = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url)
      setCopiedUrl(url)
      window.setTimeout(() => setCopiedUrl(''), 2500)
    } catch {
      setConfigFeedback(`Copie manualmente: ${url}`)
    }
  }

  const handleToggleTunnel = async (start: boolean) => {
    if (demoMode || !token) {
      setConfigFeedback('Conecte ao PC real para ativar o túnel HTTPS.')
      return
    }
    setTunnelBusy(true)
    setConfigFeedback('')
    try {
      const res = start
        ? await controlApi.startTunnel(token, true)
        : await controlApi.stopTunnel(token)
      if (onRefreshSettings) await onRefreshSettings()
      if (start) {
        setConfigFeedback(
          res.active
            ? 'Túnel HTTPS ativo! Copie o link "Fora de casa — Túnel HTTPS" abaixo para abrir em qualquer Wi-Fi ou 4G.'
            : res.error || 'Não foi possível iniciar o túnel HTTPS agora.',
        )
      } else {
        setConfigFeedback('Túnel HTTPS encerrado.')
      }
    } catch (err) {
      setConfigFeedback(err instanceof Error ? err.message : 'Erro ao controlar o túnel HTTPS.')
    } finally {
      setTunnelBusy(false)
    }
  }

  const restrito = Boolean(settings?.seguranca_restrita)
  const isWifiMode = settings?.host === '0.0.0.0'
  const tunnelActive = Boolean(settings?.tunnel?.active)

  return (
    <div className="space-y-4">
      {/* Navegação em 5 seções limpas e fáceis de escanear no celular */}
      <div
        role="tablist"
        aria-label="Seções de configurações"
        className="bg-white border border-[#E4EAF3] rounded-2xl p-1.5 grid grid-cols-2 sm:grid-cols-5 gap-1.5"
      >
        {SETTINGS_TABS.map((tab) => {
          const Icon = tab.icon
          const selected = activeTab === tab.key
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => {
                setActiveTab(tab.key)
                setConfigFeedback('')
              }}
              className={`min-h-[42px] px-3 py-2 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition-colors cursor-pointer whitespace-nowrap ${
                tab.key === 'accounts' ? 'col-span-2 sm:col-span-1' : ''
              } ${
                selected
                  ? 'bg-[#0A5CFF] text-white'
                  : 'text-[#5A6B85] hover:bg-[#F8FAFF] hover:text-[#0B1B33]'
              }`}
            >
              <Icon className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{tab.label}</span>
            </button>
          )
        })}
      </div>

      {configFeedback && (
        <div className="text-xs font-medium text-[#0047E0] bg-[#EEF4FF] border border-[#DCE8FF] rounded-xl px-4 py-2.5">
          {configFeedback}
        </div>
      )}

      {/* ABA 1: Aparência & Climo Vivo */}
      {activeTab === 'appearance' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-6 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-5">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
                  <Sparkles className="w-5 h-5" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-[#0B1B33]">Animações &amp; Fluidez</h2>
                  <p className="text-xs text-[#5A6B85]">
                    Controle os movimentos do Climo e economize bateria em celulares básicos.
                  </p>
                </div>
              </div>
            </div>

            <div className="p-4 rounded-xl bg-[#F8FAFF] border border-[#DCE8FF] flex items-center justify-between gap-4">
              <div>
                <div className="text-sm font-bold text-[#0B1B33]">Animações do Climo</div>
                <div className="text-xs text-[#5A6B85] mt-0.5">
                  {animationsEnabled
                    ? 'Olhos acompanhando digitação, orelhinha ao vivo e transições suaves.'
                    : 'Modo leve: sem animações contínuas para máxima fluidez e economia.'}
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={animationsEnabled}
                aria-label="Alternar animações do Climo"
                onClick={() => void handleToggleAnimations(!animationsEnabled)}
                className={`min-h-[42px] px-4 py-2 rounded-xl text-xs font-semibold border cursor-pointer shrink-0 transition-colors ${
                  animationsEnabled
                    ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                    : 'bg-white border-[#DCE8FF] text-[#0B1B33]'
                }`}
              >
                {animationsEnabled ? 'Ativadas' : 'Desativadas'}
              </button>
            </div>

            {prefersReducedMotion && (
              <div className="p-3 rounded-xl bg-[#FFFBEB] border border-[#FDE68A] text-xs text-[#92400E]">
                Seu sistema está com a preferência &quot;reduzir movimento&quot; ativa. Você pode ligar ou desligar manualmente acima quando preferir.
              </div>
            )}

            <div className="space-y-2.5 text-xs text-[#5A6B85] border-t border-[#E4EAF3] pt-4">
              <div className="font-semibold text-[#0B1B33]">Otimizado para celulares básicos</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="p-3 rounded-xl bg-[#F8FAFF] border border-[#E4EAF3]">
                  <div className="font-semibold text-[#0B1B33]">Apenas GPU</div>
                  <div className="mt-0.5">Animações leves via transform e opacity, sem blur pesado.</div>
                </div>
                <div className="p-3 rounded-xl bg-[#F8FAFF] border border-[#E4EAF3]">
                  <div className="font-semibold text-[#0B1B33]">Carregamento sob demanda</div>
                  <div className="mt-0.5">Telas pesadas e imagens abrem apenas quando você precisa.</div>
                </div>
              </div>
            </div>
          </div>

          <div className="lg:col-span-6 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-5">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-bold text-[#0B1B33]">Prévia ao Vivo do Climo</h2>
                <p className="text-xs text-[#5A6B85]">
                  Teste expressões e a orelhinha reagindo ao som do microfone.
                </p>
              </div>
              <button
                type="button"
                aria-pressed={previewEar}
                onClick={() => setPreviewEar((v) => !v)}
                className={`min-h-[38px] px-3 py-1.5 rounded-xl text-xs font-semibold border inline-flex items-center gap-1.5 cursor-pointer shrink-0 ${
                  previewEar
                    ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                    : 'bg-white border-[#E4EAF3] text-[#5A6B85]'
                }`}
              >
                <Ear className="w-3.5 h-3.5" />
                Orelhinha
              </button>
            </div>

            <div className="rounded-2xl bg-[#F8FAFF] border border-[#DCE8FF] py-7 flex flex-col items-center justify-center gap-3">
              <ClimoMascot
                mood={previewMood}
                size="xl"
                showEar={previewEar}
                audioLevel={previewMood === 'listening' || previewEar ? previewAudio : 0}
                label="Prévia interativa do Climo"
              />
              <span className="text-[11px] font-mono text-[#5A6B85]">
                Toque no Climo para fazê-lo sorrir
              </span>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {PREVIEW_MOODS.map((item) => (
                <button
                  key={item.mood}
                  type="button"
                  aria-pressed={previewMood === item.mood}
                  onClick={() => setPreviewMood(item.mood)}
                  className={`min-h-[36px] px-3 py-1 rounded-lg text-xs font-semibold cursor-pointer ${
                    previewMood === item.mood
                      ? 'bg-[#0A5CFF] text-white'
                      : 'bg-white border border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33]'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between text-xs">
                <label htmlFor="ear-audio-preview" className="font-semibold text-[#0B1B33]">
                  Simular volume do microfone
                </label>
                <span className="font-mono text-[#5A6B85] tabular-nums">
                  {Math.round(previewAudio * 100)}%
                </span>
              </div>
              <input
                id="ear-audio-preview"
                type="range"
                min="0"
                max="1"
                step="0.02"
                value={previewAudio}
                onChange={(e) => setPreviewAudio(Number(e.target.value))}
                className="w-full accent-[#0A5CFF] cursor-pointer"
              />
            </div>
          </div>
        </div>
      )}

      {/* ABA 2: IA & Economia */}
      {activeTab === 'ai' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-6 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
                  <KeyRound className="w-5 h-5" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-[#0B1B33]">Chaves de IA</h2>
                  <p className="text-xs text-[#5A6B85]">
                    Cole suas chaves sem precisar abrir arquivos no computador.
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => setShowKeys((v) => !v)}
                className="min-h-[38px] px-3 py-1.5 rounded-xl border border-[#E4EAF3] bg-[#F8FAFF] text-xs font-medium text-[#5A6B85] hover:text-[#0B1B33] inline-flex items-center gap-1.5 cursor-pointer"
              >
                {showKeys ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                {showKeys ? 'Ocultar' : 'Mostrar'}
              </button>
            </div>

            <form onSubmit={handleSaveKeys} className="space-y-3">
              <div>
                <div className="flex items-center justify-between gap-2 mb-1">
                  <label className="text-xs font-semibold text-[#0B1B33]">
                    Google Gemini (Recomendado para visão e ações)
                  </label>
                  <a
                    href="https://aistudio.google.com/apikey"
                    target="_blank"
                    rel="noreferrer"
                    className="text-[11px] font-semibold text-[#0A5CFF] hover:underline shrink-0"
                  >
                    Obter chave grátis
                  </a>
                </div>
                <input
                  type={showKeys ? 'text' : 'password'}
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder={
                    settings?.has_gemini_key
                      ? `Já configurada (${settings.gemini_key_hint || '...'}) — cole para trocar`
                      : 'Cole aqui sua chave AIza...'
                  }
                  autoComplete="off"
                  className="w-full min-h-[44px] px-3.5 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                />
              </div>

              <div>
                <div className="flex items-center justify-between gap-2 mb-1">
                  <label className="text-xs font-semibold text-[#0B1B33]">
                    DeepSeek API (Econômico para textos e código)
                  </label>
                  <a
                    href="https://platform.deepseek.com/api_keys"
                    target="_blank"
                    rel="noreferrer"
                    className="text-[11px] font-semibold text-[#0A5CFF] hover:underline shrink-0"
                  >
                    Abrir painel
                  </a>
                </div>
                <input
                  type={showKeys ? 'text' : 'password'}
                  value={deepseekKey}
                  onChange={(e) => setDeepseekKey(e.target.value)}
                  placeholder={
                    settings?.has_deepseek_key
                      ? `Já configurada (${settings.deepseek_key_hint || '...'}) — cole para trocar`
                      : 'Cole aqui sua chave sk-...'
                  }
                  autoComplete="off"
                  className="w-full min-h-[44px] px-3.5 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-[#0B1B33] mb-1">
                  OpenAI API (Opcional para visão/voz na nuvem)
                </label>
                <input
                  type={showKeys ? 'text' : 'password'}
                  value={openaiKey}
                  onChange={(e) => setOpenaiKey(e.target.value)}
                  placeholder={
                    settings?.has_openai_key
                      ? `Já configurada (${settings.openai_key_hint || '...'}) — cole para trocar`
                      : 'Opcional: cole aqui sua chave sk-...'
                  }
                  autoComplete="off"
                  className="w-full min-h-[44px] px-3.5 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                />
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-1">
                <button
                  type="submit"
                  disabled={savingKeys}
                  className="min-h-[44px] px-5 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white text-xs font-semibold cursor-pointer"
                >
                  {savingKeys ? 'Salvando...' : 'Salvar chaves de IA'}
                </button>
                <span className="text-[11px] text-[#5A6B85]">
                  {settings?.vision_ready
                    ? 'Visão de tela ativa.'
                    : 'Adicione Gemini para cliques e ações por visão.'}
                </span>
              </div>
            </form>

            <div className="pt-3 border-t border-[#E4EAF3] flex items-center justify-between gap-3">
              <div>
                <div className="text-sm font-semibold text-[#0B1B33]">
                  Modo Economia de Tokens
                </div>
                <div className="text-xs text-[#5A6B85]">
                  Prioriza Fast-Path, Skills em cache e modelos locais.
                </div>
              </div>
              <button
                type="button"
                onClick={() =>
                  onUpdateSettings({ token_economy_modo: !settings?.token_economy_modo })
                }
                className={`min-h-[40px] px-3.5 py-1.5 rounded-xl text-xs font-semibold border cursor-pointer shrink-0 ${
                  settings?.token_economy_modo
                    ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                    : 'bg-white border-[#DCE8FF] text-[#0B1B33]'
                }`}
              >
                {settings?.token_economy_modo ? 'Ativado' : 'Desativado'}
              </button>
            </div>
          </div>

          <div className="lg:col-span-6 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="w-4 h-4 text-[#0A5CFF]" />
                <h3 className="text-sm font-bold text-[#0B1B33]">Roteamento Multi-LLM</h3>
              </div>
              <select
                aria-label="Modelo padrão"
                value={settings?.default_model || models?.default_model || 'gemini-flash'}
                onChange={(e) => onUpdateSettings({ default_model: e.target.value })}
                className="min-h-[40px] text-xs font-semibold bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl px-3 py-1.5"
              >
                {(
                  models?.available_choices || [
                    'auto',
                    'gemini-flash',
                    'deepseek-api',
                    'gemma4-local',
                  ]
                ).map((m) => (
                  <option key={m} value={m}>
                    Padrão: {m}
                  </option>
                ))}
              </select>
            </div>

            <div className="divide-y divide-[#E4EAF3] text-xs">
              {[
                ['Google Gemini API', models?.gemini_api || '—'],
                ['DeepSeek API', models?.deepseek_api || '—'],
                ['OpenAI Vision API', models?.openai_api || '—'],
                ['Ollama Local', models?.ollama || '—'],
              ].map(([name, status]) => {
                const online = status === 'configurada' || status === 'online'
                return (
                  <div key={name} className="py-2.5 flex items-center justify-between">
                    <span className="font-medium text-[#0B1B33]">{name}</span>
                    <span
                      className={`font-mono font-semibold ${
                        online ? 'text-[#16A34A]' : 'text-[#5A6B85]'
                      }`}
                    >
                      {status}
                    </span>
                  </div>
                )
              })}
            </div>

            {models?.quotas && Object.keys(models.quotas).length > 0 && (
              <div className="pt-3 border-t border-[#E4EAF3] space-y-1.5">
                <div className="text-[11px] font-bold uppercase tracking-wide text-[#5A6B85]">
                  Cotas e Cooldown (Hoje)
                </div>
                <div className="divide-y divide-[#F1F5F9] text-xs">
                  {Object.values(models.quotas).map((q) => {
                    const statusColor =
                      q.status === 'available'
                        ? 'text-[#16A34A]'
                        : q.status === 'cooldown'
                          ? 'text-[#D97706]'
                          : 'text-[#DC2626]'
                    const statusText =
                      q.status === 'available'
                        ? 'ok'
                        : q.cooldown_remaining_s > 0
                          ? `${q.status} (${Math.ceil(q.cooldown_remaining_s)}s)`
                          : q.status
                    return (
                      <div
                        key={q.model_key}
                        className="py-1.5 flex items-center justify-between gap-2"
                      >
                        <span className="font-mono text-[#0B1B33] truncate">{q.model_key}</span>
                        <span className="flex items-center gap-3 shrink-0 font-mono text-[11px] tabular-nums">
                          <span className="text-[#5A6B85]">{q.tokens_used_today} tok</span>
                          <span className={`font-semibold ${statusColor}`}>{statusText}</span>
                        </span>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ABA 3: Celular & Rede */}
      {activeTab === 'network' && (
        <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="w-9 h-9 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
                <Smartphone className="w-5 h-5" />
              </div>
              <div>
                <h2 className="text-base font-bold text-[#0B1B33]">
                  Acesso pelo Celular &amp; Rede
                </h2>
                <p className="text-xs text-[#5A6B85]">
                  Copie o link pronto para abrir o Climo no mesmo Wi-Fi ou de fora de casa.
                </p>
              </div>
            </div>
            <PWAInstallButton compact showFallbackHint />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => handleNetworkMode('127.0.0.1')}
              className={`min-h-[68px] p-3.5 rounded-xl border text-left transition-colors cursor-pointer ${
                !isWifiMode
                  ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0B1B33]'
                  : 'bg-white border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33]'
              }`}
            >
              <div className="text-xs font-bold">PC ou Tailscale</div>
              <div className="text-[11px] mt-0.5 text-[#5A6B85]">
                Mais seguro para usar fora de casa via Tailscale ou túnel.
              </div>
            </button>

            <button
              type="button"
              onClick={() => handleNetworkMode('0.0.0.0')}
              className={`min-h-[68px] p-3.5 rounded-xl border text-left transition-colors cursor-pointer ${
                isWifiMode
                  ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0B1B33]'
                  : 'bg-white border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33]'
              }`}
            >
              <div className="text-xs font-bold">Wi-Fi de casa/escritório</div>
              <div className="text-[11px] mt-0.5 text-[#5A6B85]">
                Abre direto no celular conectado ao mesmo roteador.
              </div>
            </button>
          </div>

          {settings?.restart_required && (
            <div className="p-3 rounded-xl bg-[#FFF7E6] border border-[#FCD34D] text-xs text-[#78350F]">
              Modo de rede atualizado. Feche e abra o Climo no Windows uma vez para aplicar a nova porta de rede.
            </div>
          )}

          <div className="p-4 rounded-xl bg-[#F8FAFF] border border-[#DCE8FF] space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Globe className="w-4 h-4 text-[#0A5CFF]" />
                <div>
                  <div className="text-xs font-bold text-[#0B1B33]">
                    Acesso fora de casa (outro Wi-Fi / 4G / 5G)
                  </div>
                  <div className="text-[11px] text-[#5A6B85]">
                    {tunnelActive
                      ? 'Túnel HTTPS público ativo — funciona em qualquer rede.'
                      : 'Ative um túnel HTTPS gratuito (Cloudflare) sem abrir portas no roteador.'}
                  </div>
                </div>
              </div>
              <button
                type="button"
                disabled={tunnelBusy}
                onClick={() => handleToggleTunnel(!tunnelActive)}
                className={`min-h-[38px] px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer disabled:opacity-60 ${
                  tunnelActive
                    ? 'bg-white border border-[#FECACA] text-[#DC2626] hover:bg-[#FEF2F2]'
                    : 'bg-[#0A5CFF] text-white hover:bg-[#0047E0]'
                }`}
              >
                {tunnelBusy
                  ? tunnelActive
                    ? 'Desativando...'
                    : 'Criando túnel...'
                  : tunnelActive
                    ? 'Desativar túnel'
                    : 'Ativar túnel HTTPS'}
              </button>
            </div>
            {settings?.tunnel?.error && (
              <div className="text-[11px] text-[#DC2626]">{settings.tunnel.error}</div>
            )}
            {!tunnelActive && (
              <div className="text-[11px] text-[#5A6B85]">
                Aviso: o link <code className="font-mono">127.0.0.1</code> abaixo só abre neste PC — nunca use ele no celular.
              </div>
            )}
          </div>

          <div className="space-y-2">
            <div className="text-xs font-semibold text-[#0B1B33]">
              Links prontos para abrir (já incluem seu código de acesso):
            </div>
            {(settings?.pairing_urls || []).map((item) => {
              const copied = copiedUrl === item.url
              const isInternet = item.scope === 'internet' || item.scope === 'tailscale'
              const isLocal = item.scope === 'local'
              return (
                <div
                  key={item.url}
                  className={`flex items-center justify-between gap-2 p-2.5 rounded-xl border ${
                    isInternet
                      ? 'bg-[#ECFDF5] border-[#A7F3D0]'
                      : isLocal
                        ? 'bg-[#F8FAFC] border-[#E2E8F0]'
                        : 'bg-[#F8FAFF] border-[#DCE8FF]'
                  }`}
                >
                  <div className="min-w-0">
                    <div
                      className={`text-[11px] font-semibold ${
                        isInternet ? 'text-[#065F46]' : 'text-[#0B1B33]'
                      }`}
                    >
                      {item.label}
                    </div>
                    <div className="font-mono text-[11px] text-[#5A6B85] truncate">{item.url}</div>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleCopyUrl(item.url)}
                    className="min-h-[40px] px-3 py-1.5 rounded-lg bg-white border border-[#DCE8FF] hover:bg-[#EEF4FF] text-xs font-semibold text-[#0A5CFF] inline-flex items-center gap-1.5 shrink-0 cursor-pointer"
                  >
                    {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copied ? 'Copiado!' : 'Copiar link'}
                  </button>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* ABA 4: Segurança & Skills */}
      {activeTab === 'security' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-4">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
                  <Shield className="w-5 h-5" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-[#0B1B33]">
                    Modo de Execução &amp; Failsafe
                  </h2>
                  <p className="text-xs text-[#5A6B85]">
                    Alterne entre confinamento estrito ou operação autônoma local.
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <button
                  type="button"
                  onClick={() => onUpdateSettings({ seguranca_restrita: true })}
                  className={`min-h-[68px] p-3.5 rounded-xl border text-left transition-colors cursor-pointer ${
                    restrito
                      ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0B1B33]'
                      : 'bg-white border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33]'
                  }`}
                >
                  <div className="text-sm font-bold">Restrito</div>
                  <div className="text-xs mt-0.5 text-[#5A6B85]">
                    Allowlists de domínios, contatos e workspace confinado.
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => onUpdateSettings({ seguranca_restrita: false })}
                  className={`min-h-[68px] p-3.5 rounded-xl border text-left transition-colors cursor-pointer ${
                    !restrito
                      ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0B1B33]'
                      : 'bg-white border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33]'
                  }`}
                >
                  <div className="text-sm font-bold">Autônomo</div>
                  <div className="text-xs mt-0.5 text-[#5A6B85]">
                    Acesso irrestrito ao sistema local para tarefas pessoais.
                  </div>
                </button>
              </div>

              <div className="pt-3 border-t border-[#E4EAF3]">
                <div className="text-xs font-semibold uppercase tracking-wider text-[#DC2626] mb-2">
                  Failsafe de Emergência
                </div>
                {runningTasks.length === 0 ? (
                  <div className="text-xs text-[#5A6B85]">
                    Nenhuma tarefa em execução no momento.
                  </div>
                ) : (
                  <div className="space-y-2">
                    {runningTasks.map((t) => (
                      <div
                        key={t.id}
                        className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-[#FEF2F2] border border-[#FECACA]"
                      >
                        <span className="font-mono text-xs text-[#991B1B] truncate">
                          {t.id} ({t.engine || t.tipo})
                        </span>
                        <button
                          type="button"
                          onClick={() => onCancelTask(t.id)}
                          className="min-h-[38px] px-3 py-1 rounded-lg bg-[#DC2626] hover:bg-[#B91C1C] text-white text-xs font-semibold inline-flex items-center gap-1 shrink-0 cursor-pointer"
                        >
                          <Square className="w-3 h-3 fill-current" />
                          Parar Agora
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-4">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <div
                    className={`w-9 h-9 rounded-xl border flex items-center justify-center shrink-0 ${
                      shield?.ativo
                        ? 'bg-[#FEF2F2] border-[#FECACA] text-[#DC2626]'
                        : 'bg-[#F0FDF4] border-[#BBF7D0] text-[#16A34A]'
                    }`}
                  >
                    {shield?.ativo ? (
                      <ShieldAlert className="w-5 h-5" />
                    ) : (
                      <Unlock className="w-5 h-5" />
                    )}
                  </div>
                  <div>
                    <h2 className="text-base font-bold text-[#0B1B33]">Screen Shield Lógico</h2>
                    <p className="text-xs text-[#5A6B85]">
                      Bloqueio reversível remotamente sem travar na barreira Winlogon.
                    </p>
                  </div>
                </div>
                <span
                  className={`font-mono text-xs font-bold ${
                    shield?.ativo ? 'text-[#DC2626]' : 'text-[#16A34A]'
                  }`}
                >
                  {shield?.ativo ? 'BLOQUEADO' : 'LIBERADO'}
                </span>
              </div>

              {shield?.ativo && shield.motivo && (
                <div className="p-3 rounded-xl bg-[#FEF2F2] border border-[#FECACA] text-xs text-[#991B1B]">
                  Motivo: {shield.motivo}
                </div>
              )}

              <form onSubmit={handleUnlock} className="space-y-3">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-xs font-medium text-[#5A6B85] mb-1">
                      PIN (opcional)
                    </label>
                    <input
                      type="password"
                      value={pinInput}
                      onChange={(e) => setPinInput(e.target.value)}
                      placeholder="PIN para bloquear/desbloquear"
                      className="w-full min-h-[42px] px-3 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl focus:outline-none focus:border-[#0A5CFF]"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#5A6B85] mb-1">
                      Motivo ao bloquear
                    </label>
                    <input
                      type="text"
                      value={lockReason}
                      onChange={(e) => setLockReason(e.target.value)}
                      className="w-full min-h-[42px] px-3 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl focus:outline-none focus:border-[#0A5CFF]"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  <button
                    type="submit"
                    className="min-h-[42px] px-4 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Unlock className="w-3.5 h-3.5" />
                    Desbloquear Screen Shield
                  </button>
                  <button
                    type="button"
                    onClick={handleLock}
                    className="min-h-[42px] px-4 py-2 rounded-xl bg-white border border-[#DCE8FF] hover:bg-[#EEF4FF] text-[#0B1B33] text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
                  >
                    <Lock className="w-3.5 h-3.5" />
                    Ativar Bloqueio Lógico
                  </button>
                </div>
                {shieldFeedback && (
                  <div className="text-xs text-[#0047E0] font-medium">{shieldFeedback}</div>
                )}
              </form>

              <div className="pt-3 border-t border-[#E4EAF3] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-start gap-2 text-xs text-[#5A6B85]">
                  <Globe className="w-4 h-4 text-[#0A5CFF] shrink-0 mt-0.5" />
                  <div>
                    <div className="font-semibold text-[#0B1B33] font-mono tabular-nums">
                      Escuta ativa ({settings?.host || '127.0.0.1'}:{settings?.port || 8787})
                    </div>
                    <div>
                      Protegido por código exclusivo e bloqueio automático contra tentativas inválidas.
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onDisconnect}
                  className="min-h-[40px] px-3.5 py-1.5 rounded-xl border border-[#E4EAF3] text-xs font-medium text-[#5A6B85] hover:text-[#DC2626] hover:border-[#FECACA] inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  Desconectar sessão
                </button>
              </div>
            </div>
          </div>

          <div className="bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-3">
            <div className="flex items-center gap-2">
              <Zap className="w-4 h-4 text-[#0A5CFF]" />
              <h3 className="text-sm font-bold text-[#0B1B33]">
                Skills Verificadas em Cache ({skills.length})
              </h3>
            </div>

            {skills.length === 0 ? (
              <div className="text-xs text-[#5A6B85] py-6 text-center">
                Nenhuma skill gravada ainda. Fluxos concluídos viram playbooks zero-token automaticamente.
              </div>
            ) : (
              <div className="divide-y divide-[#E4EAF3] max-h-60 overflow-y-auto text-xs">
                {skills.map((s) => (
                  <div
                    key={s.slug}
                    className="py-2.5 flex items-center justify-between gap-3 cv-auto"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold text-[#0B1B33] truncate">{s.nome}</div>
                      <div className="font-mono text-[11px] text-[#5A6B85] truncate">
                        {s.padrao_instrucao}
                      </div>
                    </div>
                    <div className="font-mono text-right shrink-0 tabular-nums">
                      <div className="text-[#16A34A] font-semibold">
                        {Math.round((s.taxa_sucesso || 0) * 100)}%
                      </div>
                      <div className="text-[11px] text-[#5A6B85]">{s.sucessos}x ok</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* ABA 5: Contas, Sessões & Repositórios GitHub */}
      {activeTab === 'accounts' && (
        <ConnectedAccountsView
          token={token}
          demoMode={demoMode}
          user={user}
          authMethod={authMethod}
          onUserChange={(next) => onUserChange?.(next)}
          onRefreshAuth={onRefreshAuth}
          onLogout={async () => {
            if (onLogout) {
              await onLogout()
            } else {
              onDisconnect()
            }
          }}
        />
      )}
    </div>
  )
}
