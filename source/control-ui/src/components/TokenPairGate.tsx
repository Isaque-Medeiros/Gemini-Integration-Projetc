import { useEffect, useState, type FormEvent } from 'react'
import { Eye, EyeOff, Globe, KeyRound, ShieldCheck } from 'lucide-react'
import { controlApi, getSavedServerUrl, saveServerUrl } from '../api'
import { ClimoMascot } from './ClimoMascot'
import { PWAInstallButton } from './PWAInstallButton'

interface TokenPairGateProps {
  onConnect: (token: string) => Promise<void>
  onEnterDemo?: () => void
  error: string
  connecting: boolean
}

export function TokenPairGate({ onConnect, onEnterDemo, error, connecting }: TokenPairGateProps) {
  const [token, setToken] = useState('')
  const [serverUrl, setServerUrl] = useState(() => getSavedServerUrl())
  const [showServerField, setShowServerField] = useState(() => Boolean(getSavedServerUrl()))
  const [showToken, setShowToken] = useState(false)
  const [localBackendOk, setLocalBackendOk] = useState<boolean | null>(null)

  useEffect(() => {
    let active = true
    controlApi
      .health()
      .then((res) => {
        if (active && res && res.status === 'ok') setLocalBackendOk(true)
        else if (active) setLocalBackendOk(false)
      })
      .catch(() => {
        if (active) {
          setLocalBackendOk(false)
          setShowServerField(true)
        }
      })
    return () => {
      active = false
    }
  }, [])

  const handleTokenOrLinkChange = (val: string) => {
    const trimmed = val.trim()
    if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) {
      try {
        const parsed = new URL(trimmed)
        const extractedTok = parsed.searchParams.get('token')
        const hostBase = `${parsed.protocol}//${parsed.host}`
        if (hostBase !== window.location.origin) {
          setServerUrl(hostBase)
          setShowServerField(true)
        }
        if (extractedTok) {
          setToken(extractedTok)
          return
        }
      } catch {
        // fallback literal input
      }
    }
    setToken(val)
  }

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token.trim() || connecting) return
    if (showServerField && serverUrl.trim()) {
      saveServerUrl(serverUrl.trim())
    } else if (!showServerField && localBackendOk) {
      saveServerUrl('')
    }
    await onConnect(token.trim())
  }

  const mood = connecting ? 'thinking' : error ? 'alert' : token.trim() ? 'happy' : 'idle'

  return (
    <div className="min-h-screen bg-[#F4F7FC] flex items-center justify-center p-4 sm:p-6">
      <div className="w-full max-w-md bg-white border border-[#E4EAF3] rounded-3xl p-6 sm:p-8 shadow-sm space-y-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3.5">
            <ClimoMascot
              mood={mood}
              size="lg"
              label="Mascote Climo animado"
            />
            <div>
              <h1 className="text-xl font-bold text-[#0B1B33] leading-tight">
                Climo Mobile
              </h1>
              <p className="text-xs sm:text-sm text-[#5A6B85] mt-0.5">
                Seu agente vivo no PC e no celular
              </p>
            </div>
          </div>
          <PWAInstallButton compact showFallbackHint />
        </div>

        <p className="text-sm text-[#5A6B85] leading-relaxed">
          Cole o <strong className="text-[#0B1B33]">link pronto</strong> ou o{' '}
          <strong className="text-[#0B1B33]">código de acesso</strong> copiado na
          bandeja do Climo no seu Windows.
        </p>

        <form onSubmit={handleSubmit} className="space-y-4">
          {showServerField && (
            <div>
              <label
                htmlFor="control-server-url"
                className="block text-xs font-semibold text-[#5A6B85] mb-1.5"
              >
                Endereço do seu computador Windows
              </label>
              <div className="relative flex items-center">
                <Globe className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
                <input
                  id="control-server-url"
                  type="url"
                  value={serverUrl}
                  onChange={(e) => setServerUrl(e.target.value)}
                  placeholder="Ex: http://192.168.1.25:8787 ou https://pc.ts.net"
                  autoComplete="off"
                  className="w-full min-h-[46px] pl-10 pr-3 py-2.5 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
                />
              </div>
              {localBackendOk === false && (
                <p className="mt-1.5 text-[11px] text-[#5A6B85]">
                  Você abriu pelo site: informe o endereço Wi-Fi ou Tailscale do PC onde o Climo está instalado.
                </p>
              )}
            </div>
          )}

          <div>
            <div className="flex items-center justify-between gap-2 mb-1.5">
              <label
                htmlFor="control-token"
                className="block text-xs font-semibold text-[#5A6B85]"
              >
                Código de acesso ou link completo
              </label>
              {!showServerField && (
                <button
                  type="button"
                  onClick={() => setShowServerField(true)}
                  className="text-[11px] font-semibold text-[#0A5CFF] hover:underline cursor-pointer"
                >
                  Informar IP do PC
                </button>
              )}
            </div>
            <div className="relative flex items-center">
              <KeyRound className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
              <input
                id="control-token"
                type={showToken ? 'text' : 'password'}
                value={token}
                onChange={(e) => handleTokenOrLinkChange(e.target.value)}
                placeholder="Cole o link http://.../?token=... ou o código"
                autoComplete="off"
                required
                className="w-full min-h-[46px] pl-10 pr-12 py-2.5 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
              />
              <button
                type="button"
                onClick={() => setShowToken((v) => !v)}
                aria-label={showToken ? 'Ocultar código' : 'Mostrar código'}
                className="absolute right-1 min-w-[40px] min-h-[40px] flex items-center justify-center text-[#5A6B85] hover:text-[#0B1B33] cursor-pointer"
              >
                {showToken ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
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
            className="w-full min-h-[48px] py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
          >
            <ShieldCheck className="w-4 h-4" />
            {connecting ? 'Conectando ao PC...' : 'Entrar no Climo'}
          </button>

          {onEnterDemo && (
            <button
              type="button"
              onClick={onEnterDemo}
              className="w-full min-h-[44px] py-2 px-4 bg-[#F8FAFF] hover:bg-[#EEF4FF] border border-[#DCE8FF] text-[#0A5CFF] font-semibold text-xs sm:text-sm rounded-xl transition-colors cursor-pointer"
            >
              Ver Preview das Telas (sem conectar PC agora)
            </button>
          )}
        </form>

        <div className="pt-4 border-t border-[#E4EAF3] text-xs text-[#5A6B85] leading-relaxed">
          <strong className="text-[#0B1B33]">Dica:</strong> toque em{' '}
          <strong className="text-[#0B1B33]">Instalar App</strong> acima para fixar o
          Climo com ícone na tela inicial do seu celular Android ou iPhone.
        </div>
      </div>
    </div>
  )
}
