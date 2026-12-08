import { useCallback, useEffect, useState } from 'react'
import { Button, Empty, Skeleton, Tag } from 'antd'
import { BarChartOutlined,
  ReloadOutlined, RobotOutlined, RightOutlined, MessageOutlined, PlusOutlined, FileDoneOutlined, RedoOutlined,
  FileTextOutlined, FileImageOutlined, AudioOutlined, HistoryOutlined, DatabaseOutlined, BankOutlined,
  ExperimentOutlined, FileSearchOutlined, QuestionCircleOutlined, LockOutlined, MailOutlined, FundOutlined, FlagOutlined,
  AimOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth, ROLE_NAMES } from '../auth'
import { NexentConversation, listConversations, useNexentAgents, useNexentStatus } from '../api/nexent'

interface Item { id: number | string; title: string; sub: string; tag: string; link: string; due_at: string; overdue: boolean; soon: boolean }
interface Section { key: string; title: string; route: string; total: number; overdue: number; soon: number; items: Item[]; error?: string }
interface Tool { key: string; module: string; label: string; route: string; total: number; recent: { id: number; title: string; status: string; at: string }[] }
interface WB { role: string; dept_name: string; isolation: string; sections: Section[]; tools: Tool[]; totals: { pending: number; overdue: number; soon: number } }

const SECTION_ICON: Record<string, React.ReactNode> = { trials: <FileDoneOutlined />, appeals: <RedoOutlined /> }
const TOOL_ICON: Record<string, React.ReactNode> = {
  transcripts: <AudioOutlined />, documents: <FileTextOutlined />, bank: <BankOutlined />,
  supervise: <ExperimentOutlined />, 'historical-reports': <HistoryOutlined />,
  petition: <MailOutlined />, 'case-ledger': <FundOutlined />, conduct: <FlagOutlined />, inspection: <AimOutlined />,
}
/** 不留存数据、即用即走的工具（识别 / 校验 / 问答） */
const QUICK = [
  { t: '材料识别', to: '/ocr', mod: 'ocr', i: <FileImageOutlined /> },
  { t: '文书校验', to: '/verify', mod: 'verify', i: <FileSearchOutlined /> },
  { t: '法规问答', to: '/qa', mod: 'qa', i: <QuestionCircleOutlined /> },
  { t: '送审材料', to: '/ctas-materials', mod: 'ctas-materials', i: <FileDoneOutlined /> },
]

function greet() {
  const h = new Date().getHours()
  return h < 6 ? '夜深了' : h < 11 ? '上午好' : h < 13 ? '中午好' : h < 18 ? '下午好' : '晚上好'
}

