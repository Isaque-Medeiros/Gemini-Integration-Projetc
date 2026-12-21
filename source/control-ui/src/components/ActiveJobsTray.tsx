import { useState } from 'react'
import { ChevronDown, ChevronUp, Cpu, Lock, Pause, Play, X } from 'lucide-react'
import type { BackgroundJob } from '../types'

interface ActiveJobsTrayProps {
  jobs: BackgroundJob[]
  onPause: (jobId: string) => void | Promise<void>
  onResume: (jobId: string) => void | Promise<void>
  onCancel: (jobId: string) => void | Promise<void>
}

const ACTIVE_STATUSES = new Set(['queued', 'running', 'paused'])

function statusLabel(status: string): string {
  switch (status) {
    case 'running':
      return 'Em execução'
    case 'paused':
      return 'Pausado'
    case 'queued':
      return 'Na fila'
    case 'completed':
      return 'Concluído'
    case 'failed':
      return 'Falhou'
    case 'cancelled':
      return 'Cancelado'
    case 'interrupted':
      return 'Interrompido'
    default:
      return status
  }
}

function lockLabel(resourceLock: string): string {
  if (!resourceLock || resourceLock === 'general') return 'Paralelo'
  if (resourceLock === 'screen') return 'Tela (exclusivo)'
  if (resourceLock.startsWith('browser:')) {
    return `Chrome: ${resourceLock.slice('browser:'.length)}`
  }
  if (resourceLock === 'self_perf') return 'Autodesempenho'
  if (resourceLock === 'code') return 'Código'
  if (resourceLock === 'research') return 'Pesquisa'
  return resourceLock
}

export function ActiveJobsTray({
  jobs,
  onPause,
  onResume,
  onCancel,
}: ActiveJobsTrayProps) {
  const [expanded, setExpanded] = useState(false)
  const activeJobs = jobs.filter((j) => ACTIVE_STATUSES.has(j.status))

  if (activeJobs.length === 0) {
    return null
  }

  return (
    <section
      aria-label="Tarefas em segundo plano"
      className="bg-white border border-[#DCE8FF] rounded-2xl overflow-hidden shrink-0"
    >
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        aria-expanded={expanded}
        aria-label={
          expanded
            ? 'Recolher tarefas em segundo plano'
            : 'Expandir tarefas em segundo plano'
        }
        className="w-full min-h-[44px] px-4 py-2 flex items-center justify-between gap-3 hover:bg-[#F8FAFF] transition-colors cursor-pointer"
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="w-7 h-7 rounded-xl bg-[#EEF4FF] text-[#0A5CFF] flex items-center justify-center shrink-0">
            <Cpu className="w-4 h-4" />
          </span>
          <div className="text-left min-w-0">
            <div className="text-xs font-semibold text-[#0B1B33] truncate">
              {activeJobs.length === 1
                ? '1 tarefa em segundo plano'
                : `${activeJobs.length} tarefas em segundo plano`}
            </div>
            <div className="text-[11px] text-[#5A6B85] truncate">
              {activeJobs[0].title}
              {activeJobs.length > 1 ? ` e mais ${activeJobs.length - 1}` : ''}
            </div>
          </div>
        </div>
        <span className="text-[#5A6B85] shrink-0">
          {expanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </span>
      </button>

      {expanded && (
        <div className="border-t border-[#E4EAF3] divide-y divide-[#EEF2F7] max-h-60 overflow-y-auto">
          {activeJobs.map((job) => {
            const isPaused = job.status === 'paused'
            const pct = Math.max(0, Math.min(100, Math.round(job.progress || 0)))
            return (
              <div
                key={job.id}
                className="px-4 py-3 flex items-center justify-between gap-3"
              >
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-[#0B1B33] truncate">
                      {job.title}
                    </span>
                    <span className="text-[11px] font-mono text-[#0A5CFF] tabular-nums">
                      {pct}%
                    </span>
                  </div>
                  <div className="h-1.5 w-full bg-[#EEF4FF] rounded-full overflow-hidden">
                    <div
                      className={`h-full transition-all duration-200 ${
                        isPaused ? 'bg-[#D97706]' : 'bg-[#0A5CFF]'
                      }`}
                      style={{ width: `${Math.max(4, pct)}%` }}
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-[#5A6B85]">
                    <span>{job.stage || statusLabel(job.status)}</span>
                    <span className="inline-flex items-center gap-1">
                      {job.exclusive_lock && <Lock className="w-3 h-3 text-[#D97706]" />}
                      {lockLabel(job.resource_lock)}
                    </span>
                  </div>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {isPaused ? (
                    <button
                      type="button"
                      onClick={() => void onResume(job.id)}
                      aria-label={`Retomar ${job.title}`}
                      className="min-w-[36px] min-h-[36px] rounded-xl border border-[#DCE8FF] bg-[#EEF4FF] hover:bg-[#DCE8FF] text-[#0A5CFF] flex items-center justify-center cursor-pointer"
                    >
                      <Play className="w-3.5 h-3.5" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void onPause(job.id)}
                      aria-label={`Pausar ${job.title}`}
                      className="min-w-[36px] min-h-[36px] rounded-xl border border-[#E4EAF3] bg-white hover:bg-[#F8FAFF] text-[#5A6B85] flex items-center justify-center cursor-pointer"
                    >
                      <Pause className="w-3.5 h-3.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void onCancel(job.id)}
                    aria-label={`Cancelar ${job.title}`}
                    className="min-w-[36px] min-h-[36px] rounded-xl border border-[#FECACA] bg-[#FEF2F2] hover:bg-[#FEE2E2] text-[#DC2626] flex items-center justify-center cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
