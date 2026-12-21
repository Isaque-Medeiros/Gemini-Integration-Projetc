import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  GitBranch,
  Link2,
  Laptop,
  LogOut,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  Unlink,
  UserCircle2,
} from 'lucide-react'
import { controlApi } from '../api'
import {
  DEMO_AUTH_PROVIDERS,
  DEMO_GITHUB_REPOS,
  DEMO_LINKED_REPOS,
  DEMO_SESSIONS,
} from '../demoData'
import type {
  AuthProviderName,
  AuthProvidersStatus,
  AuthSession,
  AuthUser,
  GitHubRepo,
  LinkedRepo,
} from '../types'

interface ConnectedAccountsViewProps {
  token?: string
  demoMode?: boolean
  user: AuthUser | null
  authMethod: string
  onUserChange: (nextUser: AuthUser | null) => void
  onRefreshAuth?: () => Promise<void>
  onLogout: () => Promise<void>
}

const PROVIDER_META: Array<{
  key: AuthProviderName
  label: string
  desc: string
}> = [
  { key: 'google', label: 'Google / Gmail', desc: 'Auto-login com e-mail verificado' },
  { key: 'microsoft', label: 'Microsoft', desc: 'Conta Outlook, Hotmail ou trabalho' },
  { key: 'github', label: 'GitHub', desc: 'Auto-login e vínculo de repositórios' },
]

function formatRelative(iso?: string): string {
  if (!iso) return '—'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return '—'
  const diffMin = Math.floor((Date.now() - dt.getTime()) / 60_000)
  if (diffMin < 1) return 'agora'
  if (diffMin < 60) return `há ${diffMin} min`
  const diffH = Math.floor(diffMin / 60)
  if (diffH < 24) return `há ${diffH} h`
  return dt.toLocaleDateString('pt-BR')
}

