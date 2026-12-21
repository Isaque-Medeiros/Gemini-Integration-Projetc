import { useMemo, useState } from 'react'
import {
  Activity,
  CheckCircle2,
  Clock,
  Square,
  XCircle,
} from 'lucide-react'
import { mediaUrlWithToken } from '../api'
import type { ClimoTask } from '../types'
import { SmartFilterBar } from './SmartFilterBar'

interface TimelineViewProps {
  token: string
  tasks: ClimoTask[]
  selectedTaskId: string
  onSelectTask: (id: string) => void
  onCancelTask: (id: string) => Promise<void>
}

export function TimelineView({
  token,
  tasks,
  selectedTaskId,
  onSelectTask,
  onCancelTask,
}: TimelineViewProps) {
  const [filter, setFilter] = useState<'all' | 'running' | 'completed' | 'failed'>('all')
  const [modelFilter, setModelFilter] = useState('all')
  const [query, setQuery] = useState('')

  const totals = useMemo(() => {
    let spent = 0
    let saved = 0
    let active = 0
    let completed = 0
    let failed = 0
    for (const t of tasks) {
      if (t.state === 'queued' || t.state === 'running') active += 1
      else if (t.state === 'completed') completed += 1
      else if (t.state === 'failed') failed += 1
      spent += Number(t.tokens?.tokens_totais || 0)
      saved += Number(t.tokens?.tokens_economizados || 0)
    }
    const total = spent + saved
    const pct = total > 0 ? Math.round((100 * saved) / total) : 0
    return { spent, saved, pct, active, completed, failed }
  }, [tasks])

  const modelOptions = useMemo(() => {
    const uniq = Array.from(new Set(tasks.map((t) => t.modelo).filter(Boolean))).sort()
    return [
      { value: 'all', label: 'Todos os modelos' },
      ...uniq.map((m) => ({ value: m, label: m })),
    ]
  }, [tasks])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return tasks.filter((t) => {
      if (filter === 'running' && t.state !== 'queued' && t.state !== 'running') return false
      if (filter === 'completed' && t.state !== 'completed') return false
      if (filter === 'failed' && t.state !== 'failed') return false
      if (modelFilter !== 'all' && t.modelo !== modelFilter) return false
      if (!q) return true
      return (
        t.id.toLowerCase().includes(q) ||
        t.tipo.toLowerCase().includes(q) ||
        (t.engine || '').toLowerCase().includes(q) ||
        (t.modelo || '').toLowerCase().includes(q) ||
        (t.sumario || '').toLowerCase().includes(q)
      )
    })
  }, [tasks, filter, modelFilter, query])

  const selected = useMemo(
    () => filtered.find((t) => t.id === selectedTaskId) || filtered[0] || null,
    [filtered, selectedTaskId],
  )

  return (
    <div className="space-y-4">
      <div className="bg-white border border-[#E4EAF3] rounded-2xl grid grid-cols-2 lg:grid-cols-4 divide-y lg:divide-y-0 lg:divide-x divide-[#E4EAF3]">
        <div className="p-4">
          <div className="text-xs font-medium text-[#5A6B85]">Tarefas registradas</div>
          <div className="mt-1 text-2xl font-bold text-[#0B1B33] font-mono tabular-nums">
            {tasks.length}
          </div>
        </div>
        <div className="p-4">
          <div className="text-xs font-medium text-[#5A6B85]">Em execução agora</div>
          <div className="mt-1 text-2xl font-bold text-[#0A5CFF] font-mono tabular-nums">
            {totals.active}
          </div>
        </div>
        <div className="p-4">
          <div className="text-xs font-medium text-[#5A6B85]">Tokens gastos</div>
          <div className="mt-1 text-2xl font-bold text-[#0B1B33] font-mono tabular-nums">
            {totals.spent.toLocaleString('pt-BR')}
          </div>
        </div>
        <div className="p-4 bg-[#EEF4FF]/60">
          <div className="text-xs font-medium text-[#0047E0]">Tokens economizados</div>
          <div className="mt-1 text-2xl font-bold text-[#0335C0] font-mono tabular-nums">
            {totals.saved.toLocaleString('pt-BR')}{' '}
            <span className="text-sm font-semibold">({totals.pct}%)</span>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-5 bg-white border border-[#E4EAF3] rounded-2xl overflow-hidden flex flex-col">
          <div className="p-3.5 border-b border-[#E4EAF3] bg-[#F8FAFF]">
            <SmartFilterBar
              query={query}
              onQueryChange={setQuery}
              placeholder="Buscar por ID, motor, modelo ou resumo..."
              activeChip={filter}
              onChipChange={(v) => setFilter(v as typeof filter)}
              chips={[
                { value: 'all', label: 'Todas', count: tasks.length },
                { value: 'running', label: 'Ativas', count: totals.active },
                { value: 'completed', label: 'Concluídas', count: totals.completed },
                { value: 'failed', label: 'Falhas', count: totals.failed },
              ]}
              selectLabel="Filtrar por modelo"
              selectValue={modelFilter}
              onSelectChange={setModelFilter}
              selectOptions={modelOptions.length > 1 ? modelOptions : undefined}
              resultCount={filtered.length}
              totalCount={tasks.length}
            />
          </div>

          <div className="divide-y divide-[#E4EAF3] max-h-[420px] lg:max-h-[540px] overflow-y-auto">
            {filtered.length === 0 ? (
              <div className="p-8 text-center text-sm text-[#5A6B85]">
                Nenhuma execução encontrada para este filtro.
              </div>
            ) : (
              filtered.map((task) => {
                const isSelected = selected?.id === task.id
                const isRunning = task.state === 'queued' || task.state === 'running'
                return (
                  <button
                    key={task.id}
                    type="button"
                    onClick={() => onSelectTask(task.id)}
                    className={`w-full min-h-[60px] text-left px-4 py-3 transition-colors cursor-pointer cv-auto ${
                      isSelected ? 'bg-[#EEF4FF]' : 'hover:bg-[#F8FAFF]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold text-[#0B1B33] truncate">
                        {task.id}
                      </span>
                      <span
                        className={`font-mono text-[11px] font-semibold tabular-nums shrink-0 ${
                          task.status === 'SUCESSO'
                            ? 'text-[#16A34A]'
                            : isRunning
                              ? 'text-[#0A5CFF]'
                              : 'text-[#DC2626]'
                        }`}
                      >
                        {task.status}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-xs text-[#5A6B85]">
                      <span className="font-medium text-[#0047E0]">
                        {task.engine || task.tipo}
                      </span>
                      <span className="font-mono tabular-nums">
                        {task.modelo} · {(task.duracao_s || 0).toFixed(1)}s
                      </span>
                    </div>
                    {task.sumario && (
                      <div className="mt-1 text-xs text-[#5A6B85] truncate">{task.sumario}</div>
                    )}
                  </button>
                )
              })
            )}
          </div>
        </div>

        <div className="lg:col-span-7 bg-white border border-[#E4EAF3] rounded-2xl p-4 sm:p-5">
          {!selected ? (
            <div className="h-full min-h-[280px] flex flex-col items-center justify-center text-center text-[#5A6B85]">
              <Activity className="w-8 h-8 text-[#0A5CFF] mb-2 opacity-75" />
              <div className="text-sm font-medium text-[#0B1B33]">
                Selecione uma execução na lista
              </div>
              <p className="text-xs mt-1">
                Você verá passos ao vivo, motor usado, consumo de tokens e logs.
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-[#E4EAF3]">
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-base font-bold font-mono text-[#0B1B33]">
                      {selected.id}
                    </h3>
                    {selected.status === 'SUCESSO' ? (
                      <CheckCircle2 className="w-4 h-4 text-[#16A34A]" />
                    ) : selected.state === 'running' || selected.state === 'queued' ? (
                      <Clock className="w-4 h-4 text-[#0A5CFF]" />
                    ) : (
                      <XCircle className="w-4 h-4 text-[#DC2626]" />
                    )}
                  </div>
                  <div className="mt-1 text-xs text-[#5A6B85] flex flex-wrap gap-x-4 gap-y-1">
                    <span>
                      Motor:{' '}
                      <strong className="text-[#0B1B33]">
                        {selected.engine || selected.tipo}
                      </strong>
                    </span>
                    <span>
                      Modelo: <strong className="font-mono text-[#0B1B33]">{selected.modelo}</strong>
                    </span>
                    <span className="font-mono tabular-nums">
                      Duração: {(selected.duracao_s || 0).toFixed(1)}s
                    </span>
                  </div>
                </div>

                {(selected.state === 'running' || selected.state === 'queued') && (
                  <button
                    type="button"
                    onClick={() => onCancelTask(selected.id)}
                    className="min-h-[40px] inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#FEF2F2] hover:bg-[#FEE2E2] border border-[#FECACA] text-xs font-semibold text-[#DC2626] cursor-pointer"
                  >
                    <Square className="w-3 h-3 fill-current" />
                    Parar Tarefa
                  </button>
                )}
              </div>

              <div>
                <h4 className="text-xs font-semibold uppercase tracking-wider text-[#5A6B85] mb-2">
                  Linha do tempo de passos
                </h4>
                {selected.steps && selected.steps.length > 0 ? (
                  <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                    {selected.steps.map((st) => (
                      <div
                        key={`${st.step}-${st.timestamp}`}
                        className="p-3 rounded-xl border border-[#E4EAF3] bg-[#F8FAFF] flex items-start justify-between gap-3"
                      >
                        <div className="min-w-0 text-xs">
                          <div className="font-semibold text-[#0B1B33]">
                            <span className="font-mono text-[#0A5CFF] mr-1.5 tabular-nums">
                              Passo {st.step}
                            </span>
                            {st.acao}{' '}
                            {st.alvo && <span className="text-[#5A6B85] font-normal">→ {st.alvo}</span>}
                          </div>
                          {st.resultado && (
                            <div className="mt-1 font-mono text-[11px] text-[#5A6B85] whitespace-pre-wrap">
                              {st.resultado}
                            </div>
                          )}
                        </div>
                        {st.thumbnail && (
                          <img
                            src={mediaUrlWithToken(st.thumbnail, token)}
                            alt={`Passo ${st.step}`}
                            loading="lazy"
                            decoding="async"
                            className="w-20 h-14 object-cover rounded-lg border border-[#E4EAF3] shrink-0"
                          />
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="p-3 rounded-xl bg-[#F8FAFF] border border-[#E4EAF3] text-xs text-[#5A6B85]">
                    Execução direta em etapa única ou concluída antes da assinatura WebSocket.
                  </div>
                )}
              </div>

              {(selected.erro || selected.detalhes || selected.sumario) && (
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-[#5A6B85] mb-2">
                    Saída & Logs estruturados
                  </h4>
                  <pre className="p-3.5 rounded-xl bg-[#F8FAFF] border border-[#E4EAF3] font-mono text-xs text-[#0B1B33] whitespace-pre-wrap max-h-60 overflow-y-auto leading-relaxed">
                    {selected.erro ? `${selected.erro}\n\n${selected.detalhes || ''}` : selected.detalhes || selected.sumario}
                  </pre>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
