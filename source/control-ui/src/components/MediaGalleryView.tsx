import { useMemo, useState } from 'react'
import { FileText, Film, Image as ImageIcon, RefreshCw } from 'lucide-react'
import { mediaUrlWithToken } from '../api'
import type { MediaArtifact } from '../types'
import { SmartFilterBar } from './SmartFilterBar'

interface MediaGalleryViewProps {
  token: string
  media: MediaArtifact[]
  selectedMedia: MediaArtifact | null
  onSelectMedia: (item: MediaArtifact) => void
  onRefresh: () => Promise<void>
}

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function MediaGalleryView({
  token,
  media,
  selectedMedia,
  onSelectMedia,
  onRefresh,
}: MediaGalleryViewProps) {
  const [kindFilter, setKindFilter] = useState<'all' | 'image' | 'video' | 'report'>('all')
  const [sortBy, setSortBy] = useState<'recent' | 'oldest' | 'largest'>('recent')
  const [query, setQuery] = useState('')
  const [reportText, setReportText] = useState<string>('')
  const [loadingReport, setLoadingReport] = useState(false)

  const counts = useMemo(() => {
    let image = 0
    let video = 0
    let report = 0
    for (const m of media) {
      if (m.kind === 'image') image += 1
      else if (m.kind === 'video') video += 1
      else if (m.kind === 'report') report += 1
    }
    return { all: media.length, image, video, report }
  }, [media])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    const base = media.filter((m) => {
      if (kindFilter !== 'all' && m.kind !== kindFilter) return false
      if (!q) return true
      return m.name.toLowerCase().includes(q) || m.kind.toLowerCase().includes(q)
    })
    return [...base].sort((a, b) => {
      if (sortBy === 'largest') return (b.size_bytes || 0) - (a.size_bytes || 0)
      const ta = a.modified_at ? Date.parse(a.modified_at) || 0 : 0
      const tb = b.modified_at ? Date.parse(b.modified_at) || 0 : 0
      return sortBy === 'oldest' ? ta - tb : tb - ta
    })
  }, [media, kindFilter, query, sortBy])

  const active = selectedMedia || filtered[0] || null

  const openItem = async (item: MediaArtifact) => {
    onSelectMedia(item)
    if (item.kind === 'report') {
      setLoadingReport(true)
      try {
        const resp = await fetch(mediaUrlWithToken(item.url, token))
        setReportText(await resp.text())
      } catch {
        setReportText('Não foi possível carregar o relatório.')
      } finally {
        setLoadingReport(false)
      }
    }
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-5 bg-white border border-[#E4EAF3] rounded-2xl overflow-hidden flex flex-col">
        <div className="p-4 border-b border-[#E4EAF3] bg-[#F8FAFF] space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-[#0B1B33]">Mídias & Relatórios</h2>
              <p className="text-xs text-[#5A6B85]">
                Prints, vídeos MP4 (HTTP Range) e relatórios salvos.
              </p>
            </div>
            <button
              type="button"
              onClick={() => onRefresh()}
              className="min-h-[42px] min-w-[42px] flex items-center justify-center rounded-xl bg-white border border-[#DCE8FF] text-[#0A5CFF] hover:bg-[#EEF4FF] cursor-pointer"
              title="Atualizar lista"
              aria-label="Atualizar lista"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
          </div>

          <SmartFilterBar
            query={query}
            onQueryChange={setQuery}
            placeholder="Buscar por nome ou tipo..."
            activeChip={kindFilter}
            onChipChange={(v) => setKindFilter(v as typeof kindFilter)}
            chips={[
              { value: 'all', label: 'Todos', count: counts.all },
              { value: 'image', label: 'Prints', count: counts.image },
              { value: 'video', label: 'Vídeos', count: counts.video },
              { value: 'report', label: 'Relatórios', count: counts.report },
            ]}
            selectLabel="Ordenar mídias"
            selectValue={sortBy}
            onSelectChange={(v) => setSortBy(v as typeof sortBy)}
            selectOptions={[
              { value: 'recent', label: 'Mais recentes' },
              { value: 'oldest', label: 'Mais antigos' },
              { value: 'largest', label: 'Maior tamanho' },
            ]}
            resultCount={filtered.length}
            totalCount={media.length}
          />
        </div>

        <div className="divide-y divide-[#E4EAF3] max-h-[380px] lg:max-h-[540px] overflow-y-auto">
          {filtered.length === 0 ? (
            <div className="p-8 text-center text-sm text-[#5A6B85]">
              Nenhum print, vídeo ou relatório salvo ainda.
            </div>
          ) : (
            filtered.map((item) => {
              const isSelected = active?.name === item.name
              return (
                <button
                  key={item.name}
                  type="button"
                  onClick={() => openItem(item)}
                  className={`w-full min-h-[60px] text-left px-4 py-3 flex items-center gap-3 transition-colors cursor-pointer cv-auto ${
                    isSelected ? 'bg-[#EEF4FF]' : 'hover:bg-[#F8FAFF]'
                  }`}
                >
                  <div className="w-9 h-9 rounded-lg bg-[#EEF4FF] border border-[#DCE8FF] flex items-center justify-center shrink-0 text-[#0A5CFF]">
                    {item.kind === 'image' && <ImageIcon className="w-4 h-4" />}
                    {item.kind === 'video' && <Film className="w-4 h-4" />}
                    {item.kind === 'report' && <FileText className="w-4 h-4" />}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="font-mono text-xs font-semibold text-[#0B1B33] truncate">
                      {item.name}
                    </div>
                    <div className="text-[11px] text-[#5A6B85] font-mono tabular-nums mt-0.5">
                      {formatBytes(item.size_bytes)} ·{' '}
                      {item.modified_at ? item.modified_at.slice(0, 19).replace('T', ' ') : ''}
                    </div>
                  </div>
                </button>
              )
            })
          )}
        </div>
      </div>

      <div className="lg:col-span-7 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5 flex flex-col">
        {!active ? (
          <div className="flex-1 min-h-[280px] flex flex-col items-center justify-center text-center text-[#5A6B85]">
            <ImageIcon className="w-8 h-8 text-[#0A5CFF] mb-2 opacity-75" />
            <div className="text-sm font-medium text-[#0B1B33]">
              Selecione um arquivo para visualizar
            </div>
            <p className="text-xs mt-1">
              Capturas de tela e vídeos MP4 são reproduzidos diretamente aqui.
            </p>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[#E4EAF3]">
              <h3 className="font-mono text-sm font-bold text-[#0B1B33] truncate">
                {active.name}
              </h3>
              <span className="font-mono text-xs text-[#5A6B85] tabular-nums">
                {formatBytes(active.size_bytes)}
              </span>
            </div>

            {active.kind === 'image' && (
              <div className="rounded-xl overflow-hidden border border-[#E4EAF3] bg-[#F8FAFF]">
                <img
                  src={mediaUrlWithToken(active.url, token)}
                  alt={active.name}
                  loading="lazy"
                  decoding="async"
                  className="w-full max-h-[520px] object-contain mx-auto"
                />
              </div>
            )}

            {active.kind === 'video' && (
              <div className="rounded-xl overflow-hidden border border-[#E4EAF3] bg-[#0B1B33]">
                <video
                  key={active.name}
                  src={mediaUrlWithToken(active.url, token)}
                  controls
                  playsInline
                  preload="metadata"
                  className="w-full max-h-[520px]"
                />
              </div>
            )}

            {active.kind === 'report' && (
              <pre className="p-4 rounded-xl bg-[#F8FAFF] border border-[#E4EAF3] font-mono text-xs text-[#0B1B33] whitespace-pre-wrap max-h-[520px] overflow-y-auto leading-relaxed">
                {loadingReport ? 'Carregando relatório...' : reportText || 'Toque no relatório para carregar o conteúdo.'}
              </pre>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