export function ConnectedAccountsView({
  token = '',
  demoMode = false,
  user,
  authMethod,
  onUserChange,
  onRefreshAuth,
  onLogout,
}: ConnectedAccountsViewProps) {
  const [providersStatus, setProvidersStatus] = useState<AuthProvidersStatus | null>(
    demoMode ? DEMO_AUTH_PROVIDERS : null,
  )
  const [sessions, setSessions] = useState<AuthSession[]>(demoMode ? DEMO_SESSIONS : [])
  const [remoteRepos, setRemoteRepos] = useState<GitHubRepo[]>(
    demoMode ? DEMO_GITHUB_REPOS : [],
  )
  const [linkedRepos, setLinkedRepos] = useState<LinkedRepo[]>(
    demoMode ? DEMO_LINKED_REPOS : [],
  )
  const [githubConnected, setGithubConnected] = useState<boolean>(
    demoMode ? true : Boolean(user?.providers?.github?.connected),
  )

  const [nameDraft, setNameDraft] = useState(user?.name || '')
  const [savingName, setSavingName] = useState(false)
  const [repoSearch, setRepoSearch] = useState('')
  const [loadingRepos, setLoadingRepos] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [errorMsg, setErrorMsg] = useState('')
  const [copiedUri, setCopiedUri] = useState(false)
  const [confirmUnlinkProvider, setConfirmUnlinkProvider] = useState<AuthProviderName | ''>('')
  const [confirmUnlinkRepo, setConfirmUnlinkRepo] = useState('')
  const [busyOAuth, setBusyOAuth] = useState<AuthProviderName | ''>('')

  const popupRef = useRef<Window | null>(null)
  const pollRef = useRef<number | null>(null)

  useEffect(() => {
    setNameDraft(user?.name || '')
  }, [user?.name])

  const loadAll = useCallback(async () => {
    if (demoMode) return
    try {
      const p = await controlApi.authProviders()
      setProvidersStatus(p)
    } catch {
      // ignora se offline
    }
    if (!user) return
    try {
      const s = await controlApi.authListSessions(token)
      setSessions(s.sessions || [])
    } catch {
      // ignora
    }
    try {
      const l = await controlApi.githubListLinked(token)
      setLinkedRepos(l.repos || [])
    } catch {
      // ignora
    }
    if (user.providers?.github?.connected) {
      setLoadingRepos(true)
      try {
        const r = await controlApi.githubListRepos(token, '')
        setGithubConnected(Boolean(r.connected))
        setRemoteRepos(r.repos || [])
      } catch {
        setGithubConnected(true)
      } finally {
        setLoadingRepos(false)
      }
    } else {
      setGithubConnected(false)
      setRemoteRepos([])
    }
  }, [demoMode, token, user])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data = event.data
      if (!data || typeof data !== 'object') return
      if (data.type === 'OAUTH_AUTH_SUCCESS') {
        if (pollRef.current !== null) window.clearInterval(pollRef.current)
        popupRef.current = null
        setBusyOAuth('')
        setErrorMsg('')
        setFeedback(`Conta ${String(data.provider || '')} conectada com sucesso!`)
        if (onRefreshAuth) void onRefreshAuth()
        void loadAll()
      } else if (data.type === 'OAUTH_AUTH_ERROR') {
        if (pollRef.current !== null) window.clearInterval(pollRef.current)
        popupRef.current = null
        setBusyOAuth('')
        setErrorMsg(String(data.error || 'Falha ao conectar provedor.'))
      }
    }
    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener('message', onMessage)
      if (pollRef.current !== null) window.clearInterval(pollRef.current)
    }
  }, [loadAll, onRefreshAuth])

  const handleSaveName = async () => {
    const trimmed = nameDraft.trim()
    if (!trimmed || !user) return
    setSavingName(true)
    setFeedback('')
    setErrorMsg('')
    try {
      if (demoMode) {
        onUserChange({ ...user, name: trimmed })
      } else {
        const res = await controlApi.authUpdateProfile(token, trimmed)
        onUserChange(res.user)
      }
      setFeedback('Nome atualizado com sucesso.')
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao atualizar perfil.')
    } finally {
      setSavingName(false)
    }
  }

  const handleConnectProvider = async (provider: AuthProviderName) => {
    setErrorMsg('')
    setFeedback('')
    if (demoMode) {
      if (!user) return
      onUserChange({
        ...user,
        providers: {
          ...user.providers,
          [provider]: {
            connected: true,
            email: user.email,
            username: provider === 'github' ? 'isaquemedeiros' : user.email,
            connected_at: new Date().toISOString(),
          },
        },
      })
      if (provider === 'github') setGithubConnected(true)
      setFeedback(`Demonstração: ${provider} conectado!`)
      return
    }
    setBusyOAuth(provider)
    try {
      const res = await controlApi.authStartOAuth(provider, token)
      const popup = window.open(
        res.url,
        `climo_link_${provider}`,
        'width=520,height=660,resizable=yes,scrollbars=yes',
      )
      if (!popup) {
        setBusyOAuth('')
        setErrorMsg('Popup bloqueado pelo navegador. Permita popups e tente novamente.')
        return
      }
      popupRef.current = popup
      if (pollRef.current !== null) window.clearInterval(pollRef.current)
      pollRef.current = window.setInterval(() => {
        if (!popupRef.current || popupRef.current.closed) {
          if (pollRef.current !== null) window.clearInterval(pollRef.current)
          pollRef.current = null
          popupRef.current = null
          setBusyOAuth('')
        }
      }, 600)
    } catch (err) {
      setBusyOAuth('')
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao iniciar conexão OAuth.')
    }
  }

  const handleUnlinkProvider = async (provider: AuthProviderName) => {
    setErrorMsg('')
    setFeedback('')
    setConfirmUnlinkProvider('')
    try {
      if (demoMode) {
        if (!user) return
        onUserChange({
          ...user,
          providers: { ...user.providers, [provider]: { connected: false } },
        })
        if (provider === 'github') setGithubConnected(false)
      } else {
        const res = await controlApi.authUnlinkProvider(token, provider)
        onUserChange(res.user)
        if (provider === 'github') {
          setGithubConnected(false)
          setRemoteRepos([])
        }
      }
      setFeedback(`Conta ${provider} desvinculada.`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao desvincular provedor.')
    }
  }

  const handleRevokeSession = async (sessionId: string) => {
    setErrorMsg('')
    setFeedback('')
    try {
      if (demoMode) {
        setSessions((prev) => prev.filter((s) => s.id !== sessionId))
      } else {
        await controlApi.authRevokeSession(token, sessionId)
        setSessions((prev) => prev.filter((s) => s.id !== sessionId))
      }
      setFeedback('Sessão encerrada com segurança.')
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao encerrar sessão.')
    }
  }

  const handleSearchRepos = async () => {
    if (demoMode) return
    setLoadingRepos(true)
    setErrorMsg('')
    try {
      const res = await controlApi.githubListRepos(token, repoSearch.trim())
      setGithubConnected(Boolean(res.connected))
      setRemoteRepos(res.repos || [])
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao buscar repositórios.')
    } finally {
      setLoadingRepos(false)
    }
  }

  const handleLinkRepo = async (repo: GitHubRepo) => {
    setErrorMsg('')
    setFeedback('')
    try {
      if (demoMode) {
        const next: LinkedRepo = {
          id: `repo_demo_${Date.now()}`,
          owner: repo.owner,
          repo: repo.repo,
          full_name: repo.full_name,
          default_branch: repo.default_branch || 'main',
          auto_pr: true,
          private: repo.private,
          description: repo.description,
          html_url: repo.html_url,
          linked_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        }
        setLinkedRepos((prev) => [next, ...prev.filter((r) => r.full_name !== repo.full_name)])
        setRemoteRepos((prev) =>
          prev.map((r) => (r.full_name === repo.full_name ? { ...r, linked: true } : r)),
        )
      } else {
        const res = await controlApi.githubLinkRepo(token, {
          owner: repo.owner,
          repo: repo.repo,
          default_branch: repo.default_branch || 'main',
          auto_pr: false,
          private: repo.private,
          description: repo.description,
        })
        setLinkedRepos((prev) => [
          res.repo,
          ...prev.filter((r) => r.id !== res.repo.id && r.full_name !== res.repo.full_name),
        ])
        setRemoteRepos((prev) =>
          prev.map((r) => (r.full_name === repo.full_name ? { ...r, linked: true } : r)),
        )
      }
      setFeedback(`Repositório ${repo.full_name} vinculado!`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao vincular repositório.')
    }
  }

  const handleToggleAutoPr = async (linked: LinkedRepo) => {
    const nextVal = !linked.auto_pr
    try {
      if (demoMode) {
        setLinkedRepos((prev) =>
          prev.map((r) => (r.id === linked.id ? { ...r, auto_pr: nextVal } : r)),
        )
      } else {
        const res = await controlApi.githubUpdateLinked(token, linked.id, { auto_pr: nextVal })
        setLinkedRepos((prev) => prev.map((r) => (r.id === linked.id ? res.repo : r)))
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao atualizar configuração do repositório.')
    }
  }

  const handleUnlinkRepo = async (linked: LinkedRepo) => {
    setConfirmUnlinkRepo('')
    setErrorMsg('')
    try {
      if (demoMode) {
        setLinkedRepos((prev) => prev.filter((r) => r.id !== linked.id))
        setRemoteRepos((prev) =>
          prev.map((r) => (r.full_name === linked.full_name ? { ...r, linked: false } : r)),
        )
      } else {
        await controlApi.githubUnlinkRepo(token, linked.id)
        setLinkedRepos((prev) => prev.filter((r) => r.id !== linked.id))
        setRemoteRepos((prev) =>
          prev.map((r) => (r.full_name === linked.full_name ? { ...r, linked: false } : r)),
        )
      }
      setFeedback(`Vínculo removido de ${linked.full_name}.`)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Erro ao desvincular repositório.')
    }
  }

  const handleCopyCallback = async () => {
    const uri = providersStatus?.redirect_uri || `${window.location.origin}/auth/callback`
    try {
      await navigator.clipboard.writeText(uri)
      setCopiedUri(true)
      window.setTimeout(() => setCopiedUri(false), 2000)
    } catch {
      setFeedback(`URI de retorno: ${uri}`)
    }
  }

  const filteredRemote = remoteRepos.filter((r) => {
    const q = repoSearch.trim().toLowerCase()
    if (!q) return true
    return r.full_name.toLowerCase().includes(q) || r.description.toLowerCase().includes(q)
  })

  const initials = (user?.name || user?.email || 'CL')
    .split(/\s+/)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || '')
    .join('')

  return (
    <div className="space-y-4">
      {feedback && (
        <div className="text-xs font-medium text-[#065F46] bg-[#ECFDF5] border border-[#A7F3D0] rounded-xl px-4 py-2.5 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{feedback}</span>
        </div>
      )}
      {errorMsg && (
        <div className="text-xs font-medium text-[#DC2626] bg-[#FEF2F2] border border-[#FECACA] rounded-xl px-4 py-2.5">
          {errorMsg}
        </div>
      )}

      {/* Aviso se entrou apenas com Token do PC legado */}
      {!user && (
        <div className="bg-white border border-[#DCE8FF] rounded-2xl p-5 space-y-3">
          <div className="flex items-start gap-3">
            <div className="w-10 h-10 rounded-xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-[#0A5CFF] shrink-0">
              <UserCircle2 className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-[#0B1B33]">
                Sessão local via Token do PC
              </h2>
              <p className="text-xs text-[#5A6B85] mt-0.5 leading-relaxed">
                Você está conectado diretamente ao PC com o código legado ({authMethod || 'legacy_token'}). Para vincular Gmail, Microsoft e repositórios GitHub, saia e entre usando uma conta verificada.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void onLogout()}
              className="min-h-[42px] px-4 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer"
            >
              <LogOut className="w-3.5 h-3.5" />
              Ir para tela de login
            </button>
          </div>
        </div>
      )}

      {user && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Card 1: Perfil */}
          <div className="lg:col-span-5 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                {user.avatar_url ? (
                  <img
                    src={user.avatar_url}
                    alt={user.name}
                    className="w-11 h-11 rounded-2xl object-cover border border-[#DCE8FF] shrink-0"
                  />
                ) : (
                  <div className="w-11 h-11 rounded-2xl bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center text-sm font-bold text-[#0A5CFF] shrink-0">
                    {initials || 'CL'}
                  </div>
                )}
                <div className="min-w-0">
                  <div className="text-sm font-bold text-[#0B1B33] truncate">{user.name}</div>
                  <div className="text-xs text-[#5A6B85] truncate">{user.email}</div>
                  {user.email_verified && (
                    <div className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#16A34A] mt-0.5">
                      <ShieldCheck className="w-3 h-3" />
                      E-mail verificado
                    </div>
                  )}
                </div>
              </div>
              <button
                type="button"
                onClick={() => void onLogout()}
                className="min-h-[38px] px-3 py-1.5 rounded-xl border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] hover:text-[#DC2626] hover:border-[#FECACA] inline-flex items-center gap-1.5 shrink-0 cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5" />
                Sair
              </button>
            </div>

            <div className="pt-3 border-t border-[#E4EAF3] space-y-2">
              <label htmlFor="profile-name" className="block text-xs font-semibold text-[#5A6B85]">
                Nome exibido
              </label>
              <div className="flex gap-2">
                <input
                  id="profile-name"
                  type="text"
                  value={nameDraft}
                  onChange={(e) => setNameDraft(e.target.value)}
                  className="flex-1 min-w-0 min-h-[42px] px-3 py-2 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl text-[#0B1B33] focus:outline-none focus:border-[#0A5CFF]"
                />
                <button
                  type="button"
                  disabled={savingName || !nameDraft.trim() || nameDraft.trim() === user.name}
                  onClick={() => void handleSaveName()}
                  className="min-h-[42px] px-4 py-2 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] disabled:opacity-50 text-white text-xs font-semibold shrink-0 cursor-pointer"
                >
                  {savingName ? 'Salvando...' : 'Salvar'}
                </button>
              </div>
            </div>

            <div className="pt-3 border-t border-[#E4EAF3] space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[#0B1B33]">URI de retorno OAuth</span>
                <button
                  type="button"
                  onClick={() => void handleCopyCallback()}
                  className="text-[11px] font-semibold text-[#0A5CFF] inline-flex items-center gap-1 cursor-pointer"
                >
                  {copiedUri ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                  {copiedUri ? 'Copiada!' : 'Copiar'}
                </button>
              </div>
              <div className="font-mono text-[11px] text-[#5A6B85] bg-[#F8FAFF] border border-[#E4EAF3] rounded-xl px-3 py-2 break-all">
                {providersStatus?.redirect_uri || `${window.location.origin}/auth/callback`}
              </div>
            </div>
          </div>

          {/* Card 2: Provedores OAuth Conectados */}
          <div className="lg:col-span-7 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-3">
            <div>
              <h2 className="text-base font-bold text-[#0B1B33]">Provedores de Login</h2>
              <p className="text-xs text-[#5A6B85]">
                Conecte ou desvincule contas para auto-login e acesso a repositórios.
              </p>
            </div>

            <div className="divide-y divide-[#E4EAF3]">
              {PROVIDER_META.map(({ key, label, desc }) => {
                const info = user.providers?.[key]
                const connected = Boolean(info?.connected)
                const configured = providersStatus?.providers?.[key]?.configured ?? true
                const confirming = confirmUnlinkProvider === key
                return (
                  <div
                    key={key}
                    className="py-3 flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-[#0B1B33] flex items-center gap-2">
                        <span>{label}</span>
                        {connected && (
                          <span className="text-[11px] font-semibold text-[#16A34A]">
                            Conectado
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-[#5A6B85] truncate">
                        {connected
                          ? info?.username || info?.email || desc
                          : configured
                            ? desc
                            : 'Configure as credenciais OAuth no servidor'}
                      </div>
                    </div>

                    {connected ? (
                      confirming ? (
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            onClick={() => void handleUnlinkProvider(key)}
                            className="min-h-[36px] px-3 py-1 rounded-lg bg-[#DC2626] text-white text-xs font-semibold cursor-pointer"
                          >
                            Confirmar
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmUnlinkProvider('')}
                            className="min-h-[36px] px-3 py-1 rounded-lg border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] cursor-pointer"
                          >
                            Cancelar
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmUnlinkProvider(key)}
                          className="min-h-[38px] px-3 py-1.5 rounded-xl border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] hover:text-[#DC2626] hover:border-[#FECACA] inline-flex items-center gap-1.5 shrink-0 cursor-pointer"
                        >
                          <Unlink className="w-3.5 h-3.5" />
                          Desvincular
                        </button>
                      )
                    ) : (
                      <button
                        type="button"
                        disabled={Boolean(busyOAuth)}
                        onClick={() => void handleConnectProvider(key)}
                        className="min-h-[38px] px-3.5 py-1.5 rounded-xl bg-[#EEF4FF] hover:bg-[#DCE8FF] text-[#0A5CFF] text-xs font-semibold inline-flex items-center gap-1.5 shrink-0 cursor-pointer disabled:opacity-50"
                      >
                        <Link2 className="w-3.5 h-3.5" />
                        {busyOAuth === key ? 'Abrindo...' : 'Conectar'}
                      </button>
                    )}
                  </div>
                )
              })}
            </div>
          </div>

          {/* Card 3: Sessões Ativas */}
          <div className="lg:col-span-5 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Laptop className="w-4 h-4 text-[#0A5CFF]" />
                <h2 className="text-sm font-bold text-[#0B1B33]">
                  Sessões Ativas ({sessions.length})
                </h2>
              </div>
            </div>

            {sessions.length === 0 ? (
              <div className="text-xs text-[#5A6B85] py-4">Nenhuma sessão listada.</div>
            ) : (
              <div className="divide-y divide-[#E4EAF3]">
                {sessions.map((s) => (
                  <div key={s.id} className="py-2.5 flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-[#0B1B33] flex items-center gap-2 truncate">
                        <span className="truncate">{s.device_label}</span>
                        {s.current && (
                          <span className="text-[10px] font-semibold text-[#0A5CFF] bg-[#EEF4FF] px-1.5 py-0.5 rounded">
                            atual
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-[#5A6B85] font-mono">
                        {s.auth_method} · {formatRelative(s.last_seen_at)}
                      </div>
                    </div>
                    {!s.current && (
                      <button
                        type="button"
                        onClick={() => void handleRevokeSession(s.id)}
                        className="min-h-[34px] px-2.5 py-1 rounded-lg border border-[#E4EAF3] text-[11px] font-semibold text-[#DC2626] hover:bg-[#FEF2F2] shrink-0 cursor-pointer"
                      >
                        Encerrar
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Card 4: Repositórios GitHub */}
          <div className="lg:col-span-7 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <GitBranch className="w-4 h-4 text-[#0A5CFF]" />
                <div>
                  <h2 className="text-sm font-bold text-[#0B1B33]">Repositórios GitHub</h2>
                  <p className="text-xs text-[#5A6B85]">
                    Vincule projetos para o Climo acompanhar branches e PRs.
                  </p>
                </div>
              </div>
              {githubConnected && !demoMode && (
                <button
                  type="button"
                  disabled={loadingRepos}
                  onClick={() => void handleSearchRepos()}
                  className="min-h-[36px] px-3 py-1.5 rounded-xl border border-[#E4EAF3] text-xs font-semibold text-[#5A6B85] hover:text-[#0B1B33] inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingRepos ? 'animate-spin' : ''}`} />
                  Atualizar
                </button>
              )}
            </div>

            {linkedRepos.length > 0 && (
              <div className="space-y-2">
                <div className="text-[11px] font-bold uppercase tracking-wide text-[#5A6B85]">
                  Vinculados ({linkedRepos.length})
                </div>
                <div className="divide-y divide-[#E4EAF3] border border-[#E4EAF3] rounded-xl px-3">
                  {linkedRepos.map((repo) => {
                    const confirming = confirmUnlinkRepo === repo.id
                    return (
                      <div key={repo.id} className="py-3 flex flex-wrap items-center justify-between gap-2.5">
                        <div className="min-w-0">
                          <a
                            href={repo.html_url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-xs font-bold text-[#0B1B33] hover:text-[#0A5CFF] inline-flex items-center gap-1 truncate"
                          >
                            <span className="truncate">{repo.full_name}</span>
                            <ExternalLink className="w-3 h-3 shrink-0" />
                          </a>
                          <div className="text-[11px] text-[#5A6B85] font-mono mt-0.5">
                            branch: {repo.default_branch} {repo.private ? '· privado' : '· público'}
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            onClick={() => void handleToggleAutoPr(repo)}
                            className={`min-h-[34px] px-2.5 py-1 rounded-lg text-[11px] font-semibold border cursor-pointer ${
                              repo.auto_pr
                                ? 'bg-[#EEF4FF] border-[#0A5CFF] text-[#0047E0]'
                                : 'bg-white border-[#E4EAF3] text-[#5A6B85]'
                            }`}
                          >
                            {repo.auto_pr ? 'Auto-PR ligado' : 'Auto-PR desligado'}
                          </button>
                          {confirming ? (
                            <button
                              type="button"
                              onClick={() => void handleUnlinkRepo(repo)}
                              className="min-h-[34px] px-2.5 py-1 rounded-lg bg-[#DC2626] text-white text-[11px] font-semibold cursor-pointer"
                            >
                              Remover
                            </button>
                          ) : (
                            <button
                              type="button"
                              aria-label={`Desvincular ${repo.full_name}`}
                              onClick={() => setConfirmUnlinkRepo(repo.id)}
                              className="min-h-[34px] min-w-[34px] flex items-center justify-center rounded-lg border border-[#E4EAF3] text-[#5A6B85] hover:text-[#DC2626] cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {!githubConnected ? (
              <div className="p-4 rounded-xl bg-[#F8FAFF] border border-[#DCE8FF] flex flex-wrap items-center justify-between gap-3">
                <span className="text-xs text-[#5A6B85]">
                  Conecte sua conta GitHub acima para buscar e vincular seus repositórios.
                </span>
                <button
                  type="button"
                  onClick={() => void handleConnectProvider('github')}
                  className="min-h-[38px] px-3.5 py-1.5 rounded-xl bg-[#0A5CFF] text-white text-xs font-semibold cursor-pointer"
                >
                  Conectar GitHub
                </button>
              </div>
            ) : (
              <div className="space-y-2.5">
                <div className="relative flex items-center gap-2">
                  <div className="relative flex-1 min-w-0">
                    <Search className="w-3.5 h-3.5 text-[#5A6B85] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      type="text"
                      value={repoSearch}
                      onChange={(e) => setRepoSearch(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') void handleSearchRepos()
                      }}
                      placeholder="Buscar repositório GitHub..."
                      className="w-full min-h-[40px] pl-9 pr-3 py-1.5 text-xs bg-[#F8FAFF] border border-[#DCE8FF] rounded-xl focus:outline-none focus:border-[#0A5CFF]"
                    />
                  </div>
                </div>

                <div className="divide-y divide-[#E4EAF3] max-h-60 overflow-y-auto">
                  {filteredRemote.length === 0 ? (
                    <div className="text-xs text-[#5A6B85] py-4 text-center">
                      {loadingRepos ? 'Carregando repositórios...' : 'Nenhum repositório encontrado.'}
                    </div>
                  ) : (
                    filteredRemote.map((repo) => (
                      <div key={repo.full_name} className="py-2.5 flex items-center justify-between gap-3">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-[#0B1B33] truncate">
                            {repo.full_name}
                          </div>
                          {repo.description && (
                            <div className="text-[11px] text-[#5A6B85] truncate">
                              {repo.description}
                            </div>
                          )}
                        </div>
                        {repo.linked ? (
                          <span className="text-[11px] font-semibold text-[#16A34A] shrink-0">
                            Vinculado
                          </span>
                        ) : (
                          <button
                            type="button"
                            onClick={() => void handleLinkRepo(repo)}
                            className="min-h-[34px] px-3 py-1 rounded-lg bg-[#EEF4FF] hover:bg-[#DCE8FF] text-[#0A5CFF] text-xs font-semibold shrink-0 cursor-pointer"
                          >
                            Vincular
                          </button>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
