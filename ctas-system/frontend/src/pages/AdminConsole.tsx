import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Checkbox, Empty, Modal, Popconfirm, Progress, Skeleton, Space, Table, Tabs, Tag, Tooltip,
  Typography, message,
} from 'antd'
import {
  ApiOutlined, AppstoreOutlined, CheckCircleFilled, CloseCircleFilled, CloudServerOutlined, ClusterOutlined,
  CopyOutlined, DashboardOutlined, DatabaseOutlined, DeleteOutlined, ExperimentOutlined, FieldTimeOutlined,
  FileTextOutlined, HddOutlined, LockOutlined, ReloadOutlined, RightOutlined, SafetyCertificateOutlined, SaveOutlined,
  ScanOutlined, SettingOutlined, TeamOutlined, ThunderboltOutlined, ToolOutlined,
} from '@ant-design/icons'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, errMsg } from '../api/client'
import PageHeader from '../components/PageHeader'
import KbSyncBar, { KbSync } from '../components/KbSyncBar'
import { Kpi, Panel, bytes, ms, num } from '../components/AdminKit'

/** 系统管理控制台（仅平台管理员）：权限管理 · 内容管理 · 算力资源 · 数据库管理。
 *  部门隔离不变：这里只看条数、体积、用时等统计，看不到任何部门的数据内容。 */

const TABS = ['perm', 'content', 'compute', 'db'] as const
type TabKey = typeof TABS[number]

function useLoad<T>(url: string, tick: number) {
  const [data, setData] = useState<T | null>(null)
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  const load = useCallback(() => {
    setLoading(true)
    return api.get(url).then(({ data: d }) => { setData(d); setErr('') }).catch((e) => setErr(errMsg(e))).finally(() => setLoading(false))
  }, [url])
  useEffect(() => { load() }, [load, tick])
  return { data, err, loading, load }
}

function LoadState({ err, onRetry }: { err: string; onRetry: () => void }) {
  if (err) return <Alert type="error" showIcon message={`加载失败：${err}`} action={<Button size="small" onClick={onRetry}>重试</Button>} />
  return <div className="cx-card" style={{ padding: 20 }}><Skeleton active paragraph={{ rows: 5 }} /></div>
}

/* ================================================================ 权限管理 */

interface ModuleDef { key: string; label: string; group: string; kind: string }
interface PermDept {
  id: number; code: string; name: string; is_system: boolean; enabled: boolean; modules: string[]
  members: number; active: number; roles: Record<string, number>; trial_office: boolean; nexent: string
}
interface Perm {
  modules: ModuleDef[]; system_modules: ModuleDef[]; trial_modules: string[]; depts: PermDept[]
  roles: { key: string; label: string; count: number; desc: string; modules: string[] | null }[]
  users: { total: number; active: number; disabled: number }
}

