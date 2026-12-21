import { useId, useState } from 'react'

export type ClimoMascotMood = 'idle' | 'happy' | 'thinking' | 'listening' | 'speaking' | 'alert'

export interface ClimoMascotGaze {
  x: number
  y: number
}

interface ClimoMascotProps {
  mood?: ClimoMascotMood
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl'
  interactive?: boolean
  label?: string
  className?: string
  /** Direção normalizada do olhar (-1..1), ex.: seguindo o cursor de digitação ao vivo. */
  gaze?: ClimoMascotGaze
  /** Nível de amplitude do microfone (0..1) para pulsar a orelhinha no modo listening. */
  audioLevel?: number
  /** Exibe orelhinha mesmo fora do modo listening se o usuário quiser pré-visualizar. */
  showEar?: boolean
}

const SIZE_PX: Record<NonNullable<ClimoMascotProps['size']>, number> = {
  xs: 28,
  sm: 36,
  md: 46,
  lg: 64,
  xl: 88,
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v))
}

export function ClimoMascot({
  mood = 'idle',
  size = 'md',
  interactive = true,
  label = 'Climo',
  className = '',
  gaze,
  audioLevel = 0,
  showEar = false,
}: ClimoMascotProps) {
  const uid = useId().replace(/:/g, '')
  const [tapHappy, setTapHappy] = useState(false)
  const px = SIZE_PX[size]
  const effectiveMood: ClimoMascotMood = tapHappy ? 'happy' : mood
  const earVisible = effectiveMood === 'listening' || showEar

  const safeLevel = clamp(Number.isFinite(audioLevel) ? audioLevel : 0, 0, 1)
  const gx = clamp(gaze?.x ?? 0, -1, 1)
  const gy = clamp(gaze?.y ?? 0, -1, 1)

  // Deslocamento suave das pupilas/olhos acompanhando digitação (apenas compositor GPU)
  const eyeOffsetX = gx * 3.1
  const eyeOffsetY = gy * 2.2
  const pupilOffsetX = gx * 1.4
  const pupilOffsetY = gy * 1.2
  const hasGaze = Math.abs(gx) > 0.02 || Math.abs(gy) > 0.02

  // Escalas orgânicas da orelhinha e das ondas sonoras conforme volume do microfone
  const earScale = 1 + safeLevel * 0.14
  const wave1Scale = 0.72 + safeLevel * 0.52
  const wave2Scale = 0.62 + safeLevel * 0.72
  const wave1Opacity = 0.45 + safeLevel * 0.55
  const wave2Opacity = 0.2 + safeLevel * 0.75

  const floatClass =
    effectiveMood === 'thinking'
      ? 'climo-float-thinking'
      : effectiveMood === 'happy'
        ? 'climo-float-happy'
        : effectiveMood === 'listening'
          ? 'climo-float-listening'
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
      data-mood={effectiveMood}
      data-ear={earVisible ? 'on' : 'off'}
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
        interactive
          ? 'cursor-pointer active:scale-95 transition-transform focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A5CFF]/40 rounded-2xl'
          : ''
      } ${className}`}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 64 64"
        width={px}
        height={px}
        overflow="visible"
        className={`${floatClass} climo-mascot-svg`}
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
          <linearGradient
            id={`ear-${uid}`}
            x1="0"
            y1="0"
            x2="1"
            y2="1"
          >
            <stop offset="0" stopColor="#49D6FF" />
            <stop offset="1" stopColor="#0A5CFF" />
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

        {/* Orelhinha animada que aparece e pulsa quando o Climo está ouvindo áudio */}
        {earVisible && (
          <g
            className="climo-ear-pop"
            style={{
              transformBox: 'fill-box',
              transformOrigin: 'left center',
              transform: `scale(${earScale.toFixed(3)})`,
              transition: 'transform 70ms ease-out',
            }}
          >
            {/* Concha externa da orelhinha */}
            <path
              d="M58 23.5 C66.2 21.5 69.5 28.5 66.5 36.2 C64.2 41.8 59.5 42.5 57.5 39.2 Z"
              fill={`url(#ear-${uid})`}
              stroke="#FFFFFF"
              strokeWidth="1.6"
              strokeLinejoin="round"
            />
            {/* Interior estilizado da orelhinha */}
            <path
              d="M60.2 27.6 C63.8 27 65 30.8 63.3 34.4 C62.3 36.5 60.5 36.7 59.7 35.4"
              fill="none"
              stroke="#FFFFFF"
              strokeWidth="1.8"
              strokeLinecap="round"
              opacity="0.92"
            />
            {/* Ondas sonoras pulsando conforme o volume real do microfone */}
            <path
              d="M70.5 25.5 C73.2 29.2 73.2 34.8 70.5 38.5"
              fill="none"
              stroke="#0A5CFF"
              strokeWidth="2.2"
              strokeLinecap="round"
              style={{
                transformBox: 'fill-box',
                transformOrigin: 'left center',
                transform: `scaleY(${wave1Scale.toFixed(3)})`,
                opacity: wave1Opacity,
                transition: 'transform 65ms ease-out, opacity 65ms ease-out',
              }}
            />
            <path
              d="M74.8 22.5 C78.6 28 78.6 36 74.8 41.5"
              fill="none"
              stroke="#49D6FF"
              strokeWidth="2"
              strokeLinecap="round"
              style={{
                transformBox: 'fill-box',
                transformOrigin: 'left center',
                transform: `scaleY(${wave2Scale.toFixed(3)})`,
                opacity: wave2Opacity,
                transition: 'transform 65ms ease-out, opacity 65ms ease-out',
              }}
            />
          </g>
        )}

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

        {/* Bochechas suaves no modo feliz ou ouvindo */}
        {(effectiveMood === 'happy' || effectiveMood === 'listening') && (
          <g opacity={effectiveMood === 'happy' ? '0.3' : '0.18'} fill="#FFFFFF">
            <ellipse cx="16.5" cy="36.5" rx="4.2" ry="2.4" />
            <ellipse cx="47.5" cy="36.5" rx="4.2" ry="2.4" />
          </g>
        )}

        {/* Olhinhos expressivos com tracking ao vivo (gaze) */}
        <g
          className={effectiveMood === 'thinking' && !hasGaze ? 'climo-eyes-look' : ''}
          style={{
            transform: `translate(${eyeOffsetX.toFixed(2)}px, ${eyeOffsetY.toFixed(2)}px)`,
            transition: 'transform 110ms cubic-bezier(0.22, 1, 0.36, 1)',
          }}
        >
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
              <circle
                cx={22.6 + pupilOffsetX}
                cy={27.8 + pupilOffsetY}
                r="1.65"
                fill="#0A5CFF"
                opacity="0.58"
                style={{ transition: 'cx 90ms ease-out, cy 90ms ease-out' }}
              />

              {/* Olho direito */}
              <rect
                x="37.8"
                y={effectiveMood === 'listening' ? '22.5' : '23.5'}
                width="7.2"
                height={effectiveMood === 'listening' ? '12.5' : '11'}
                rx="3.6"
                fill="#FFFFFF"
              />
              <circle
                cx={41.4 + pupilOffsetX}
                cy={27.8 + pupilOffsetY}
                r="1.65"
                fill="#0A5CFF"
                opacity="0.58"
                style={{ transition: 'cx 90ms ease-out, cy 90ms ease-out' }}
              />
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
          <circle
            cx="32"
            cy="42.2"
            r={2.9 + safeLevel * 1.15}
            fill="#FFFFFF"
            style={{ transition: 'r 70ms ease-out' }}
          />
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
