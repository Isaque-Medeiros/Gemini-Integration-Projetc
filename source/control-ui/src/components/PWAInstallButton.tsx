import { useState } from 'react'
import { Download, Share, Smartphone, WifiOff, X } from 'lucide-react'
import { usePWAInstall } from '../hooks/usePWAInstall'
import { useOnlineStatus } from '../hooks/useOnlineStatus'

interface PWAInstallButtonProps {
  compact?: boolean
  showFallbackHint?: boolean
}

export function PWAInstallButton({
  compact = false,
  showFallbackHint = false,
}: PWAInstallButtonProps) {
  const { isInstallable, isInstalled, isIOS, install } = usePWAInstall()
  const [showGuide, setShowGuide] = useState(false)

  if (isInstalled) return null

  if (isInstallable) {
    return (
      <button
        type="button"
        onClick={() => void install()}
        className={`inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white font-semibold transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
          compact ? 'min-h-[40px] px-3 py-1.5 text-xs' : 'min-h-[44px] px-4 py-2 text-xs sm:text-sm'
        }`}
      >
        <Download className="w-4 h-4 shrink-0" />
        <span>Instalar App</span>
      </button>
    )
  }

  if (isIOS || showFallbackHint) {
    return (
      <>
        <button
          type="button"
          onClick={() => setShowGuide(true)}
          className={`inline-flex items-center justify-center gap-1.5 rounded-xl border border-[#DCE8FF] bg-[#EEF4FF] hover:bg-[#DCE8FF]/60 text-[#0047E0] font-semibold transition-colors cursor-pointer whitespace-nowrap shrink-0 ${
            compact ? 'min-h-[40px] px-3 py-1.5 text-xs' : 'min-h-[44px] px-4 py-2 text-xs sm:text-sm'
          }`}
        >
          <Smartphone className="w-4 h-4 shrink-0" />
          <span>{isIOS ? 'Instalar no iPhone' : 'Instalar no Celular'}</span>
        </button>

        {showGuide && (
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Como instalar o Climo no celular"
            className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-[#0B1B33]/55 backdrop-blur-xs p-0 sm:p-4"
          >
            <div className="w-full sm:max-w-md bg-white border border-[#E4EAF3] rounded-t-3xl sm:rounded-2xl p-6 space-y-4 shadow-xl">
              <div className="flex items-center justify-between gap-3">
                <h3 className="text-base font-bold text-[#0B1B33]">
                  Instalar Climo no Celular
                </h3>
                <button
                  type="button"
                  onClick={() => setShowGuide(false)}
                  aria-label="Fechar instruções"
                  className="min-w-[40px] min-h-[40px] flex items-center justify-center rounded-xl text-[#5A6B85] hover:bg-[#F4F7FC] cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {isIOS ? (
                <ol className="space-y-2.5 text-sm text-[#5A6B85] leading-relaxed">
                  <li>
                    <strong className="text-[#0B1B33]">1.</strong> Toque no botão{' '}
                    <span className="inline-flex items-center gap-1 font-semibold text-[#0047E0]">
                      <Share className="w-3.5 h-3.5" /> Compartilhar
                    </span>{' '}
                    na barra do Safari.
                  </li>
                  <li>
                    <strong className="text-[#0B1B33]">2.</strong> Role para baixo e toque em{' '}
                    <strong className="text-[#0B1B33]">Adicionar à Tela de Início</strong>.
                  </li>
                  <li>
                    <strong className="text-[#0B1B33]">3.</strong> Toque em{' '}
                    <strong className="text-[#0B1B33]">Adicionar</strong> — o ícone azul sorridente do Climo vai aparecer junto dos seus apps.
                  </li>
                </ol>
              ) : (
                <ol className="space-y-2.5 text-sm text-[#5A6B85] leading-relaxed">
                  <li>
                    <strong className="text-[#0B1B33]">1.</strong> No Chrome ou Edge do celular, abra o menu{' '}
                    <strong className="text-[#0B1B33]">⋮</strong> no canto superior direito.
                  </li>
                  <li>
                    <strong className="text-[#0B1B33]">2.</strong> Toque em{' '}
                    <strong className="text-[#0B1B33]">Instalar aplicativo</strong> ou{' '}
                    <strong className="text-[#0B1B33]">Adicionar à tela inicial</strong>.
                  </li>
                  <li>
                    <strong className="text-[#0B1B33]">3.</strong> Ele abre em tela cheia como aplicativo próprio e já salva sua conexão com o PC.
                  </li>
                </ol>
              )}

              <button
                type="button"
                onClick={() => setShowGuide(false)}
                className="w-full min-h-[44px] rounded-xl bg-[#0A5CFF] hover:bg-[#0047E0] text-white text-sm font-semibold cursor-pointer"
              >
                Entendi
              </button>
            </div>
          </div>
        )}
      </>
    )
  }

  return null
}

export function OfflineIndicator() {
  const isOnline = useOnlineStatus()
  if (isOnline) return null

  return (
    <div className="fixed bottom-20 lg:bottom-4 left-4 z-50 flex items-center gap-2 rounded-xl bg-[#B45309] px-3.5 py-2 text-xs font-semibold text-white shadow-lg">
      <WifiOff className="w-3.5 h-3.5 shrink-0" />
      <span>Sem internet — aguardando reconexão com o PC</span>
    </div>
  )
}