function PermTab({ tick }: { tick: number }) {
  const nav = useNavigate()
  const { data, err, load } = useLoad<Perm>('/admin/permissions', tick)
  const [busy, setBusy] = useState('')
  if (!data) return <LoadState err={err} onRetry={load} />

  const depts = data.depts.filter((d) => !d.is_system)
  const sys = data.depts.find((d) => d.is_system)
  const leader = data.roles.find((r) => r.key === 'leader')
  const leaderMods = new Set(leader?.modules || [])
  const trial = new Set(data.trial_modules)

  const toggle = (d: PermDept, m: ModuleDef, enabled: boolean) => {
    const go = async () => {
      setBusy(`${d.id}:${m.key}`)
      try {
        await api.put('/admin/permissions', { dept_id: d.id, module: m.key, enabled })
        message.success(`${d.name}：已${enabled ? '开通' : '关闭'}「${m.label}」`)
        await load()
      } catch (e) { message.error(errMsg(e)) } finally { setBusy('') }
    }
    if (enabled && trial.has(m.key) && !d.trial_office) {
      Modal.confirm({
        title: `为${d.name}开通「${m.label}」？`,
        content: '审理辅助按要求只归案件审理室办理。其他部门开通后只看得到本部门自己的审理数据（通常为空），确认确有需要再开通。',
        okText: '仍然开通', cancelText: '取消', onOk: go,
      })
    } else go()
  }

  const rows = data.modules.map((m, i) => ({ ...m, first: i === 0 || data.modules[i - 1].group !== m.group }))
  const groupSize = (g: string) => data.modules.filter((m) => m.group === g).length

  const columns: any[] = [
    {
      title: '分组', dataIndex: 'group', width: 92, fixed: 'left' as const,
      onCell: (r: any) => ({ rowSpan: r.first ? groupSize(r.group) : 0 }),
      render: (g: string) => <span className="cx-muted" style={{ fontSize: 12.5 }}>{g}</span>,
    },
    {
      title: '功能模块', dataIndex: 'label', width: 150, fixed: 'left' as const,
      render: (l: string, r: ModuleDef) => (
        <Space size={4}>{l}{trial.has(r.key) && <Tooltip title="审理辅助只归案件审理室办理；委领导与平台管理员只读"><Tag color="gold" style={{ marginInlineEnd: 0 }}>审理</Tag></Tooltip>}</Space>
      ),
    },
    ...depts.map((d) => ({
      title: (
        <div style={{ lineHeight: 1.35 }}>
          <div style={{ fontWeight: 600, color: d.enabled ? undefined : '#94a3b8' }}>{d.name}</div>
          <div className="cx-muted">{d.active}/{d.members} 人{!d.enabled && ' · 已停用'}</div>
        </div>
      ),
      key: `d${d.id}`, align: 'center' as const, width: 118,
      render: (_: any, m: ModuleDef) => (
        <Checkbox checked={d.modules.includes(m.key)} disabled={!!busy}
          className={busy === `${d.id}:${m.key}` ? 'cx-adm-busy' : ''}
          onChange={(e) => toggle(d, m, e.target.checked)} />
      ),
    })),
    {
      title: <div style={{ lineHeight: 1.35 }}><div style={{ fontWeight: 600 }}>委领导</div><div className="cx-muted">按角色 · {leader?.count ?? 0} 人</div></div>,
      key: 'leader', align: 'center' as const, width: 104,
      render: (_: any, m: ModuleDef) => leaderMods.has(m.key)
        ? (trial.has(m.key) ? <Tag color="gold">只读</Tag> : <CheckCircleFilled style={{ color: '#15803d' }} />)
        : <span className="cx-muted">—</span>,
    },
    {
      title: <div style={{ lineHeight: 1.35 }}><div style={{ fontWeight: 600 }}>平台管理员</div><div className="cx-muted">按角色 · {data.roles.find((r) => r.key === 'admin')?.count ?? 0} 人</div></div>,
      key: 'admin', align: 'center' as const, width: 110,
      render: (_: any, m: ModuleDef) => trial.has(m.key) ? <Tag color="gold">只读</Tag> : <Tooltip title="平台管理员可进入所有页面，但看不到各部门的数据"><CheckCircleFilled style={{ color: '#15803d' }} /></Tooltip>,
    },
  ]

  return (
    <div className="cx-adm-stack">
      <div className="cx-kpis cx-adm-kpis">
        <Kpi icon={<TeamOutlined />} label="账号总数" value={data.users.total} unit="个" foot={`启用 ${data.users.active} · 停用 ${data.users.disabled}`} onClick={() => nav('/users')} />
        {data.roles.map((r) => <Kpi key={r.key} icon={<SafetyCertificateOutlined />} label={r.label.replace(/（.*）/, '')} value={r.count} unit="个" foot={r.key === 'staff' ? '按部门开通的模块使用' : '按角色授权'} />)}
        <Kpi icon={<ClusterOutlined />} label="业务部门" value={depts.length} unit="个" foot={`停用 ${depts.filter((d) => !d.enabled).length}`} onClick={() => nav('/departments')} />
      </div>

      <Panel icon={<AppstoreOutlined />} title="权限矩阵：部门 × 功能模块"
        extra={<Space size={12}><button className="cx-link" onClick={() => nav('/departments')}>部门与权限 <RightOutlined /></button><button className="cx-link" onClick={() => nav('/users')}>用户管理 <RightOutlined /></button></Space>}>
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="勾选即生效（写审计日志）。部门之间数据完全隔离：开通模块只决定能用哪些功能，看得到的始终只有本部门的数据。工作台始终可用；系统管理只给平台管理员。" />
        <Table rowKey="key" size="small" bordered pagination={false} dataSource={rows} columns={columns}
          scroll={{ x: 92 + 150 + depts.length * 118 + 214 }} />
        <div className="cx-muted" style={{ marginTop: 10 }}>
          <LockOutlined /> 系统管理（仅平台管理员）：{data.system_modules.map((m) => m.label).join('、')}。
          {sys && <> {sys.name}共 {sys.members} 个账号（平台管理员、委领导）按角色授权，不按部门模块。</>}
        </div>
      </Panel>

      <Panel icon={<SafetyCertificateOutlined />} title="角色说明">
        <Table rowKey="key" size="small" pagination={false} dataSource={data.roles}
          columns={[
            { title: '角色', dataIndex: 'label', width: 200 },
            { title: '账号数', dataIndex: 'count', width: 90 },
            { title: '权限范围', dataIndex: 'desc' },
          ]} />
      </Panel>

      <Panel icon={<ApiOutlined />} title="部门的 Nexent 租户与服务令牌">
        <Table rowKey="id" size="small" pagination={false} dataSource={depts}
          columns={[
            { title: '部门', dataIndex: 'name', width: 180 },
            { title: '编码', dataIndex: 'code', width: 90 },
            { title: 'Nexent 租户', dataIndex: 'nexent', width: 140, render: (v: string) => <Tag color={v === '未开通' ? 'default' : 'blue'}>{v}</Tag> },
            { title: 'MCP 服务令牌', dataIndex: 'mcp_token', width: 130, render: (v: boolean) => v ? <Tag color="green">已签发</Tag> : <Tag>未签发</Tag> },
            { title: '已开通模块', dataIndex: 'modules', render: (v: string[]) => <span className="cx-muted">{v.length} 个</span> },
          ]} />
      </Panel>
    </div>
  )
}

