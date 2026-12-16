import { useId, useState } from 'react'

export type ClimoMascotMood = 'idle' | 'happy' | 'thinking' | 'listening' | 'speaking' | 'alert'

interface ClimoMascotProps {
  mood?: ClimoMascotMood
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl'
  interactive?: boolean
  label?: string
  className?: string
}

const SIZE_PX: Record<NonNullable<ClimoMascotProps['size']>, number> = {
  xs: 28,
  sm: 36,
  md: 46,
  lg: 64,
  xl: 88,
}

export function ClimoMascot({
  mood = 'idle',
  size = 'md',
  interactive = true,
  label = 'Climo',
  className = '',
}: ClimoMascotProps) {
  const uid = useId().replace(/:/g, '')
  const [tapHappy, setTapHappy] = useState(false)
  const px = SIZE_PX[size]
  const effectiveMood: ClimoMascotMood = tapHappy ? 'happy' : mood

  const floatClass =
    effectiveMood === 'thinking'
      ? 'climo-float-thinking'
      : effectiveMood === 'happy'
        ? 'climo-float-happy'
        : 'climo-float-idle'

  const triggerJoy = () => {
    if (!interactive) return
    setTapHappy(true)
    window.setTimeout(() => setTapHappy(false), 1200)
  }

  return (
    <span
      role={interactive ? 'button' : 'img'}
      tabIndex={interactive ? 0 : undefined}
      aria-label={label}
      onClick={interactive ? triggerJoy : undefined}
      onKeyDown={
        interactive
          ? (e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                triggerJoy()
              }
            }
          : undefined
      }
      style={{ width: px, height: px }}
      className={`inline-flex items-center justify-center shrink-0 select-none ${
        interactive ? 'cursor-pointer active:scale-95 transition-transform focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A5CFF]/40 rounded-2xl' : ''
      } ${className}`}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 64 64"
        width={px}
        height={px}
        className={`${floatClass} drop-shadow-[0_6px_14px_rgba(10,92,255,0.22)]`}
        aria-hidden="true"
      >
        <defs>
          <linearGradient
            id={`tile-${uid}`}
            x1="8"
            y1="4"
            x2="56"
            y2="60"
            gradientUnits="userSpaceOnUse"
          >
            <stop offset="0" stopColor="#0A5CFF" />
            <stop offset=".52" stopColor="#2596FF" />
            <stop offset="1" stopColor="#49D6FF" />
          </linearGradient>
          <radialGradient
            id={`shine-${uid}`}
            cx="0"
            cy="0"
            r="1"
            gradientUnits="userSpaceOnUse"
            gradientTransform="translate(10 4) rotate(45) scale(48)"
          >
            <stop stopColor="#FFF" stopOpacity=".38" />
            <stop offset="1" stopColor="#FFF" stopOpacity="0" />
          </radialGradient>
          <clipPath id={`clip-${uid}`}>
            <rect x="2" y="2" width="60" height="60" rx="17" />
          </clipPath>
        </defs>

        {/* Base squircle azul Climo */}
        <rect x="2" y="2" width="60" height="60" rx="17" fill={`url(#tile-${uid})`} />
        <rect
          x="2"
          y="2"
          width="60"
          height="60"
          rx="17"
          fill={`url(#shine-${uid})`}
          clipPath={`url(#clip-${uid})`}
        />
        <rect
          x="2.75"
          y="2.75"
          width="58.5"
          height="58.5"
          rx="16.25"
          fill="none"
          stroke="#FFF"
          strokeOpacity=".3"
          strokeWidth="1.5"
        />

        {/* Bochechas rosadas suaves no modo feliz */}
        {effectiveMood === 'happy' && (
          <g opacity="0.28" fill="#FFFFFF">
            <ellipse cx="16.5" cy="36.5" rx="4.2" ry="2.4" />
            <ellipse cx="47.5" cy="36.5" rx="4.2" ry="2.4" />
          </g>
        )}

        {/* Olhinhos expressivos */}
        <g className={effectiveMood === 'thinking' ? 'climo-eyes-look' : ''}>
          {effectiveMood === 'happy' ? (
            <g fill="none" stroke="#FFFFFF" strokeWidth="4" strokeLinecap="round">
              <path d="M18.5 29.5 Q23 23.5 27.5 29.5" />
              <path d="M36.5 29.5 Q41 23.5 45.5 29.5" />
            </g>
          ) : effectiveMood === 'alert' ? (
            <g>
              <line
                x1="18"
                y1="22"
                x2="27"
                y2="24.5"
                stroke="#FFFFFF"
                strokeWidth="2.4"
                strokeLinecap="round"
              />
              <line
                x1="46"
                y1="22"
                x2="37"
                y2="24.5"
                stroke="#FFFFFF"
                strokeWidth="2.4"
                strokeLinecap="round"
              />
              <rect x="19.5" y="26" width="6.5" height="9" rx="3.25" fill="#FFFFFF" />
              <rect x="38" y="26" width="6.5" height="9" rx="3.25" fill="#FFFFFF" />
            </g>
          ) : (
            <g className="climo-eye-blink">
              {/* Olho esquerdo */}
              <rect
                x="19"
                y={effectiveMood === 'listening' ? '22.5' : '23.5'}
                width="7.2"
                height={effectiveMood === 'listening' ? '12.5' : '11'}
                rx="3.6"
                fill="#FFFFFF"
              />
              <circle cx="21.4" cy="26.5" r="1.4" fill="#0A5CFF" opacity="0.5" />

              {/* Olho direito */}
              <rect
                x="37.8"
                y={effectiveMood === 'listening' ? '22.5' : '23.5'}
                width="7.2"
                height={effectiveMood === 'listening' ? '12.5' : '11'}
                rx="3.6"
                fill="#FFFFFF"
              />
              <circle cx="40.2" cy="26.5" r="1.4" fill="#0A5CFF" opacity="0.5" />
            </g>
          )}
        </g>

        {/* Boquinha sorridente / expressiva */}
        {effectiveMood === 'happy' ? (
          <path
            d="M23.5 39 Q32 48 40.5 39"
            fill="none"
            stroke="#FFFFFF"
            strokeWidth="3.6"
            strokeLinecap="round"
          />
        ) : effectiveMood === 'speaking' ? (
          <ellipse
            cx="32"
            cy="42"
            rx="5.2"
            ry="3.6"
            fill="#FFFFFF"
            className="climo-mouth-talk"
          />
        ) : effectiveMood === 'listening' ? (
          <circle cx="32" cy="42" r="3.2" fill="#FFFFFF" />
        ) : effectiveMood === 'thinking' ? (
          <path
            d="M27.5 42.5 Q32 40.8 36.5 42.5"
            fill="none"
            stroke="#FFFFFF"
            strokeWidth="3.2"
            strokeLinecap="round"
          />
        ) : effectiveMood === 'alert' ? (
          <path
            d="M26 43.5 Q32 40 38 43.5"
            fill="none"
            stroke="#FFFFFF"
            strokeWidth="3.2"
            strokeLinecap="round"
          />
        ) : (
          <path
            d="M25 40 Q32 46 39 40"
            fill="none"
            stroke="#FFFFFF"
            strokeWidth="3.4"
            strokeLinecap="round"
          />
        )}

        {/* Brilho assinatura Climo no canto superior direito */}
        <path
          d="M50.5 9.2c.5 3 1.6 4.1 4.6 4.6-3 .5-4.1 1.6-4.6 4.6-.5-3-1.6-4.1-4.6-4.6 3-.5 4.1-1.6 4.6-4.6Z"
          fill="#FFFFFF"
          className="climo-sparkle-anim"
        />
      </svg>
    </span>
  )
}
