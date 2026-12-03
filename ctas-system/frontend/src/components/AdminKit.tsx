import { ReactNode } from 'react'

/** 系统管理类看板共用的小部件（管理控制台、大模型资源）：与审理统计面板同一套卡片 / 指标样式。 */

export function Panel({ icon, title, extra, children, pad = true, className = '' }: {
  icon?: ReactNode; title: ReactNode; extra?: ReactNode; children: ReactNode; pad?: boolean; className?: string
}) {
  return (
    <section className={`cx-card cx-adm-panel ${className}`}>
      <div className="cx-card-head"><span className="cx-adm-panel-title">{icon}{title}</span>{extra}</div>
      <div style={pad ? { padding: '0 14px 14px' } : undefined}>{children}</div>
    </section>
  )
}

export function Kpi({ icon, label, value, unit, foot, tone, onClick }: {
  icon?: ReactNode; label: string; value: ReactNode; unit?: string; foot?: ReactNode
  tone?: 'warn' | 'danger' | 'ok'; onClick?: () => void
}) {
  return (
    <div className={`cx-card cx-kpi${tone ? ` ${tone}` : ''}`} onClick={onClick} style={onClick ? undefined : { cursor: 'default' }}>
      <div className="cx-kpi-label">{icon}{label}</div>
      <div className="cx-kpi-value">{value}{unit && value !== '—' && <span className="cx-kpi-unit">{unit}</span>}</div>
      <div className="cx-kpi-foot">{foot || ' '}</div>
    </div>
  )
}

export const num = (v: number | null | undefined) => (v === null || v === undefined ? '—' : v.toLocaleString('zh-CN'))
export const pct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v}`)

export function bytes(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let n = v
  let i = 0
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i += 1 }
  return `${n >= 100 || i === 0 ? n.toFixed(0) : n.toFixed(2)} ${u[i]}`
}

export function ms(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  return v >= 10000 ? `${(v / 1000).toFixed(1)} s` : `${v.toLocaleString('zh-CN')} ms`
}