/* ================================================================ 内容管理 */

interface ContentItem { key: string; label: string; total: number; active: number; active_label: string; foot: string; link?: string }

// 内容卡片的计量单位（法规按部、文书与报告按份）
const CONTENT_UNIT: Record<string, string> = {
  regulations: '部', articles: '条', templates: '个', documents: '份', reports: '份',
  datasets: '个', verify_rules: '条', whitelist: '条',
}

function ContentTab({ tick }: { tick: number }) {
  const nav = useNavigate()
  const { data, err, load } = useLoad<{ items: ContentItem[] }>('/admin/content', tick)
  const [kb, setKb] = useState<KbSync | null>(null)
  const [busy, setBusy] = useState(false)
  const loadKb = useCallback(() => { api.get('/regulations/kb-sync').then(({ data: d }) => setKb(d)).catch(() => setKb(null)) }, [])
  useEffect(() => { loadKb() }, [loadKb, tick])

  const reindex = async () => {
    setBusy(true)
    try {
      const { data: r } = await api.post('/admin/content/reindex')
      Modal.success({
        title: '检索索引已重建',
        content: `法规条文 ${num(r.articles)} 条（更新 ${r.articles_changed}）、历史报告 ${num(r.reports)} 份（更新 ${r.reports_changed}），用时 ${r.seconds} 秒。法规问答与类案检索即时生效。`,
      })
      load()
    } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }

  return (
    <div className="cx-adm-stack">
      <section className="cx-card" style={{ padding: 16 }}>
        <Space style={{ marginBottom: 14 }} wrap>
          <Popconfirm title="重建本地检索索引？" description="按当前正文重算法规条文与历史报告的检索向量，不改任何内容；约需数秒。" onConfirm={reindex}>
            <Button icon={<ToolOutlined />} loading={busy}>重建检索索引</Button>
          </Popconfirm>
          <span className="cx-muted">条数为全平台合计（含各部门私有内容，只统计条数，不显示内容）</span>
        </Space>
        {!data ? <LoadState err={err} onRetry={load} /> : (
          <div className="cx-adm-grid">
            {data.items.map((it) => (
              <div key={it.key} className={`cx-adm-stat${it.link ? ' link' : ''}`} onClick={it.link ? () => nav(it.link!) : undefined}>
                <div className="cx-adm-stat-label">{it.label}{it.link && <RightOutlined />}</div>
                <div className="cx-adm-stat-value">{num(it.total)} {CONTENT_UNIT[it.key] || '条'} <span>· {it.active_label} {num(it.active)}</span></div>
                <div className="cx-adm-stat-foot" title={it.foot}>{it.foot}</div>
              </div>
            ))}
          </div>
        )}
      </section>
      <KbSyncBar data={kb} isAdmin onRefresh={loadKb} />
    </div>
  )
}