/** 我的工作台：本部门的审理待办 + 各工具里本部门的数据与最近结果（/api/workbench）+ 智能体入口。 */
export default function Workbench() {
  const nav = useNavigate()
  const { user, can } = useAuth()
  const [wb, setWb] = useState<WB | null>(null)
  const [loading, setLoading] = useState(true)
  const [convs, setConvs] = useState<NexentConversation[]>([])
  const { status, ready } = useNexentStatus()
  const { agents, defaultAgent } = useNexentAgents(ready)

  const load = useCallback(() => {
    setLoading(true)
    api.get('/workbench').then(({ data }) => setWb(data)).catch(() => setWb(null)).finally(() => setLoading(false))
  }, [])
  useEffect(() => { load() }, [load])
  useEffect(() => { if (ready) listConversations().then((c) => setConvs(c.slice(0, 4))).catch(() => setConvs([])) }, [ready])

  const role = user?.role || 'staff'
  const t = wb?.totals

  return (
    <div className="cx-page">
      <div className="cx-hello">
        <div>
          <div className="cx-hello-title">{greet()}，{user?.real_name || user?.username}</div>
          <div className="cx-hello-sub">
            {user?.dept_name ? `${user.dept_name} · ` : ''}{ROLE_NAMES[role] || role} · {new Date().toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })}
            {t && t.pending > 0 && <span style={{ marginLeft: 12 }}>
              审理待办 <b>{t.pending}</b> 项
              {t.overdue ? <span style={{ color: '#b91c1c', marginLeft: 8 }}>已超期 {t.overdue} 项</span> : null}
              {t.soon ? <span style={{ color: '#c2410c', marginLeft: 8 }}>7 日内到期 {t.soon} 项</span> : null}
            </span>}
          </div>
        </div>
        <div className="cx-page-actions">
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
          {can('agents') && <Button icon={<RobotOutlined />} onClick={() => nav('/home')}>清风智鉴</Button>}
          {can('trial-dashboard') && <Button icon={<BarChartOutlined />} onClick={() => nav('/trial-dashboard')}>审理统计面板</Button>}
          {!user?.trial_readonly && can('trials') && <Button type="primary" icon={<PlusOutlined />} onClick={() => nav('/trials?create=1')}>新建审理</Button>}
        </div>
      </div>

      {wb?.isolation && (
        <div className="cx-card" style={{ padding: '8px 14px', marginBottom: 12, display: 'flex', alignItems: 'center', gap: 8, color: '#065f46', background: '#f0fdf4', borderColor: '#bbf7d0' }}>
          <LockOutlined /><span style={{ fontSize: 13 }}>{wb.isolation}。部门之间数据完全隔离，其他部门看不到本部门的任何数据与处理结果。</span>
        </div>
      )}

      <div className="cx-kpis" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))' }}>
        {(wb?.tools || []).map((x) => (
          <div key={x.key} className="cx-card cx-kpi" onClick={() => nav(x.route)}>
            <div className="cx-kpi-label">{TOOL_ICON[x.module]}{x.label}</div>
            <div className="cx-kpi-value">{x.total}<span className="cx-kpi-unit">条</span></div>
            <div className="cx-kpi-foot">{x.recent[0] ? `最近 ${x.recent[0].at.slice(5, 16)}` : '本部门暂无'}</div>
          </div>
        ))}
        {loading && !wb && [1, 2, 3].map((i) => <div key={i} className="cx-card cx-kpi"><Skeleton active paragraph={false} /></div>)}
      </div>

      <div className="cx-dash-grid">
        <div className="cx-dash-col">
          {(wb?.sections || []).map((s) => (
            <div key={s.key} className="cx-card">
              <div className="cx-card-head">
                <span>{SECTION_ICON[s.key]} {s.title}<Tag className="cx-tag-soft" style={{ marginLeft: 8 }}>{s.total}</Tag></span>
                <button className="cx-link" onClick={() => nav(s.route)}>查看全部 <RightOutlined /></button>
              </div>
              {s.error ? <div className="cx-muted" style={{ padding: '0 14px 14px' }}>加载失败：{s.error}</div>
                : !s.items.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无待办" style={{ padding: '6px 0 14px' }} />
                  : s.items.map((it) => (
                    <div key={it.id} className="cx-todo-item" onClick={() => nav(it.link)}>
                      <div className="cx-todo-main">
                        <div className="cx-todo-title">{it.title}</div>
                        <div className="cx-todo-sub">{it.sub && <span>{it.sub}</span>}{it.due_at && <span>时限 {it.due_at}</span>}</div>
                      </div>
                      {it.tag && <Tag bordered={false}>{it.tag}</Tag>}
                      {it.overdue ? <Tag color="red" bordered={false}>已超期</Tag> : it.soon ? <Tag color="orange" bordered={false}>临期</Tag> : null}
                      <RightOutlined style={{ color: '#cbd5e1' }} />
                    </div>
                  ))}
            </div>
          ))}

          <div className="cx-card">
            <div className="cx-card-head"><span>本部门最近的处理结果</span></div>
            {(wb?.tools || []).every((x) => !x.recent.length)
              ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本部门暂无数据，上传材料后这里会列出处理结果" style={{ padding: '6px 0 14px' }} />
              : (wb?.tools || []).filter((x) => x.recent.length).map((x) => x.recent.map((r) => (
                <div key={`${x.key}-${r.id}`} className="cx-todo-item" onClick={() => nav(x.route)}>
                  <span style={{ color: 'var(--cx-primary)', fontSize: 15 }}>{TOOL_ICON[x.module]}</span>
                  <div className="cx-todo-main">
                    <div className="cx-todo-title">{r.title}</div>
                    <div className="cx-todo-sub"><span>{x.label}</span>{r.at && <span>{r.at}</span>}</div>
                  </div>
                  {r.status && <Tag bordered={false}>{r.status}</Tag>}
                  <RightOutlined style={{ color: '#cbd5e1' }} />
                </div>
              )))}
          </div>
        </div>

        <div className="cx-dash-col">
          <div className="cx-card">
            <div className="cx-ai-card-head">
              <div className="t"><RobotOutlined /> Nexent 智能体</div>
              <div className="s">{ready ? `已连接 · ${status?.agent_count} 个已发布智能体可用 · 只取本部门数据` : (status?.error || '正在检测连接…')}</div>
            </div>
            {ready ? (
              <>
                {agents.slice(0, 4).map((a) => (
                  <div key={a.name} className="cx-mini-agent" onClick={() => nav(`/agents/chat?agent=${encodeURIComponent(a.name)}`)}>
                    <div className="cx-agent-avatar sm">{a.display_name.slice(0, 1)}</div>
                    <div className="cx-agent-meta">
                      <div className="cx-agent-name">{a.display_name}{a.name === defaultAgent && <Tag color="gold" bordered={false} style={{ marginLeft: 6 }}>默认</Tag>}</div>
                      <div className="cx-agent-desc">{a.description || '—'}</div>
                    </div>
                    <RightOutlined style={{ color: '#cbd5e1' }} />
                  </div>
                ))}
                {convs.length > 0 && (
                  <>
                    <div className="cx-card-head" style={{ borderTop: '1px solid var(--cx-border)', fontSize: 13 }}><span>我的最近会话</span></div>
                    {convs.map((c) => (
                      <div key={c.id} className="cx-conv-item" style={{ margin: '0 8px' }}
                        onClick={() => nav(`/agents/chat?agent=${encodeURIComponent(c.agent_name)}&c=${c.conversation_id}`)}>
                        <MessageOutlined className="cx-conv-icon" />
                        <div className="cx-conv-meta">
                          <div className="cx-conv-title">{c.title}</div>
                          <div className="cx-conv-sub"><span>{agents.find((a) => a.name === c.agent_name)?.display_name || c.agent_display_name}</span><span>{c.updated_at}</span></div>
                        </div>
                      </div>
                    ))}
                  </>
                )}
                <div style={{ padding: '10px 14px 14px' }}>
                  <Button block icon={<RobotOutlined />} onClick={() => nav('/home')}>进入清风智鉴</Button>
                </div>
              </>
            ) : (
              <div style={{ padding: 16, color: '#64748b', fontSize: 13 }}>
                {role === 'admin' ? <Button type="primary" block onClick={() => nav('/nexent-settings')}>配置 Nexent 接入</Button> : '请联系管理员配置 Nexent 接入。'}
              </div>
            )}
          </div>

          <div className="cx-card">
            <div className="cx-card-head"><span>常用工具</span></div>
            <div style={{ padding: '0 8px 10px' }}>
              {QUICK.filter((x) => can(x.mod)).map((x) => (
                <div key={x.t} className="cx-mini-agent" onClick={() => nav(x.to)} style={{ padding: '7px 8px', borderRadius: 8 }}>
                  <span style={{ color: 'var(--cx-primary)', fontSize: 15 }}>{x.i}</span>
                  <span style={{ flex: 1, fontSize: 13 }}>{x.t}</span>
                  <RightOutlined style={{ color: '#cbd5e1', fontSize: 11 }} />
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
