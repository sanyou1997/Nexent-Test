import { ReactNode, useCallback, useEffect, useState } from 'react'
import { Alert, Button, Empty, Segmented, Skeleton, Space, Table, Tag, Tooltip, message } from 'antd'
import {
  ApartmentOutlined, AuditOutlined, BarChartOutlined, CheckCircleOutlined, ClockCircleOutlined, DatabaseOutlined, EyeOutlined,
  FieldTimeOutlined, FileDoneOutlined, HistoryOutlined, LineChartOutlined, RedoOutlined, ReloadOutlined, RightOutlined,
  RollbackOutlined, WarningOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { api, errMsg } from '../api/client'
import { useAuth } from '../auth'
import PageHeader from '../components/PageHeader'
import { BarChart, LineTrend, StatTile } from '../components/StatCharts'

/** 审理统计面板：审理态势、时限预警、办理效能、材料完整度、申诉复查、历史审理文书。
 *  只给案件审理室与委领导（平台管理员）查看，口径由 /api/trial-dashboard 统一计算；样式与平台其他页面同一套。 */

interface KV { key: string; count: number }
interface Focus { id: number; title: string; status: string; overdue: boolean; attention: boolean; missing: string[]; due_at: string }
interface Dash {
  readonly: boolean; generated_at: string; due_days: number
  kpi: Record<string, number>
  efficiency: {
    closed: number; avg_days: number | null; on_time_rate: number | null; return_rate: number | null
    interview_rate: number | null; execution_closed_rate: number | null
  }
  by_status: KV[]; by_accept: KV[]; by_problem: KV[]; by_transfer: KV[]; by_rank: KV[]
  monthly: { month: string; created: number; accepted: number; concluded: number }[]
  materials: { total: number; ocr_done: number; complete: number; complete_rate: number | null; required_total: number; missing_by_category: KV[] }
  appeals: { total: number; by_status: KV[]; overdue: number; by_conclusion: KV[]; correction_rate: number | null }
  focus: Focus[]; focus_total: number
}

// 办理阶段按流程先后排列；分支状态（暂缓、不予受理、退回）排在后面
const STAGES = ['待阅卷', '审理中', '已报告', '已定稿', '已执行']
const BRANCHES = ['暂缓受理', '不予受理', '退回补充调查']
const SERIES = [
  { key: 'created', label: '建档', color: '#1d4ed8' },
  { key: 'accepted', label: '受理', color: '#0f8f7f' },
  { key: 'concluded', label: '定稿', color: '#b7791f' },
]
const rate = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${v}%`)

function Panel({ icon, title, extra, children, pad = true }: { icon?: ReactNode; title: ReactNode; extra?: ReactNode; children: ReactNode; pad?: boolean }) {
  return (
    <section className="cx-card cx-td-panel">
      <div className="cx-card-head"><span>{icon} {title}</span>{extra}</div>
      <div style={pad ? { padding: '0 14px 14px' } : undefined}>{children}</div>
    </section>
  )
}

function Kpi({ icon, label, value, unit, foot, tone, onClick }: {
  icon: ReactNode; label: string; value: ReactNode; unit?: string; foot?: ReactNode; tone?: 'warn' | 'danger'; onClick?: () => void
}) {
  return (
    <div className={`cx-card cx-kpi${tone ? ` ${tone}` : ''}`} onClick={onClick} style={onClick ? undefined : { cursor: 'default' }}>
      <div className="cx-kpi-label">{icon}{label}</div>
      <div className="cx-kpi-value">{value}{unit && value !== '—' && <span className="cx-kpi-unit">{unit}</span>}</div>
      <div className="cx-kpi-foot">{foot || ' '}</div>
    </div>
  )
}

const top = (rows: any[] | undefined, n = 8): KV[] => (rows || []).filter((x) => x.count > 0)
  .map((x) => ({ key: String(x.key || '未标注'), count: x.count })).sort((a, b) => b.count - a.count).slice(0, n)

export default function TrialDashboard() {
  const nav = useNavigate()
  const { user, can } = useAuth()
  const [d, setD] = useState<Dash | null>(null)
  const [err, setErr] = useState('')
  const [hist, setHist] = useState<any>(null)
  const [review, setReview] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [mode, setMode] = useState<'chart' | 'table'>('chart')
  const history = can('historical-reports')

  const load = useCallback((manual = false) => {
    setLoading(true)
    const jobs: Promise<any>[] = [api.get('/trial-dashboard').then(({ data }) => { setD(data); setErr('') }).catch((e) => setErr(errMsg(e)))]
    if (history) {
      jobs.push(api.get('/historical-reports/stats/dimensions').then(({ data }) => setHist(data)).catch(() => setHist(null)))
      jobs.push(api.get('/historical-reports/quality-report').then(({ data }) => setReview(data?.need_review_count ?? 0)).catch(() => setReview(null)))
    }
    Promise.all(jobs).then(() => { if (manual) message.success('已刷新') }).finally(() => setLoading(false))
  }, [history])
  useEffect(() => { load() }, [load])
  useEffect(() => { const id = window.setInterval(() => load(), 60000); return () => window.clearInterval(id) }, [load])

  const ro = !!(d?.readonly || user?.trial_readonly)
  const k = d?.kpi || {}
  const e = d?.efficiency
  const open = (k.pending ?? 0) + (k.in_trial ?? 0) + (k.reported ?? 0)
  const done = (k.done ?? 0) + (k.executed ?? 0)
  const count = (s: string) => d?.by_status.find((x) => x.key === s)?.count ?? 0
  const branches = BRANCHES.filter((s) => count(s) > 0)
  const mat = d?.materials
  const matRate = mat?.complete_rate ?? 0
  const ledger = (qs = '') => nav(`/trials${qs}`)
  const link = (text: string, to: string) => <button className="cx-link" onClick={() => nav(to)}>{text} <RightOutlined /></button>

  return (
    <div className="cx-td">
      <PageHeader icon={<BarChartOutlined />} title="审理统计面板"
        subtitle={d ? `统计于 ${d.generated_at.slice(0, 16)}，不含已归档${k.archived ? `（${k.archived} 项）` : ''}。仅案件审理室与委领导可见。` : '审理态势、时限、效能与材料完整度。仅案件审理室与委领导可见。'}
        extra={<Space wrap>
          {ro && <Tag color="gold" icon={<EyeOutlined />}>只读查看</Tag>}
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => load(true)}>刷新</Button>
          {can('trial-data') && <Button icon={<DatabaseOutlined />} onClick={() => nav('/trial-data')}>数据管理</Button>}
          <Button type="primary" icon={<FileDoneOutlined />} onClick={() => ledger()}>审理台账</Button>
        </Space>} />

      {err && <Alert type="error" showIcon message={`统计数据加载失败：${err}`} action={<Button size="small" onClick={() => load()}>重试</Button>} />}
      {!d && !err && <div className="cx-card" style={{ padding: 20 }}><Skeleton active paragraph={{ rows: 6 }} /></div>}

      {d && (
        <>
          <div className="cx-kpis cx-td-kpis">
            <Kpi icon={<FileDoneOutlined />} label="审理事项" value={k.total ?? 0} unit="项" foot={`在办 ${open} · 办结 ${done}`} onClick={() => ledger()} />
            <Kpi icon={<WarningOutlined />} label="超期" value={k.overdue ?? 0} unit="项" tone={k.overdue ? 'danger' : undefined} foot={k.overdue ? '须尽快办理' : '无超期'} onClick={() => ledger('?overdue=1')} />
            <Kpi icon={<ClockCircleOutlined />} label="临期" value={k.attention ?? 0} unit="项" tone={k.attention ? 'warn' : undefined} foot="5 日内到期" onClick={() => ledger()} />
            <Kpi icon={<FieldTimeOutlined />} label="平均审理时长" value={e?.avg_days ?? '—'} unit="天" foot={e?.closed ? `${e.closed} 件已定稿` : '尚无已定稿'} />
            <Kpi icon={<CheckCircleOutlined />} label="按期办结率" value={e?.on_time_rate ?? '—'} unit="%" foot={`受理起 ${d.due_days} 日内`} />
            <Kpi icon={<RollbackOutlined />} label="退回补证率" value={e?.return_rate ?? '—'} unit="%" foot={k.returned ? `${k.returned} 件退回` : '无退回'} />
            <Kpi icon={<RedoOutlined />} label="申诉复查" value={k.appeals ?? 0} unit="件" foot={`在办 ${k.appeals_open ?? 0} · 超期 ${d.appeals.overdue}`} tone={d.appeals.overdue ? 'warn' : undefined} onClick={() => nav('/trials?view=appeal')} />
          </div>

          <Panel icon={<AuditOutlined />} title="办理阶段" extra={<span className="cx-muted">点击进入对应台账</span>}>
            <div className="cx-td-stages">
              {STAGES.map((s) => (
                <button key={s} className="cx-td-stage" onClick={() => ledger(`?status=${encodeURIComponent(s)}`)}>
                  <span className="cx-td-stage-num">{count(s)}</span><span className="cx-td-stage-label">{s}</span>
                </button>
              ))}
              {branches.map((s) => (
                <button key={s} className="cx-td-stage branch" onClick={() => ledger(`?status=${encodeURIComponent(s)}`)}>
                  <span className="cx-td-stage-num">{count(s)}</span><span className="cx-td-stage-label">{s}</span>
                </button>
              ))}
            </div>
          </Panel>

          <div className="cx-td-grid wide">
            <div className="cx-dash-col">
            <Panel pad={false} icon={<WarningOutlined />} title={<>需关注事项<Tag className="cx-tag-soft" style={{ marginLeft: 8 }}>{d.focus_total}</Tag></>} extra={link('审理台账', '/trials')}>
              {!d.focus.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有超期、临期或材料缺项的事项" style={{ padding: '10px 0 20px' }} />
                : d.focus.map((r) => (
                  <div key={r.id} className="cx-todo-item" onClick={() => ledger(`?open=${r.id}`)}>
                    <div className="cx-todo-main">
                      <div className="cx-todo-title">{r.title}</div>
                      <div className="cx-todo-sub">
                        <span>{r.status}</span><span>{r.due_at ? `期限 ${r.due_at}` : '未受理'}</span>
                        {r.missing.length > 0 && <Tooltip title={r.missing.join('、')}><span>缺 {r.missing.length} 类必备材料</span></Tooltip>}
                      </div>
                    </div>
                    <div className="cx-todo-reasons">
                      {r.overdue && <Tag color="red" icon={<WarningOutlined />}>超期</Tag>}
                      {r.attention && <Tag color="orange" icon={<ClockCircleOutlined />}>临期</Tag>}
                      {r.missing.length > 0 && <Tag>缺材料</Tag>}
                    </div>
                  </div>
                ))}
            </Panel>
            <Panel icon={<LineChartOutlined />} title="近 12 个月建档、受理、定稿（项）"
              extra={<Segmented size="small" value={mode} onChange={(v) => setMode(v as any)} options={[{ label: '图', value: 'chart' }, { label: '表', value: 'table' }]} />}>
              {!k.total ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无审理事项" />
                : mode === 'chart'
                  ? <LineTrend labels={d.monthly.map((m) => m.month)} series={SERIES.map((s) => ({ ...s, values: d.monthly.map((m) => (m as any)[s.key]) }))} height={300} />
                  : <Table size="small" rowKey="month" pagination={false} scroll={{ y: 300 }} dataSource={[...d.monthly].reverse()}
                    columns={[{ title: '月份', dataIndex: 'month' }, ...SERIES.map((s) => ({ title: s.label, dataIndex: s.key, align: 'right' as const }))]} />}
            </Panel>
            </div>
            <div className="cx-dash-col">
              <Panel icon={<ApartmentOutlined />} title="送审材料" extra={can('ctas-materials') ? link('送审材料', '/ctas-materials') : undefined}>
                <div className="cx-td-meter-row">
                  <span className="cx-td-meter-num">{rate(mat?.complete_rate)}</span>
                  <span className="cx-muted">必备材料齐备率，{mat?.complete ?? 0}/{k.total ?? 0} 项</span>
                </div>
                <div className="cx-td-meter" role="img" aria-label={`齐备率 ${matRate}%`}><i style={{ width: `${matRate}%` }} /></div>
                <div className="cx-muted" style={{ marginTop: 8 }}>共 {mat?.total ?? 0} 份材料，已识别 {mat?.ocr_done ?? 0} 份</div>
                {!!mat?.missing_by_category.length && (
                  <div style={{ marginTop: 10 }}>
                    <div className="cx-td-sub">在办事项缺少的必备材料（项）</div>
                    <BarChart data={mat.missing_by_category} />
                  </div>
                )}
              </Panel>
              <Panel icon={<CheckCircleOutlined />} title="程序与执行">
                <div className="cx-td-tiles">
                  <StatTile label="见面谈话完成率" value={rate(e?.interview_rate)} />
                  <StatTile label="执行报结率" value={rate(e?.execution_closed_rate)} />
                  <StatTile label="申诉纠错率" value={rate(d.appeals.correction_rate)} />
                  <StatTile label="申诉超期" value={d.appeals.overdue} suffix="件" color={d.appeals.overdue ? '#b91c1c' : undefined} />
                </div>
              </Panel>
              <Panel icon={<AuditOutlined />} title="受理决定（项）"><BarChart data={d.by_accept} /></Panel>
            </div>
          </div>

          <div className="cx-td-grid three">
            <Panel icon={<BarChartOutlined />} title="问题性质（项）"><BarChart data={d.by_problem.slice(0, 8)} /></Panel>
            <Panel icon={<BarChartOutlined />} title="移送部门（项）"><BarChart data={d.by_transfer.slice(0, 8)} /></Panel>
            <Panel icon={<BarChartOutlined />} title="被审查调查人职级（项）"><BarChart data={d.by_rank.slice(0, 8)} /></Panel>
          </div>

          {history && (
            <Panel icon={<HistoryOutlined />} title={<>历史审理文书<span className="cx-td-note">共 {hist?.total ?? 0} 份，涉及 {hist?.amount_total ?? 0} 万元{review ? `，待补录 ${review} 份` : ''}</span></>} extra={link('历史报告库', '/historical-reports')}>
              {!hist?.total ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={ro ? '尚未导入历史审理文书' : '尚未导入历史审理文书，可在历史报告库批量导入'} />
                : (
                  <div className="cx-td-hist">
                    <div><div className="cx-td-sub">年度（份）</div><BarChart data={(hist.by_year || []).map((x: any) => ({ key: String(x.key), count: x.count }))} /></div>
                    <div><div className="cx-td-sub">地区（份）</div><BarChart data={top(hist.by_region)} /></div>
                    <div><div className="cx-td-sub">问题类别（份）</div><BarChart data={top(hist.by_problem)} /></div>
                    <div><div className="cx-td-sub">严重程度（份）</div><BarChart data={top(hist.by_severity)} /></div>
                  </div>
                )}
            </Panel>
          )}
          <div className="cx-muted" style={{ padding: '0 2px' }}>审理时长从受理到定稿；材料齐备以移送审理必备清单（{mat?.required_total} 类）为准。统计仅供掌握进度，不替代承办人按卷核对。</div>
        </>
      )}
    </div>
  )
}
