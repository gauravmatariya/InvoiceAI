export function BrandMark({
  compact = false,
  size = 28,
}: {
  compact?: boolean;
  size?: number;
}) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '10px',
      }}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 36 36"
        fill="none"
        aria-hidden="true"
        style={{ flexShrink: 0 }}
      >
        <rect width="36" height="36" rx="9" fill="#10213B" />
        <rect
          x="8.5"
          y="6.5"
          width="14"
          height="18"
          rx="2.5"
          fill="#4845D6"
          fillOpacity="0.28"
          stroke="#9AA5FF"
          strokeWidth="1.5"
        />
        <rect
          x="13.5"
          y="10.5"
          width="14"
          height="18.5"
          rx="2.5"
          fill="#FFFFFF"
          stroke="#4845D6"
          strokeWidth="1.6"
        />
        <path
          d="M17.2 19.6L19.8 22.2L24.5 16.5"
          stroke="#08794F"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      {!compact && (
        <span style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.1 }}>
          <span
            style={{
              fontWeight: 700,
              fontSize: '15.5px',
              letterSpacing: '-0.02em',
              color: 'var(--ink-primary)',
            }}
          >
            Invoice<span style={{ color: 'var(--accent-indigo)' }}>AI</span>
          </span>
          <span
            style={{
              fontSize: '10.5px',
              fontWeight: 500,
              color: 'var(--ink-secondary)',
              letterSpacing: '0.02em',
            }}
          >
            Exception Desk
          </span>
        </span>
      )}
    </span>
  );
}
