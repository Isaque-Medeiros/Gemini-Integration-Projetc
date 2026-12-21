import { Search, X } from 'lucide-react'

export interface FilterChipOption {
  value: string
  label: string
  count?: number
}

interface SmartFilterBarProps {
  query: string
  onQueryChange: (value: string) => void
  placeholder?: string
  chips?: FilterChipOption[]
  activeChip?: string
  onChipChange?: (value: string) => void
  selectLabel?: string
  selectValue?: string
  selectOptions?: Array<{ value: string; label: string }>
  onSelectChange?: (value: string) => void
  resultCount?: number
  totalCount?: number
  compact?: boolean
}

export function SmartFilterBar({
  query,
  onQueryChange,
  placeholder = 'Buscar...',
  chips,
  activeChip,
  onChipChange,
  selectLabel,
  selectValue,
  selectOptions,
  onSelectChange,
  resultCount,
  totalCount,
  compact = false,
}: SmartFilterBarProps) {
  const hasCount = typeof resultCount === 'number' && typeof totalCount === 'number'
  const showReset = Boolean(query.trim()) || (activeChip && activeChip !== 'all') || (selectValue && selectValue !== 'all' && selectValue !== 'recent')

  return (
    <div className={compact ? 'space-y-2' : 'space-y-2.5'}>
      <div className="flex flex-col sm:flex-row gap-2">
        <div className="relative flex-1 min-w-0">
          <Search className="w-4 h-4 text-[#5A6B85] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
            placeholder={placeholder}
            aria-label={placeholder}
            className={`w-full ${compact ? 'min-h-[38px]' : 'min-h-[42px]'} pl-9 pr-9 py-1.5 text-xs bg-white border border-[#DCE8FF] rounded-xl text-[#0B1B33] placeholder:text-[#7A8AA3] focus:outline-none focus:border-[#0A5CFF] focus:ring-2 focus:ring-[#0A5CFF]/15`}
          />
          {query && (
            <button
              type="button"
              onClick={() => onQueryChange('')}
              aria-label="Limpar busca"
              className="w-7 h-7 rounded-lg flex items-center justify-center text-[#5A6B85] hover:text-[#0B1B33] hover:bg-[#F4F7FC] absolute right-1.5 top-1/2 -translate-y-1/2 cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>

        {selectOptions && selectOptions.length > 0 && onSelectChange && (
          <select
            aria-label={selectLabel || 'Ordenar ou filtrar'}
            value={selectValue}
            onChange={(e) => onSelectChange(e.target.value)}
            className={`${compact ? 'min-h-[38px]' : 'min-h-[42px]'} text-xs font-semibold text-[#0B1B33] bg-white border border-[#DCE8FF] rounded-xl px-3 py-1.5 focus:outline-none focus:border-[#0A5CFF] shrink-0`}
          >
            {selectOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        )}
      </div>

      {(chips && chips.length > 0 && onChipChange) || hasCount ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {chips && chips.length > 0 && onChipChange ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {chips.map((chip) => {
                const active = activeChip === chip.value
                return (
                  <button
                    key={chip.value}
                    type="button"
                    onClick={() => onChipChange(chip.value)}
                    aria-pressed={active}
                    className={`${compact ? 'min-h-[34px] px-2.5' : 'min-h-[36px] px-3'} py-1 rounded-lg text-xs font-semibold transition-colors cursor-pointer inline-flex items-center gap-1.5 whitespace-nowrap ${
                      active
                        ? 'bg-[#0A5CFF] text-white'
                        : 'bg-white border border-[#E4EAF3] text-[#5A6B85] hover:text-[#0B1B33] hover:border-[#DCE8FF]'
                    }`}
                  >
                    <span>{chip.label}</span>
                    {typeof chip.count === 'number' && (
                      <span
                        className={`text-[10px] font-mono tabular-nums ${
                          active ? 'text-white/85' : 'text-[#7A8AA3]'
                        }`}
                      >
                        {chip.count}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          ) : (
            <span />
          )}

          {hasCount && (
            <div className="flex items-center gap-2 text-[11px] font-mono text-[#5A6B85] tabular-nums shrink-0">
              <span>
                {resultCount === totalCount
                  ? `${totalCount} ${totalCount === 1 ? 'item' : 'itens'}`
                  : `${resultCount} de ${totalCount}`}
              </span>
              {showReset && onChipChange && (
                <button
                  type="button"
                  onClick={() => {
                    onQueryChange('')
                    onChipChange('all')
                    if (onSelectChange && selectOptions?.some((o) => o.value === 'all')) {
                      onSelectChange('all')
                    }
                  }}
                  className="font-sans font-semibold text-[#0A5CFF] hover:underline cursor-pointer"
                >
                  Limpar
                </button>
              )}
            </div>
          )}
        </div>
      ) : null}
    </div>
  )
}