/* ================================================================ 算力资源 */

interface Usage { calls: number; ok: number; failed: number; skipped: number; success_rate: number | null; avg_latency_ms: number | null; tokens: number; token_calls: number }
interface Compute {
  host: { cpu: number; cpu_limit: number | null; load: number[]; mem_total: number | null; mem_available: number | null; mem_limit: number | null; rss: number | null; disk: { total: number; free: number; pct: number }; started_at: string }
  llm: Usage; llm_7d: Usage
  gate: { max_total: number; max_per_dept: number; running: number; waiting: number }
  nexent: { reachable: boolean; authorized: boolean; agents: number | null; error: string; tenant_mode: string; models: { name: string; display_name: string; type_label: string; location: string; status: string; status_label: string; used_by: string[] }[] }
  recognition: { ocr: string; asr: string }
}

function ComputeTab({ tick }: { tick: number }) {
  const nav = useNavigate()
  const { data: d, err, load } = useLoad<Compute>('/admin/compute', tick)
  if (!d) return <LoadState err={err} onRetry={load} />
  const h = d.host
  const memUsed = h.mem_total && h.mem_available !== null ? Math.round(((h.mem_total - (h.mem_available || 0)) * 100) / h.mem_total) : null
  const nx = d.nexent
  const ok = nx.reachable && nx.authorized
  return (
    <div className="cx-adm-stack">
      <div className="cx-kpis cx-adm-kpis">
        <Kpi icon={<DashboardOutlined />} label="CPU 核数" value={h.cpu_limit ?? h.cpu} unit="核" foot={h.load.length ? `负载 ${h.load.join(' / ')}` : (h.cpu_limit ? `宿主机 ${h.cpu} 核` : '')} />
        <Kpi icon={<CloudServerOutlined />} label="内存可用" value={bytes(h.mem_available)} foot={h.mem_total ? `共 ${bytes(h.mem_total)} · 已用 ${memUsed}%` : ''} tone={memUsed !== null && memUsed > 90 ? 'danger' : memUsed !== null && memUsed > 80 ? 'warn' : undefined} />
        <Kpi icon={<HddOutlined />} label="磁盘可用" value={bytes(h.disk.free)} foot={`共 ${bytes(h.disk.total)} · 已用 ${h.disk.pct}%`} tone={h.disk.pct > 90 ? 'danger' : h.disk.pct > 80 ? 'warn' : undefined} />
        <Kpi icon={<ThunderboltOutlined />} label="智能体调用总数" value={num(d.llm.calls)} unit="次" foot={`近 7 天 ${num(d.llm_7d.calls)} 次${d.llm.skipped ? ` · 未发出 ${d.llm.skipped}` : ''}`} onClick={() => nav('/llm-resources')} />
        <Kpi icon={<CheckCircleFilled />} label="调用成功率" value={d.llm.success_rate ?? '—'} unit="%" foot={`失败 ${d.llm.failed} 次`} tone={d.llm.success_rate !== null && d.llm.success_rate < 80 ? 'warn' : undefined} />
        <Kpi icon={<FieldTimeOutlined />} label="平均延迟" value={ms(d.llm.avg_latency_ms)} foot="成功调用的端到端用时" />
        <Kpi icon={<ExperimentOutlined />} label="累计 Token" value={num(d.llm.tokens)} foot={d.llm.token_calls ? `${num(d.llm.token_calls)} 次调用有计数` : '自本版本起按 Nexent 步骤计数'} />
        <Kpi icon={<SettingOutlined />} label="平台进程内存" value={bytes(h.rss)} foot={`启动于 ${h.started_at}`} />
      </div>

      <Panel icon={<ApiOutlined />} title="Nexent 推理服务" extra={<button className="cx-link" onClick={() => nav('/llm-resources')}>大模型资源 <RightOutlined /></button>}>
        <Alert type={ok ? 'success' : 'error'} showIcon style={{ marginBottom: 12 }}
          message={ok ? `Nexent 在线 · ${nx.models.length} 个模型 · ${nx.agents ?? 0} 个智能体` : `Nexent 不可用：${nx.error || '未接入'}`}
          description={<span>{nx.tenant_mode}。模型在 Nexent「模型管理」中登记，各场景用哪个模型由 Nexent 智能体决定；部署到内网时只需在 Nexent 中换成本地模型。</span>} />
        <Table rowKey="name" size="small" pagination={false} dataSource={nx.models} locale={{ emptyText: <Empty description="未读到平台租户的模型" /> }}
          columns={[
            { title: '模型', dataIndex: 'display_name', render: (v: string, r: any) => <Space size={6}><b>{v}</b>{v !== r.name && <span className="cx-muted">{r.name}</span>}</Space> },
            { title: '类型', dataIndex: 'type_label', width: 120 },
            { title: '位置', dataIndex: 'location', width: 80, render: (v: string) => <Tag color={v === '公网' ? 'orange' : v === '内网' ? 'blue' : 'green'}>{v}</Tag> },
            { title: '状态', dataIndex: 'status_label', width: 90, render: (v: string, r: any) => <Tag color={r.status === 'available' ? 'green' : r.status === 'unavailable' ? 'red' : 'default'}>{v}</Tag> },
            { title: '使用的智能体', dataIndex: 'used_by', render: (v: string[]) => v.length ? <Tooltip title={v.join('、')}><span>{v.length} 个</span></Tooltip> : <span className="cx-muted">—</span> },
          ]} />
      </Panel>

      <div className="cx-adm-2col">
        <Panel icon={<ThunderboltOutlined />} title="智能体并发闸门">
          <div className="cx-adm-gate">
            <div><span>全平台上限</span><b>{d.gate.max_total || '不限'}</b></div>
            <div><span>单部门上限</span><b>{d.gate.max_per_dept || '不限'}</b></div>
            <div><span>运行中</span><b>{d.gate.running}</b></div>
            <div><span>排队中</span><b style={{ color: d.gate.waiting ? '#c2410c' : undefined }}>{d.gate.waiting}</b></div>
          </div>
          <div className="cx-muted" style={{ marginTop: 8 }}>由环境变量 CTAS_AGENT_MAX_CONCURRENT / CTAS_AGENT_MAX_PER_DEPT 设定，应不大于推理服务的并发能力；部门调用次数配额见「大模型资源」。</div>
        </Panel>
        <Panel icon={<ScanOutlined />} title="识别服务" extra={<button className="cx-link" onClick={() => nav('/recognition-settings')}>识别服务设置 <RightOutlined /></button>}>
          <div className="cx-adm-gate">
            <div style={{ gridColumn: 'span 2' }}><span>图片 / 扫描件 OCR</span><b style={{ fontSize: 14 }}>{d.recognition.ocr}</b></div>
            <div style={{ gridColumn: 'span 2' }}><span>录音转写 ASR</span><b style={{ fontSize: 14 }}>{d.recognition.asr}</b></div>
          </div>
        </Panel>
      </div>
    </div>
  )
}

