import { useState, type FormEvent } from 'react'
import { KeyRound, ShieldCheck } from 'lucide-react'

interface TokenPairGateProps {
  onConnect: (token: string) => Promise<void>
  error: string
  connecting: boolean
}

export function TokenPairGate({ onConnect, error, connecting }: TokenPairGateProps) {
  const [token, setToken] = useState('')

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token.trim() || connecting) return
    await onConnect(token.trim())
  }

  return (
    <div className="min-h-screen bg-[#EEF4FF] flex items-center justify-center p-6">
      <div className="w-full max-w-md bg-white border border-[#E4EAF3] rounded-2xl p-8">
        <div className="flex items-center gap-3 mb-6">
          <img src="/logo-mark.svg" alt="Climo" className="w-10 h-10 shrink-0" />
          <div>
            <h1 className="text-xl font-bold text-[#0B1B33] leading-tight">
              Climo Control Plane
            </h1>
            <p className="text-sm text-[#5A6B85]">
              Central de Controle Local e Remota
            </p>
          </div>
        </div>

        <p className="text-sm text-[#5A6B85] mb-6 leading-relaxed">
          Informe o token <code className="font-mono text-[#0B1B33] bg-[#EEF4FF] px-1.5 py-0.5 rounded">INBOX_TOKEN</code> configurado no seu computador para autenticar esta sessão via Bearer Token e WebSocket seguro.
        </p>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="control-token"
              className="block text-xs font-semibold uppercase tracking-wider text-[#5A6B85] mb-1.5"
            >
              Token de acesso
            </label>
            <div className="relative">
              <KeyRound className="w-4 h-4 text-[#5A6B85] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                id="control-token"
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="Cole o INBOX_TOKEN do .env"
                autoComplete="off"
                required
                className="w-full pl-10 pr-3.5 py-2.5 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
              />
            </div>
          </div>

          {error && (
            <div className="text-sm text-[#DC2626] bg-[#FEF2F2] border border-[#FECACA] rounded-xl px-3.5 py-2.5">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={connecting || !token.trim()}
            className="w-full py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
          >
            <ShieldCheck className="w-4 h-4" />
            {connecting ? 'Validando sessão...' : 'Conectar à Central'}
          </button>
        </form>

        <div className="mt-6 pt-5 border-t border-[#E4EAF3] text-xs text-[#5A6B85]">
          Dica: para acesso pelo celular fora da rede local, conecte via Tailscale ou Cloudflare Tunnel apontando para a porta configurada.
        </div>
      </div>
    </div>
  )
}
