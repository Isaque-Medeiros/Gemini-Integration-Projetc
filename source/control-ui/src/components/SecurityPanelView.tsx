import { useState, type FormEvent } from 'react'
import {
  Cpu,
  Globe,
  Lock,
  LogOut,
  Shield,
  ShieldAlert,
  Square,
  Unlock,
  Zap,
} from 'lucide-react'
import type {
  ClimoTask,
  ControlSettings,
  ModelsStatus,
  ShieldState,
  SkillItem,
} from '../types'

interface SecurityPanelViewProps {
  settings: ControlSettings | null
  shield: ShieldState | null
  models: ModelsStatus | null
  skills: SkillItem[]
  runningTasks: ClimoTask[]
  onUpdateSettings: (patch: Partial<ControlSettings>) => Promise<void>
  onUnlockShield: (pin: string) => Promise<string>
  onLockShield: (pin: string, motivo: string) => Promise<void>
  onCancelTask: (id: string) => Promise<void>
  onDisconnect: () => void
}

export function SecurityPanelView({
  settings,
  shield,
  models,
  skills,
  runningTasks,
  onUpdateSettings,
  onUnlockShield,
  onLockShield,
  onCancelTask,
  onDisconnect,
}: SecurityPanelViewProps) {
  const [pinInput, setPinInput] = useState('')
  const [lockReason, setLockReason] = useState('Bloqueio remoto pela Central')
  const [shieldFeedback, setShieldFeedback] = useState('')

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

  const restrito = Boolean(settings?.seguranca_restrita)

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Modo de operação e Failsafe */}
        <div className="bg-white border border-[#E4EAF3] rounded-2xl p-5 space-y-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="w-9 h-9 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF]">
                <Shield className="w-5 h-5" />
              </div>
              <div>
                <h2 className="text-base font-bold text-[#0B1B33]">
                  Modo de Execução & Failsafe
                </h2>
                <p className="text-xs text-[#5A6B85]">
                  Alterne entre confinamento estrito ou operação autônoma local.
                </p>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <button
              type="button"
              onClick={() => onUpdateSettings({ seguranca_restrita: true })}
              className={`p-3 rounded-xl border text-left transition-colors cursor-pointer ${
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
              className={`p-3 rounded-xl border text-left transition-colors cursor-pointer ${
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
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold border cursor-pointer ${
                settings?.token_economy_modo
                  ? 'bg-[#0A5CFF] border-[#0A5CFF] text-white'
                  : 'bg-white border-[#DCE8FF] text-[#0B1B33]'
              }`}
            >
              {settings?.token_economy_modo ? 'Ativado' : 'Desativado'}
            </button>
          </div>

          {/* Botão de emergência / Failsafe */}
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
                      className="px-2.5 py-1 rounded-lg bg-[#DC2626] hover:bg-[#B91C1C] text-white text-xs font-semibold inline-flex items-center gap-1 shrink-0 cursor-pointer"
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

        {/* Screen Shield Lógico */}
        <div className="bg-white border border-[#E4EAF3] rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div
                className={`w-9 h-9 rounded-xl border flex items-center justify-center ${
                  shield?.ativo
                    ? 'bg-[#FEF2F2] border-[#FECACA] text-[#DC2626]'
                    : 'bg-[#F0FDF4] border-[#BBF7D0] text-[#16A34A]'
                }`}
              >
                {shield?.ativo ? <ShieldAlert className="w-5 h-5" /> : <Unlock className="w-5 h-5" />}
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
                  className="w-full px-3 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-lg focus:outline-none focus:border-[#0A5CFF]"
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
                  className="w-full px-3 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-lg focus:outline-none focus:border-[#0A5CFF]"
                />
              </div>
            </div>

            <div className="flex flex-wrap gap-2">
              <button
                type="submit"
                className="px-3.5 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
              >
                <Unlock className="w-3.5 h-3.5" />
                Desbloquear Screen Shield
              </button>
              <button
                type="button"
                onClick={handleLock}
                className="px-3.5 py-2 rounded-xl bg-white border border-[#DCE8FF] hover:bg-[#EEF4FF] text-[#0B1B33] text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
              >
                <Lock className="w-3.5 h-3.5" />
                Ativar Bloqueio Lógico
              </button>
            </div>
            {shieldFeedback && (
              <div className="text-xs text-[#0047E0] font-medium">{shieldFeedback}</div>
            )}
          </form>

          {/* Conexão remota LAN / Tailscale */}
          <div className="pt-3 border-t border-[#E4EAF3] flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-2 text-xs text-[#5A6B85]">
              <Globe className="w-4 h-4 text-[#0A5CFF] shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold text-[#0B1B33]">
                  Acesso Remoto ({settings?.host || '127.0.0.1'}:{settings?.port || 8787})
                </div>
                <div>
                  Exponha apenas via Tailscale ou Cloudflare Tunnel autenticado por Bearer Token.
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={onDisconnect}
              className="px-3 py-1.5 rounded-lg border border-[#E4EAF3] text-xs font-medium text-[#5A6B85] hover:text-[#DC2626] hover:border-[#FECACA] inline-flex items-center gap-1.5 cursor-pointer"
            >
              <LogOut className="w-3.5 h-3.5" />
              Desconectar sessão
            </button>
          </div>
        </div>
      </div>

      {/* Modelos de IA e Skills em cache */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white border border-[#E4EAF3] rounded-2xl p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Cpu className="w-4 h-4 text-[#0A5CFF]" />
              <h3 className="text-sm font-bold text-[#0B1B33]">
                Roteamento Multi-LLM (Troca Rápida)
              </h3>
            </div>
            <select
              value={settings?.default_model || models?.default_model || 'deepseek-api'}
              onChange={(e) => onUpdateSettings({ default_model: e.target.value })}
              className="text-xs font-medium bg-[#F8FAFF] border border-[#DCE8FF] rounded-lg px-2.5 py-1.5"
            >
              {(models?.available_choices || ['auto', 'deepseek-api', 'gemini-flash', 'gemma4-local']).map(
                (m) => (
                  <option key={m} value={m}>
                    Padrão: {m}
                  </option>
                ),
              )}
            </select>
          </div>

          <div className="divide-y divide-[#E4EAF3] text-xs">
            {[
              ['DeepSeek API', models?.deepseek_api || '—'],
              ['Google Gemini API', models?.gemini_api || '—'],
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
        </div>

        <div className="bg-white border border-[#E4EAF3] rounded-2xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Zap className="w-4 h-4 text-[#0A5CFF]" />
              <h3 className="text-sm font-bold text-[#0B1B33]">
                Skills Verificadas em Cache ({skills.length})
              </h3>
            </div>
          </div>

          {skills.length === 0 ? (
            <div className="text-xs text-[#5A6B85] py-6 text-center">
              Nenhuma skill gravada ainda. Fluxos concluídos pelo Desktop Jarvis viram playbooks zero-token automaticamente.
            </div>
          ) : (
            <div className="divide-y divide-[#E4EAF3] max-h-60 overflow-y-auto text-xs">
              {skills.map((s) => (
                <div key={s.slug} className="py-2.5 flex items-center justify-between gap-3">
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
    </div>
  )
}
