import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactElement } from 'react'
import {
  ArrowLeft,
  CheckCircle2,
  Eye,
  EyeOff,
  Globe,
  KeyRound,
  Lock,
  Mail,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import {
  ApiError,
  controlApi,
  getSavedServerUrl,
  saveServerUrl,
} from '../api'
import type {
  AuthProviderName,
  AuthProvidersStatus,
  AuthUser,
} from '../types'
import { ClimoMascot } from './ClimoMascot'
import { PWAInstallButton } from './PWAInstallButton'

type AuthTab = 'oauth' | 'email' | 'token'
type EmailSubMode = 'code' | 'password'

interface AuthGateViewProps {
  onConnectToken: (token: string) => Promise<void>
  onAuthenticated: (user?: AuthUser | null) => Promise<void>
  onEnterDemo?: () => void
  error: string
  connecting: boolean
}

function GoogleIcon() {
  return (
    <svg className="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
      <path
        fill="#4285F4"
        d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47a5.54 5.54 0 0 1-2.4 3.63v3h3.86c2.26-2.09 3.56-5.17 3.56-8.87Z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09A12 12 0 0 0 12 24Z"
      />
      <path
        fill="#FBBC05"
        d="M5.27 14.29a7.18 7.18 0 0 1 0-4.58V6.62H1.29a12 12 0 0 0 0 10.76l3.98-3.09Z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96Z"
      />
    </svg>
  )
}

function MicrosoftIcon() {
  return (
    <svg className="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
      <rect x="2" y="2" width="9.5" height="9.5" fill="#F25022" />
      <rect x="12.5" y="2" width="9.5" height="9.5" fill="#7FBA00" />
      <rect x="2" y="12.5" width="9.5" height="9.5" fill="#00A4EF" />
      <rect x="12.5" y="12.5" width="9.5" height="9.5" fill="#FFB900" />
    </svg>
  )
}

function GitHubIcon() {
  return (
    <svg className="w-4 h-4 shrink-0 fill-current" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 .5a12 12 0 0 0-3.79 23.39c.6.11.82-.26.82-.58v-2.04c-3.34.73-4.04-1.61-4.04-1.61-.55-1.39-1.34-1.76-1.34-1.76-1.09-.75.08-.73.08-.73 1.2.09 1.84 1.24 1.84 1.24 1.07 1.83 2.81 1.3 3.5 1 .1-.78.42-1.31.76-1.61-2.67-.3-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.13-.3-.54-1.52.12-3.17 0 0 1.01-.32 3.3 1.23a11.5 11.5 0 0 1 6 0c2.29-1.55 3.3-1.23 3.3-1.23.66 1.65.25 2.87.12 3.17.77.84 1.24 1.91 1.24 3.22 0 4.61-2.81 5.62-5.49 5.92.43.37.81 1.1.81 2.22v3.29c0 .32.22.7.82.58A12 12 0 0 0 12 .5Z" />
    </svg>
  )
}

const PROVIDER_BUTTONS: Array<{
  key: AuthProviderName
  label: string
  subtitle: string
  icon: () => ReactElement
}> = [
  {
    key: 'google',
    label: 'Continuar com Google / Gmail',
    subtitle: 'Login rápido com verificação automática',
    icon: GoogleIcon,
  },
  {
    key: 'microsoft',
    label: 'Continuar com Microsoft',
    subtitle: 'Conta Outlook, Hotmail ou corporativa',
    icon: MicrosoftIcon,
  },
  {
    key: 'github',
    label: 'Continuar com GitHub',
    subtitle: 'Acesso e vínculo direto com seus repositórios',
    icon: GitHubIcon,
  },
]

export function AuthGateView({
  onConnectToken,
  onAuthenticated,
  onEnterDemo,
  error,
  connecting,
}: AuthGateViewProps) {
  const [tab, setTab] = useState<AuthTab>('oauth')
  const [providersStatus, setProvidersStatus] = useState<AuthProvidersStatus | null>(null)
  const [localBackendOk, setLocalBackendOk] = useState<boolean | null>(null)
  const [localError, setLocalError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [oauthBusyProvider, setOauthBusyProvider] = useState<AuthProviderName | ''>('')

  // Estado E-mail / Gmail (código 6 dígitos + senha opcional)
  const [emailSubMode, setEmailSubMode] = useState<EmailSubMode>('code')
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [awaitingCode, setAwaitingCode] = useState(false)
  const [otpCode, setOtpCode] = useState('')
  const [resendIn, setResendIn] = useState(0)

  // Estado Token do PC (retrocompatível)
  const [token, setToken] = useState('')
  const [serverUrl, setServerUrl] = useState(() => getSavedServerUrl())
  const [showServerField, setShowServerField] = useState(() => Boolean(getSavedServerUrl()))
  const [showToken, setShowToken] = useState(false)

  const popupRef = useRef<Window | null>(null)
  const pollRef = useRef<number | null>(null)

  const clearPopupPolling = useCallback(() => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current)
      pollRef.current = null
    }
    popupRef.current = null
  }, [])

  const loadStatus = useCallback(async () => {
    try {
      const res = await controlApi.health()
      if (res && res.status === 'ok') {
        setLocalBackendOk(true)
      } else {
        setLocalBackendOk(false)
      }
    } catch {
      setLocalBackendOk(false)
      setShowServerField(true)
    }
    try {
      const p = await controlApi.authProviders()
      setProvidersStatus(p)
    } catch {
      // Backend externo pode não estar conectado ainda
    }
  }, [])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  useEffect(() => {
    if (resendIn <= 0) return
    const timer = window.setInterval(() => {
      setResendIn((prev) => (prev > 1 ? prev - 1 : 0))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [resendIn])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data = event.data
      if (!data || typeof data !== 'object') return
      if (data.type === 'OAUTH_AUTH_SUCCESS') {
        clearPopupPolling()
        setOauthBusyProvider('')
        setLocalError('')
        setNotice('Login concluído! Carregando sua central Climo...')
        void onAuthenticated()
      } else if (data.type === 'OAUTH_AUTH_ERROR') {
        clearPopupPolling()
        setOauthBusyProvider('')
        setNotice('')
        setLocalError(String(data.error || 'Não foi possível concluir o login social.'))
      }
    }
    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener('message', onMessage)
      clearPopupPolling()
    }
  }, [clearPopupPolling, onAuthenticated])

  const handleStartOAuth = async (provider: AuthProviderName) => {
    setLocalError('')
    setNotice('')
    setOauthBusyProvider(provider)
    try {
      const res = await controlApi.authStartOAuth(provider)
      const width = 520
      const height = 660
      const left = Math.max(0, window.screenX + (window.outerWidth - width) / 2)
      const top = Math.max(0, window.screenY + (window.outerHeight - height) / 2)
      const popup = window.open(
        res.url,
        `climo_oauth_${provider}`,
        `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`,
      )
      if (!popup) {
        setOauthBusyProvider('')
        setLocalError('O navegador bloqueou o popup de login. Permita popups para este site e tente novamente.')
        return
      }
      popupRef.current = popup
      clearPopupPolling()
      popupRef.current = popup
      pollRef.current = window.setInterval(() => {
        if (!popupRef.current || popupRef.current.closed) {
          clearPopupPolling()
          setOauthBusyProvider('')
        }
      }, 600)
    } catch (err) {
      setOauthBusyProvider('')
      setLocalError(
        err instanceof Error ? err.message : 'Não foi possível iniciar o login com este provedor.',
      )
    }
  }

  const handleRequestCode = async (e: FormEvent) => {
    e.preventDefault()
    if (!email.trim() || busy) return
    setBusy(true)
    setLocalError('')
    setNotice('')
    try {
      const res = await controlApi.authRegisterEmail({
        email: email.trim(),
        name: name.trim() || undefined,
        password: password || undefined,
      })
      setAwaitingCode(true)
      setResendIn(res.resend_cooldown_s || 60)
      setNotice(res.message || 'Enviamos um código de 6 dígitos para o seu e-mail.')
    } catch (err) {
      if (err instanceof ApiError && err.status === 503) {
        setLocalError(err.message)
      } else {
        setLocalError(err instanceof Error ? err.message : 'Não foi possível enviar o código.')
      }
    } finally {
      setBusy(false)
    }
  }

  const handleResendCode = async () => {
    if (!email.trim() || resendIn > 0 || busy) return
    setBusy(true)
    setLocalError('')
    setNotice('')
    try {
      const res = await controlApi.authResendCode(email.trim())
      setResendIn(res.resend_cooldown_s || 60)
      setNotice(res.message || 'Novo código enviado!')
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'Erro ao reenviar código.')
    } finally {
      setBusy(false)
    }
  }

  const handleVerifyCode = async (e: FormEvent) => {
    e.preventDefault()
    const cleanCode = otpCode.replace(/\D/g, '').slice(0, 6)
    if (cleanCode.length !== 6 || busy) {
      setLocalError('Digite os 6 dígitos enviados ao seu e-mail.')
      return
    }
    setBusy(true)
    setLocalError('')
    setNotice('')
    try {
      const res = await controlApi.authVerifyEmail(email.trim(), cleanCode)
      await onAuthenticated(res.user)
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'Código inválido ou expirado.')
    } finally {
      setBusy(false)
    }
  }

  const handlePasswordLogin = async (e: FormEvent) => {
    e.preventDefault()
    if (!email.trim() || !password || busy) return
    setBusy(true)
    setLocalError('')
    setNotice('')
    try {
      const res = await controlApi.authLoginPassword(email.trim(), password)
      await onAuthenticated(res.user)
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'E-mail ou senha inválidos.')
    } finally {
      setBusy(false)
    }
  }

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
        // fallback literal
      }
    }
    setToken(val)
  }

  const handleTokenSubmit = async (e: FormEvent) => {
    e.preventDefault()
    if (!token.trim() || connecting) return
    if (showServerField && serverUrl.trim()) {
      saveServerUrl(serverUrl.trim())
    } else if (!showServerField && localBackendOk) {
      saveServerUrl('')
    }
    await onConnectToken(token.trim())
  }

  const combinedError = localError || error
  const isBusy = busy || connecting || Boolean(oauthBusyProvider)
  const mood = isBusy
    ? 'thinking'
    : combinedError
      ? 'alert'
      : awaitingCode || email.trim() || token.trim()
        ? 'happy'
        : 'idle'

  return (
    <div className="min-h-screen bg-[#F4F7FC] flex items-center justify-center p-4 sm:p-6">
      <div className="w-full max-w-md bg-white border border-[#E4EAF3] rounded-3xl p-5 sm:p-7 shadow-sm space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <ClimoMascot mood={mood} size="md" label="Mascote Climo animado" />
            <div className="min-w-0">
              <h1 className="text-xl font-bold text-[#0B1B33] leading-tight">
                Entrar no Climo
              </h1>
              <p className="text-xs sm:text-sm text-[#5A6B85] mt-0.5">
                Sua conta, seus PCs e repositórios
              </p>
            </div>
          </div>
          <div className="shrink-0 self-start">
            <PWAInstallButton compact showFallbackHint />
          </div>
        </div>

        {/* 3 modos limpos de acesso */}
        <div
          role="tablist"
          aria-label="Formas de acesso"
          className="grid grid-cols-3 gap-1.5 bg-[#F4F7FC] p-1 rounded-2xl border border-[#E4EAF3]"
        >
          {(
            [
              ['oauth', 'Auto-Login', 'OAuth', Sparkles],
              ['email', 'E-mail / Gmail', 'E-mail', Mail],
              ['token', 'Token do PC', 'Token', KeyRound],
            ] as Array<[AuthTab, string, string, typeof Sparkles]>
          ).map(([key, label, shortLabel, Icon]) => {
            const active = tab === key
            return (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setTab(key)
                  setLocalError('')
                  setNotice('')
                }}
                className={`min-h-[40px] px-2 py-1.5 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition-colors cursor-pointer whitespace-nowrap ${
                  active
                    ? 'bg-white text-[#0A5CFF] shadow-xs border border-[#DCE8FF]'
                    : 'text-[#5A6B85] hover:text-[#0B1B33]'
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span className="sm:hidden">{shortLabel}</span>
                <span className="hidden sm:inline">{label}</span>
              </button>
            )
          })}
        </div>

        {notice && (
          <div className="text-xs font-medium text-[#065F46] bg-[#ECFDF5] border border-[#A7F3D0] rounded-xl px-3.5 py-2.5 flex items-start gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{notice}</span>
          </div>
        )}

        {combinedError && (
          <div className="text-xs sm:text-sm text-[#DC2626] bg-[#FEF2F2] border border-[#FECACA] rounded-xl px-3.5 py-2.5 leading-relaxed">
            {combinedError}
          </div>
        )}

        {/* ABA 1: Auto-Login OAuth (Google / Microsoft / GitHub) */}
        {tab === 'oauth' && (
          <div className="space-y-3">
            <p className="text-xs sm:text-sm text-[#5A6B85] leading-relaxed">
              Entre em um toque com sua conta verificada. Seus tokens ficam protegidos somente no servidor.
            </p>

            <div className="space-y-2.5">
              {PROVIDER_BUTTONS.map(({ key, label, subtitle, icon: Icon }) => {
                const meta = providersStatus?.providers?.[key]
                const configured = meta ? meta.configured : true
                const loadingThis = oauthBusyProvider === key
                return (
                  <button
                    key={key}
                    type="button"
                    disabled={Boolean(oauthBusyProvider) && !loadingThis}
                    onClick={() => void handleStartOAuth(key)}
                    className={`w-full min-h-[54px] px-4 py-2.5 rounded-2xl border text-left transition-colors flex items-center justify-between gap-3 cursor-pointer disabled:opacity-50 ${
                      configured
                        ? 'bg-white border-[#DCE8FF] hover:bg-[#F8FAFF] hover:border-[#0A5CFF]'
                        : 'bg-[#F8FAFC] border-[#E4EAF3] text-[#5A6B85]'
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-9 h-9 rounded-xl bg-[#F4F7FC] border border-[#E4EAF3] flex items-center justify-center shrink-0 text-[#0B1B33]">
                        <Icon />
                      </div>
                      <div className="min-w-0">
                        <div className="text-sm font-semibold text-[#0B1B33] truncate">
                          {loadingThis ? 'Aguardando confirmação...' : label}
                        </div>
                        <div className="text-[11px] text-[#5A6B85] truncate">
                          {configured
                            ? subtitle
                            : `Defina ${meta?.client_id_env || ''} no servidor`}
                        </div>
                      </div>
                    </div>
                    {meta && !meta.configured && (
                      <span className="text-[10px] font-semibold uppercase tracking-wide text-[#92400E] bg-[#FFFBEB] border border-[#FDE68A] px-2 py-0.5 rounded-md shrink-0">
                        Configurar
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          </div>
        )}

        {/* ABA 2: Gmail / E-mail com verificação de 6 dígitos ou senha */}
        {tab === 'email' && (
          <div className="space-y-4">
            {!awaitingCode && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setEmailSubMode('code')
                    setLocalError('')
                  }}
                  className={`flex-1 min-h-[36px] rounded-xl text-xs font-semibold border cursor-pointer transition-colors ${
                    emailSubMode === 'code'
                      ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                      : 'bg-white border-[#E4EAF3] text-[#5A6B85]'
                  }`}
                >
                  Código por e-mail
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEmailSubMode('password')
                    setLocalError('')
                  }}
                  className={`flex-1 min-h-[36px] rounded-xl text-xs font-semibold border cursor-pointer transition-colors ${
                    emailSubMode === 'password'
                      ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                      : 'bg-white border-[#E4EAF3] text-[#5A6B85]'
                  }`}
                >
                  Entrar com senha
                </button>
              </div>
            )}

            {awaitingCode ? (
              <form onSubmit={handleVerifyCode} className="space-y-4">
                <button
                  type="button"
                  onClick={() => {
                    setAwaitingCode(false)
                    setOtpCode('')
                    setLocalError('')
                  }}
                  className="text-xs font-semibold text-[#5A6B85] hover:text-[#0B1B33] inline-flex items-center gap-1 cursor-pointer"
                >
                  <ArrowLeft className="w-3.5 h-3.5" />
                  Trocar e-mail ({email})
                </button>

                <div>
                  <label
                    htmlFor="auth-otp"
                    className="block text-xs font-semibold text-[#0B1B33] mb-1.5"
                  >
                    Código de 6 dígitos
                  </label>
                  <input
                    id="auth-otp"
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    value={otpCode}
                    onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    placeholder="000000"
                    required
                    className="w-full min-h-[52px] px-4 text-center font-mono text-2xl tracking-[0.4em] bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/20"
                  />
                  <p className="mt-1.5 text-[11px] text-[#5A6B85]">
                    O código expira em 10 minutos e tem limite de 5 tentativas.
                  </p>
                </div>

                <button
                  type="submit"
                  disabled={busy || otpCode.length !== 6}
                  className="w-full min-h-[48px] py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
                >
                  <ShieldCheck className="w-4 h-4" />
                  {busy ? 'Validando...' : 'Confirmar e entrar'}
                </button>

                <button
                  type="button"
                  disabled={resendIn > 0 || busy}
                  onClick={() => void handleResendCode()}
                  className="w-full min-h-[40px] py-2 px-3 rounded-xl border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] hover:text-[#0B1B33] disabled:opacity-50 inline-flex items-center justify-center gap-1.5 cursor-pointer"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  {resendIn > 0 ? `Reenviar código em ${resendIn}s` : 'Reenviar código'}
                </button>
              </form>
            ) : emailSubMode === 'code' ? (
              <form onSubmit={handleRequestCode} className="space-y-3.5">
                <div>
                  <label htmlFor="auth-email" className="block text-xs font-semibold text-[#5A6B85] mb-1">
                    Seu e-mail ou Gmail
                  </label>
                  <div className="relative flex items-center">
                    <Mail className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
                    <input
                      id="auth-email"
                      type="email"
                      autoComplete="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="voce@gmail.com"
                      required
                      className="w-full min-h-[46px] pl-10 pr-3.5 py-2 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                    />
                  </div>
                </div>

                <div>
                  <label htmlFor="auth-name" className="block text-xs font-semibold text-[#5A6B85] mb-1">
                    Seu nome (opcional)
                  </label>
                  <input
                    id="auth-name"
                    type="text"
                    autoComplete="name"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Como o Climo deve chamar você"
                    className="w-full min-h-[44px] px-3.5 py-2 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                  />
                </div>

                <div>
                  <label htmlFor="auth-opt-pw" className="block text-xs font-semibold text-[#5A6B85] mb-1">
                    Criar senha (opcional, mín. 8 caracteres)
                  </label>
                  <div className="relative flex items-center">
                    <Lock className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
                    <input
                      id="auth-opt-pw"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Deixe vazio para entrar só com código"
                      className="w-full min-h-[44px] pl-10 pr-11 py-2 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((v) => !v)}
                      aria-label={showPassword ? 'Ocultar senha' : 'Mostrar senha'}
                      className="absolute right-1 min-w-[38px] min-h-[38px] flex items-center justify-center text-[#5A6B85] hover:text-[#0B1B33] cursor-pointer"
                    >
                      {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={busy || !email.trim()}
                  className="w-full min-h-[48px] py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
                >
                  <Mail className="w-4 h-4" />
                  {busy ? 'Enviando código...' : 'Enviar código de verificação'}
                </button>
              </form>
            ) : (
              <form onSubmit={handlePasswordLogin} className="space-y-3.5">
                <div>
                  <label htmlFor="auth-pw-email" className="block text-xs font-semibold text-[#5A6B85] mb-1">
                    E-mail cadastrado
                  </label>
                  <div className="relative flex items-center">
                    <Mail className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
                    <input
                      id="auth-pw-email"
                      type="email"
                      autoComplete="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="voce@gmail.com"
                      required
                      className="w-full min-h-[46px] pl-10 pr-3.5 py-2 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                    />
                  </div>
                </div>

                <div>
                  <label htmlFor="auth-pw-pass" className="block text-xs font-semibold text-[#5A6B85] mb-1">
                    Senha
                  </label>
                  <div className="relative flex items-center">
                    <Lock className="w-4 h-4 text-[#5A6B85] absolute left-3.5 pointer-events-none" />
                    <input
                      id="auth-pw-pass"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="current-password"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Sua senha"
                      required
                      className="w-full min-h-[46px] pl-10 pr-11 py-2 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((v) => !v)}
                      aria-label={showPassword ? 'Ocultar senha' : 'Mostrar senha'}
                      className="absolute right-1 min-w-[38px] min-h-[38px] flex items-center justify-center text-[#5A6B85] hover:text-[#0B1B33] cursor-pointer"
                    >
                      {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>

                <button
                  type="submit"
                  disabled={busy || !email.trim() || !password}
                  className="w-full min-h-[48px] py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
                >
                  <ShieldCheck className="w-4 h-4" />
                  {busy ? 'Entrando...' : 'Entrar com senha'}
                </button>
              </form>
            )}
          </div>
        )}

        {/* ABA 3: Token do PC (pareamento clássico retrocompatível) */}
        {tab === 'token' && (
          <form onSubmit={handleTokenSubmit} className="space-y-4">
            <p className="text-xs sm:text-sm text-[#5A6B85] leading-relaxed">
              Cole o <strong className="text-[#0B1B33]">link pronto</strong> ou o{' '}
              <strong className="text-[#0B1B33]">código de acesso</strong> copiado na bandeja do Climo no seu Windows.
            </p>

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
                    className="w-full min-h-[46px] pl-10 pr-3 py-2.5 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                  />
                </div>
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
                  className="w-full min-h-[46px] pl-10 pr-12 py-2.5 text-sm bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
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

            <button
              type="submit"
              disabled={connecting || !token.trim()}
              className="w-full min-h-[48px] py-2.5 px-4 bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 cursor-pointer"
            >
              <ShieldCheck className="w-4 h-4" />
              {connecting ? 'Conectando ao PC...' : 'Conectar ao PC'}
            </button>
          </form>
        )}

        {onEnterDemo && (
          <button
            type="button"
            onClick={onEnterDemo}
            className="w-full min-h-[44px] py-2 px-4 bg-[#F8FAFF] hover:bg-[#EEF4FF] border border-[#DCE8FF] text-[#0A5CFF] font-semibold text-xs sm:text-sm rounded-xl transition-colors cursor-pointer"
          >
            Ver Preview das Telas (sem conectar agora)
          </button>
        )}

        <div className="pt-3 border-t border-[#E4EAF3] text-xs text-[#5A6B85] leading-relaxed">
          <strong className="text-[#0B1B33]">Dica:</strong> toque em{' '}
          <strong className="text-[#0B1B33]">Instalar App</strong> acima para fixar o
          Climo com ícone na tela inicial do seu celular Android ou iPhone.
        </div>
      </div>
    </div>
  )
}