/* ================================================================ 数据库管理 */

interface TableStat { name: string; label: string; rows: number; indexes: number; size: number; dead: number; last_vacuum: string; last_analyze: string }
interface CheckItem { key: string; label: string; ok: boolean; detail: string }
interface CheckRes { ok: boolean; items: CheckItem[]; tables: number; rows: number; size: number; checked_at: string; seconds: number }
interface Backup { name: string; size: number; created_at: string; restore: string }
interface DbInfo {
  engine: string; size: number; tables: TableStat[]; table_count: number; rows: number; dead: number
  disk: { total: number; used: number; free: number; pct: number }
  slow: { threshold_ms: number; count: number; unexpected: number; errors: number; since: string; top: { path: string; count: number; max_ms: number; avg_ms: number; expected: boolean }[] }
  missing_indexes: { table: string; label: string; column: string; reason: string }[]; missing_index_tables: number
  last_check: CheckRes | null; backups: Backup[]
}

function DbTab({ tick }: { tick: number }) {
  const { data: d, err, load } = useLoad<DbInfo>('/admin/db', tick)
  const [busy, setBusy] = useState('')
  const [check, setCheck] = useState<CheckRes | null>(null)
  const [detail, setDetail] = useState<'slow' | 'index' | null>(null)
  const res = check || d?.last_check || null

  const run = async (op: 'check' | 'analyze' | 'vacuum' | 'backup') => {
    setBusy(op)
    try {
      const { data: r } = await api.post(`/admin/db/${op}`)
      if (op === 'check') { setCheck(r); r.ok ? message.success('完整性校验通过') : message.warning('完整性校验发现问题，见下方明细') }
      if (op === 'analyze') message.success(`统计信息已刷新（${r.seconds} 秒）`)
      if (op === 'vacuum') message.success(`空间回收完成：死元组 ${num(r.dead_before)} → ${num(r.dead_after)}，库体积 ${bytes(r.size_before)} → ${bytes(r.size_after)}`)
      if (op === 'backup') Modal.success({
        title: '在线备份完成', width: 560,
        content: (
          <div style={{ lineHeight: 1.8 }}>
            <div>{r.name}（{bytes(r.size)}{r.tables ? `，${r.tables} 张表、${num(r.rows)} 行` : ''}，用时 {r.seconds} 秒）</div>
            <div className="cx-muted">备份存放在服务器数据卷（data/backups/db），含各部门数据，按隔离要求不提供网页下载。恢复到空库：</div>
            <Typography.Paragraph copyable code style={{ marginBottom: 0, fontSize: 12 }}>{r.restore}</Typography.Paragraph>
          </div>
        ),
      })
      load()
    } catch (e) { message.error(errMsg(e)) } finally { setBusy('') }
  }
  const delBackup = async (name: string) => {
    try { await api.delete(`/admin/db/backups/${encodeURIComponent(name)}`); message.success('已删除'); load() } catch (e) { message.error(errMsg(e)) }
  }

  if (!d) return <LoadState err={err} onRetry={load} />
  const tableLabel = (t: string) => d.tables.find((x) => x.name === t)?.label || ''

  return (
    <div className="cx-adm-stack">
      <section className="cx-card" style={{ padding: 16 }}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Popconfirm title="立即做一次在线备份？" description="在一致快照里导出全部表，业务照常使用；备份存放在服务器数据卷。" onConfirm={() => run('backup')}>
            <Button type="primary" icon={<SaveOutlined />} loading={busy === 'backup'} disabled={!!busy && busy !== 'backup'}>在线备份</Button>
          </Popconfirm>
          <Button icon={<SafetyCertificateOutlined />} loading={busy === 'check'} disabled={!!busy && busy !== 'check'} onClick={() => run('check')}>完整性校验</Button>
          <Tooltip title="刷新查询优化器的统计信息，大批导入数据后执行可让查询走对索引">
            <Button loading={busy === 'analyze'} disabled={!!busy && busy !== 'analyze'} onClick={() => run('analyze')}>ANALYZE 刷新统计</Button>
          </Tooltip>
          <Popconfirm title="执行 VACUUM 回收空间？" description="回收删除 / 更新留下的死元组，在线执行、不锁表，期间数据库负载会升高。" okButtonProps={{ danger: true }} onConfirm={() => run('vacuum')}>
            <Button danger loading={busy === 'vacuum'} disabled={!!busy && busy !== 'vacuum'}>VACUUM 回收空间</Button>
          </Popconfirm>
          <span className="cx-muted">{d.engine}</span>
        </Space>

        {res ? (
          <Alert type={res.ok ? 'success' : 'error'} showIcon style={{ marginBottom: 12 }}
            message={<span>数据库完整性：<b>{res.ok ? 'ok' : '发现问题'}</b> · {res.tables} 张表 · {num(res.rows)} 行 · {bytes(res.size)}<span className="cx-muted" style={{ marginLeft: 10 }}>校验于 {res.checked_at}（{res.seconds} 秒）</span></span>}
            description={
              <div className="cx-adm-checks">
                {res.items.map((i) => (
                  <span key={i.key}>{i.ok ? <CheckCircleFilled style={{ color: '#15803d' }} /> : <CloseCircleFilled style={{ color: '#b91c1c' }} />} {i.label}<span className="cx-muted">：{i.detail}</span></span>
                ))}
              </div>
            } />
        ) : (
          <Alert type="info" showIcon style={{ marginBottom: 12 }} message={`尚未校验（${d.table_count} 张表 · ${num(d.rows)} 行 · ${bytes(d.size)}）。点「完整性校验」检查表结构、全表可读、索引、外键引用与审计哈希链。`} />
        )}

        <div className="cx-adm-disk">
          <span>磁盘占用：</span>
          <Progress percent={d.disk.pct} size="small" style={{ width: 260, margin: 0 }} status={d.disk.pct > 90 ? 'exception' : 'normal'} format={(p) => `${p}%`} />
          <span className="cx-muted">可用 {bytes(d.disk.free)} / 共 {bytes(d.disk.total)}</span>
        </div>

        <div className="cx-section-title" style={{ marginTop: 18 }}>性能面板</div>
        <div className="cx-adm-perf">
          <div><span>库体积</span><b>{bytes(d.size)}</b></div>
          <div><span>可回收（死元组）</span><b>{num(d.dead)} <small>行</small></b></div>
          <div className={d.slow.count ? 'link' : ''} onClick={() => d.slow.count && setDetail('slow')}>
            <span>近 24 小时慢请求</span><b>{d.slow.count} <small>次</small></b>
            <em>超过 {d.slow.threshold_ms / 1000} 秒{d.slow.count ? `，其中非预期 ${d.slow.unexpected} 次` : ''}</em>
          </div>
          <div className={d.missing_indexes.length ? 'link' : ''} onClick={() => d.missing_indexes.length && setDetail('index')}>
            <span>缺失索引</span><b>{d.missing_index_tables} <small>张表</small></b>
            <em>{d.missing_indexes.length ? '点此查看建议' : '无'}</em>
          </div>
        </div>

        <Table rowKey="name" size="small" style={{ marginTop: 12 }} dataSource={d.tables} pagination={{ pageSize: 15, showSizeChanger: false, showTotal: (t) => `共 ${t} 张表` }}
          columns={[
            { title: '表', dataIndex: 'name', render: (v: string, r: TableStat) => <span><code>{v}</code>{r.label && <span className="cx-muted" style={{ marginLeft: 8 }}>{r.label}</span>}</span> },
            { title: '行数', dataIndex: 'rows', width: 110, align: 'right' as const, sorter: (a: TableStat, b: TableStat) => a.rows - b.rows, render: num },
            { title: '索引数', dataIndex: 'indexes', width: 90, align: 'right' as const },
            { title: '体积', dataIndex: 'size', width: 110, align: 'right' as const, sorter: (a: TableStat, b: TableStat) => a.size - b.size, render: bytes },
            { title: '死元组', dataIndex: 'dead', width: 90, align: 'right' as const, render: num },
            { title: '最近统计', dataIndex: 'last_analyze', width: 150, render: (v: string) => v || <span className="cx-muted">—</span> },
          ]} />
      </section>

      <Panel icon={<DatabaseOutlined />} title={`在线备份（${d.backups.length} 份）`}>
        {d.backups.length ? (
          <Table rowKey="name" size="small" pagination={false} dataSource={d.backups}
            columns={[
              { title: '备份文件', dataIndex: 'name', render: (v: string) => <code>{v}</code> },
              { title: '大小', dataIndex: 'size', width: 110, render: bytes },
              { title: '时间', dataIndex: 'created_at', width: 170 },
              {
                title: '恢复命令', dataIndex: 'restore', width: 110,
                render: (v: string) => <Tooltip title={<span style={{ fontSize: 12 }}>{v}</span>}><Button size="small" type="link" icon={<CopyOutlined />} onClick={() => navigator.clipboard?.writeText(v).then(() => message.success('已复制恢复命令'))}>复制</Button></Tooltip>,
              },
              {
                title: '操作', width: 80,
                render: (_: any, r: Backup) => <Popconfirm title="删除这份备份？" description="删除后无法恢复。" okButtonProps={{ danger: true }} onConfirm={() => delBackup(r.name)}><Button size="small" type="link" danger icon={<DeleteOutlined />} /></Popconfirm>,
              },
            ]} />
        ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有备份" />}
        <div className="cx-muted" style={{ marginTop: 8 }}>备份存放在服务器数据卷 data/backups/db，含各部门数据，按部门隔离要求不提供网页下载，由运维在服务器上取用。</div>
      </Panel>

      <Modal open={detail === 'slow'} title={`近 24 小时慢请求（超过 ${d.slow.threshold_ms / 1000} 秒，统计自 ${d.slow.since}）`} footer={null} width={720} onCancel={() => setDetail(null)}>
        <Table rowKey="path" size="small" pagination={false} dataSource={d.slow.top}
          columns={[
            { title: '接口', dataIndex: 'path', render: (v: string, r: any) => <span><code style={{ fontSize: 12 }}>{v}</code>{r.expected && <Tag style={{ marginLeft: 6 }}>识别 / 维护类，慢属正常</Tag>}</span> },
            { title: '次数', dataIndex: 'count', width: 70 },
            { title: '平均', dataIndex: 'avg_ms', width: 90, render: ms },
            { title: '最长', dataIndex: 'max_ms', width: 90, render: ms },
          ]} />
      </Modal>
      <Modal open={detail === 'index'} title="缺失索引建议" footer={null} width={680} onCancel={() => setDetail(null)}>
        <Table rowKey={(r) => `${r.table}.${r.column}`} size="small" pagination={false} dataSource={d.missing_indexes}
          columns={[
            { title: '表', dataIndex: 'table', render: (v: string) => <span><code>{v}</code> <span className="cx-muted">{tableLabel(v)}</span></span> },
            { title: '列', dataIndex: 'column', width: 120, render: (v: string) => v ? <code>{v}</code> : '—' },
            { title: '原因', dataIndex: 'reason' },
          ]} />
        <div className="cx-muted" style={{ marginTop: 8 }}>只给建议，不自动建索引：数据量小的表建索引收益有限，建议在业务低峰时由运维评估后执行。</div>
      </Modal>
    </div>
  )
}

/* ================================================================ 页面 */

const TAB_LABEL: Record<TabKey, { label: string; icon: React.ReactNode }> = {
  perm: { label: '权限管理', icon: <SafetyCertificateOutlined /> },
  content: { label: '内容管理', icon: <FileTextOutlined /> },
  compute: { label: '算力资源', icon: <CloudServerOutlined /> },
  db: { label: '数据库管理', icon: <DatabaseOutlined /> },
}

export default function AdminConsole() {
  const [params, setParams] = useSearchParams()
  const tab = (TABS as readonly string[]).includes(params.get('tab') || '') ? (params.get('tab') as TabKey) : 'perm'
  const [tick, setTick] = useState(0)
  const items = useMemo(() => TABS.map((k) => ({
    key: k,
    label: <span>{TAB_LABEL[k].icon} {TAB_LABEL[k].label}</span>,
    children: k === 'perm' ? <PermTab tick={tick} /> : k === 'content' ? <ContentTab tick={tick} />
      : k === 'compute' ? <ComputeTab tick={tick} /> : <DbTab tick={tick} />,
  })), [tick])

  return (
    <div className="cx-adm">
      <PageHeader icon={<SettingOutlined />} title="系统管理控制台" subtitle="用户账号 · 权限矩阵 · 内容管理 · 算力资源 · 数据库"
        extra={<Button icon={<ReloadOutlined />} onClick={() => { setTick((t) => t + 1); message.success('已刷新') }}>刷新</Button>} />
      <Tabs activeKey={tab} items={items} destroyInactiveTabPane onChange={(k) => setParams({ tab: k }, { replace: true })} />
    </div>
  )
}
