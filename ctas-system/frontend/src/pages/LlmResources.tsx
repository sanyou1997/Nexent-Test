import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Empty, Form, Input, InputNumber, Modal, Segmented, Select, Skeleton, Space, Table, Tag, Tooltip, message,
} from 'antd'
import {
  ApiOutlined, BarChartOutlined, CheckCircleFilled, CloudServerOutlined, DeploymentUnitOutlined, ExperimentOutlined,
  FieldTimeOutlined, KeyOutlined, LinkOutlined, PlusOutlined, ReloadOutlined, ThunderboltOutlined, WarningOutlined,
} from '@ant-design/icons'
import { api, errMsg } from '../api/client'
import PageHeader from '../components/PageHeader'
import { BarChart, LineTrend } from '../components/StatCharts'
import { Kpi, Panel, ms, num } from '../components/AdminKit'

/** 大模型资源分配（仅平台管理员）：模型注册 · 租户配额 · 场景路由 · 用量统计。
 *  模型在 Nexent 里按租户登记、由智能体选用（平台不做模型路由）；平台管的是「场景交给哪个智能体」和
 *  「各部门能用多少次」。密钥只显示是否配置，不出接口。 */

interface Usage { calls: number; ok: number; failed: number; skipped: number; success_rate: number | null; avg_latency_ms: number | null; tokens: number; tokens_in: number; tokens_out: number; token_calls: number }
interface Overview {
  days: number; kpi: Usage; all_time: Usage
  daily: { date: string; calls: number; ok: number; tokens: number }[]
  by_scene: ({ scene: string } & Usage)[]
  by_dept: ({ dept_id: number | null; name: string } & Usage)[]
  failures: { reason: string; count: number }[]
  token_since: string
  gate: { max_total: number; max_per_dept: number; running: number; waiting: number }
}
interface Model { id: number; name: string; display_name: string; type: string; type_label: string; factory: string; host: string; location: string; status: string; status_label: string; has_key: boolean; max_tokens: number | null; used_by: string[] }
interface Tenant { ref: string; label: string; dept_id: number | null; opened: boolean; ok: boolean; error: string; models: Model[]; agent_count: number }
interface Scene { key: string; name: string; desc: string; default: string; agent: string; models: { ref: string; label: string; model: string; found: boolean | null; available: boolean | null }[] }
interface Registry { tenant_mode: string; tenant_mode_label: string; tenants: Tenant[]; scenes: Scene[]; agents: { name: string; display_name: string; model: string }[]; web_url: string }
interface Quota { dept_id: number; code: string; name: string; is_system: boolean; enabled: boolean; tenant: string; daily_limit: number; monthly_limit: number; note: string; today: number; month: number; updated_at: string }

const LOC_COLOR: Record<string, string> = { 公网: 'orange', 内网: 'blue', 本机: 'green' }
const limit = (v: number) => (v ? num(v) : <span className="cx-muted">不限</span>)

function used(n: number, cap: number) {
  if (!cap) return <span>{num(n)}</span>
  const p = Math.round((n * 100) / cap)
  return <span style={{ color: p >= 100 ? '#b91c1c' : p >= 80 ? '#c2410c' : undefined }}>{num(n)} <span className="cx-muted">/ {num(cap)}</span></span>
}

export default function LlmResources() {
  const [days, setDays] = useState(7)
  const [ov, setOv] = useState<Overview | null>(null)
  const [reg, setReg] = useState<Registry | null>(null)
  const [quotas, setQuotas] = useState<Quota[] | null>(null)
  const [err, setErr] = useState('')
  const [regErr, setRegErr] = useState('')
  const [loading, setLoading] = useState(false)
  const [tenant, setTenant] = useState('')
  const [quotaEdit, setQuotaEdit] = useState<Quota | 'pick' | null>(null)
  const [routeEdit, setRouteEdit] = useState<Scene | 'pick' | null>(null)
  const [saving, setSaving] = useState(false)
  const [qForm] = Form.useForm()
  const [rForm] = Form.useForm()

  const loadOv = useCallback(() => api.get('/llm-resources', { params: { days } }).then(({ data }) => { setOv(data); setErr('') }).catch((e) => setErr(errMsg(e))), [days])
  const loadQuotas = useCallback(() => api.get('/llm-resources/quotas').then(({ data }) => setQuotas(data.items)).catch((e) => message.error(errMsg(e))), [])
  const loadReg = useCallback((force = false) => api.get('/llm-resources/registry', { params: { force } })
    .then(({ data }) => { setReg(data); setRegErr('') }).catch((e) => setRegErr(errMsg(e))), [])
  useEffect(() => { loadOv() }, [loadOv])
  useEffect(() => { loadQuotas(); loadReg() }, [loadQuotas, loadReg])

  const refresh = async () => {
    setLoading(true)
    await Promise.all([loadOv(), loadQuotas(), loadReg(true)])
    setLoading(false)
    message.success('已刷新')
  }

  const cur = useMemo(() => reg?.tenants.find((t) => t.ref === tenant) || reg?.tenants[0], [reg, tenant])
  const k = ov?.kpi

  /* ---------- 配额 ---------- */
  const openQuota = (q: Quota | 'pick') => {
    setQuotaEdit(q)
    const x = q === 'pick' ? undefined : q
    qForm.setFieldsValue({ dept_id: x?.dept_id, daily_limit: x?.daily_limit ?? 0, monthly_limit: x?.monthly_limit ?? 0, note: x?.note ?? '' })
  }
  const saveQuota = async () => {
    const v = await qForm.validateFields()
    setSaving(true)
    try {
      await api.put(`/llm-resources/quotas/${v.dept_id}`, { daily_limit: v.daily_limit || 0, monthly_limit: v.monthly_limit || 0, note: v.note || '' })
      message.success('配额已保存，立即生效')
      setQuotaEdit(null)
      loadQuotas()
    } catch (e) { message.error(errMsg(e)) } finally { setSaving(false) }
  }

  /* ---------- 路由 ---------- */
  const openRoute = (s: Scene | 'pick') => {
    setRouteEdit(s)
    const x = s === 'pick' ? undefined : s
    rForm.setFieldsValue({ scene: x?.key, agent: x?.agent ?? undefined })
  }
  const saveRoute = async () => {
    const v = await rForm.validateFields()
    setSaving(true)
    try {
      await api.put('/llm-resources/routes', { scene: v.scene, agent: v.agent || '' })
      message.success('场景路由已保存，后续调用立即生效')
      setRouteEdit(null)
      loadReg(true)
    } catch (e) { message.error(errMsg(e)) } finally { setSaving(false) }
  }

  // 与「Nexent 接入」页同一口径：未配置 NEXENT_WEB_URL 时按「当前访问的主机 + 3000 端口」
  const nexentWeb = reg?.web_url || `http://${window.location.hostname}:3000`
  const registerModel = () => {
    Modal.confirm({
      title: '在 Nexent 中注册模型',
      content: '模型统一在 Nexent「模型管理」中登记（接口地址、密钥、类型），业务平台不另存模型与密钥。登记后在 Nexent 智能体配置中选用，回到本页点「刷新」即可看到。',
      okText: '打开 Nexent 模型管理', cancelText: '取消',
      onOk: () => { window.open(`${nexentWeb}/zh/models`, '_blank', 'noopener') },
    })
  }

  const agentOptions = (reg?.agents || []).map((a) => ({ value: a.name, label: <span>{a.display_name} <span className="cx-muted">{a.name}{a.model ? ` · ${a.model}` : ''}</span></span> }))

  return (
    <div className="cx-adm">
      <PageHeader icon={<DeploymentUnitOutlined />} title="大模型资源分配" subtitle="模型注册 · 租户配额 · 场景路由 · 用量统计"
        extra={<Space wrap>
          <Button icon={<PlusOutlined />} onClick={registerModel}>注册模型</Button>
          <Button icon={<PlusOutlined />} onClick={() => openQuota('pick')}>设配额</Button>
          <Button icon={<PlusOutlined />} onClick={() => openRoute('pick')}>设路由</Button>
          <Button icon={<ReloadOutlined />} loading={loading} onClick={refresh}>刷新</Button>
        </Space>} />

      {err && <Alert type="error" showIcon message={`用量统计加载失败：${err}`} />}
      <div className="cx-adm-row">
        <Segmented value={days} onChange={(v) => setDays(Number(v))} options={[{ label: '近 7 天', value: 7 }, { label: '近 30 天', value: 30 }, { label: '近 90 天', value: 90 }]} />
        {ov && <span className="cx-muted">累计（全部时间）：{num(ov.all_time.calls)} 次调用 · {num(ov.all_time.tokens)} Token{ov.token_since && `（Token 自 ${ov.token_since} 起计数）`}</span>}
      </div>
      {!ov ? <div className="cx-card" style={{ padding: 20 }}><Skeleton active paragraph={{ rows: 2 }} /></div> : (
        <div className="cx-kpis cx-adm-kpis">
          <Kpi icon={<ThunderboltOutlined />} label={`调用次数（近 ${ov.days} 天）`} value={num(k!.calls)} unit="次" foot={k!.skipped ? <Tooltip title="未接入、超配额或排队超时，没有交给 Nexent">另有 {k!.skipped} 次未发出</Tooltip> : '场景调用 + 对话 + 文书校对'} />
          <Kpi icon={<ExperimentOutlined />} label={`Token（近 ${ov.days} 天）`} value={num(k!.tokens)} foot={k!.tokens ? `输入 ${num(k!.tokens_in)} · 输出 ${num(k!.tokens_out)}` : '按 Nexent 推理步骤计数'} />
          <Kpi icon={<CheckCircleFilled />} label="成功率" value={k!.success_rate ?? '—'} unit="%" foot={`失败 ${k!.failed} 次`} tone={k!.success_rate !== null && k!.success_rate < 80 ? 'warn' : undefined} />
          <Kpi icon={<FieldTimeOutlined />} label="平均延迟" value={ms(k!.avg_latency_ms)} foot="成功调用的端到端用时" />
          <Kpi icon={<CloudServerOutlined />} label="并发（运行 / 上限）" value={`${ov.gate.running} / ${ov.gate.max_total || '∞'}`} foot={`排队 ${ov.gate.waiting} · 单部门上限 ${ov.gate.max_per_dept || '不限'}`} />
        </div>
      )}

      <Panel icon={<ApiOutlined />} title="模型注册"
        extra={reg && <Space size={8}><span className="cx-muted">{reg.tenant_mode_label}</span>
          <a href={`${nexentWeb}/zh/models`} target="_blank" rel="noreferrer"><LinkOutlined /> Nexent 模型管理</a></Space>}>
        {regErr && <Alert type="error" showIcon message={`读取 Nexent 模型失败：${regErr}`} style={{ marginBottom: 10 }} />}
        {!reg ? <Skeleton active paragraph={{ rows: 3 }} /> : (
          <>
            {reg.tenants.length > 1 && (
              <Segmented style={{ marginBottom: 10 }} value={cur?.ref} onChange={(v) => setTenant(String(v))}
                options={reg.tenants.map((t) => ({ value: t.ref, label: <span>{t.label}{!t.ok && <WarningOutlined style={{ color: '#c2410c', marginLeft: 4 }} />}</span> }))} />
            )}
            {cur && !cur.ok && <Alert type="warning" showIcon style={{ marginBottom: 10 }} message={`${cur.label}：${cur.error || '不可用'}`} />}
            <Table rowKey={(m) => `${m.id}-${m.name}`} size="small" pagination={false} dataSource={cur?.models || []}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" /> }}
              columns={[
                { title: '编码', dataIndex: 'id', width: 70 },
                { title: '模型', dataIndex: 'display_name', render: (v: string, m: Model) => <span><b>{v}</b>{v !== m.name && <span className="cx-muted" style={{ marginLeft: 6 }}>{m.name}</span>}<div className="cx-muted">{m.factory}</div></span> },
                { title: '档位', dataIndex: 'type_label', width: 120 },
                {
                  title: '位置', dataIndex: 'location', width: 210,
                  render: (v: string, m: Model) => (
                    <Tooltip title={m.host}>
                      <div style={{ display: 'flex', alignItems: 'center', whiteSpace: 'nowrap', minWidth: 0 }}>
                        <Tag color={LOC_COLOR[v] || 'default'}>{v}</Tag>
                        <span className="cx-muted" style={{ fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis' }}>{m.host}</span>
                      </div>
                    </Tooltip>
                  ),
                },
                { title: '状态', dataIndex: 'status_label', width: 90, render: (v: string, m: Model) => <Tag color={m.status === 'available' ? 'green' : m.status === 'unavailable' ? 'red' : 'default'}>{v}</Tag> },
                { title: '密钥', dataIndex: 'has_key', width: 90, render: (v: boolean) => v ? <Tag icon={<KeyOutlined />} color="blue">已配置</Tag> : <Tag>未配置</Tag> },
                { title: '使用的智能体', dataIndex: 'used_by', width: 130, render: (v: string[]) => v.length ? <Tooltip title={v.join('、')}><span>{v.length} 个</span></Tooltip> : <span className="cx-muted">—</span> },
              ]} />
            <div className="cx-muted" style={{ marginTop: 8 }}>模型在 Nexent「模型管理」中按租户登记，平台只读展示，密钥只显示是否配置。部署到内网时在 Nexent 中把智能体的模型换成本地模型即可，业务平台无需改动。</div>
          </>
        )}
      </Panel>

      <div className="cx-adm-2col">
        <Panel icon={<CloudServerOutlined />} title="租户配额" extra={<button className="cx-link" onClick={() => openQuota('pick')}>设配额</button>}>
          <Table rowKey="dept_id" size="small" pagination={false} dataSource={quotas || []} loading={!quotas}
            columns={[
              { title: '租户', dataIndex: 'name', render: (v: string, q: Quota) => <span>{v}<div className="cx-muted">{q.tenant}</div></span> },
              { title: '日限额', dataIndex: 'daily_limit', width: 80, render: limit },
              { title: '月限额', dataIndex: 'monthly_limit', width: 80, render: limit },
              { title: '今日', dataIndex: 'today', width: 90, render: (v: number, q: Quota) => used(v, q.daily_limit) },
              { title: '本月', dataIndex: 'month', width: 100, render: (v: number, q: Quota) => used(v, q.monthly_limit) },
              { title: '', width: 54, render: (_: any, q: Quota) => <Button size="small" type="link" onClick={() => openQuota(q)}>设置</Button> },
            ]} />
          <div className="cx-muted" style={{ marginTop: 8 }}>按部门限制每天 / 每月交给 Nexent 的调用次数，0 为不限；超出时对话提示「已达配额」，场景调用降级为规则 / 模板处理。</div>
        </Panel>

        <Panel icon={<DeploymentUnitOutlined />} title="场景路由" extra={<button className="cx-link" onClick={() => openRoute('pick')}>设路由</button>}>
          {!reg ? <Skeleton active paragraph={{ rows: 4 }} /> : (
            <Table rowKey="key" size="small" pagination={false} dataSource={reg.scenes}
              columns={[
                { title: '场景', dataIndex: 'name', render: (v: string, s: Scene) => <Tooltip title={s.desc}><span>{v}</span></Tooltip> },
                { title: '智能体', dataIndex: 'agent', render: (v: string, s: Scene) => v ? <span><code style={{ fontSize: 12 }}>{v}</code>{v !== s.default && <Tag style={{ marginLeft: 4 }}>已改</Tag>}</span> : <Tag color="red">未指定</Tag> },
                {
                  title: `模型（${cur?.label || '平台租户'}）`, width: 150,
                  render: (_: any, s: Scene) => {
                    const m = s.models.find((x) => x.ref === cur?.ref) || s.models[0]
                    if (!m || m.found === null) return <span className="cx-muted">—</span>
                    if (!m.found) return <Tooltip title="该租户里没有这个已发布的智能体"><Tag color="red">缺智能体</Tag></Tooltip>
                    return <span>{m.model || <span className="cx-muted">未选模型</span>}{m.available === false && <Tag color="orange" style={{ marginLeft: 4 }}>不可用</Tag>}</span>
                  },
                },
                { title: '', width: 54, render: (_: any, s: Scene) => <Button size="small" type="link" onClick={() => openRoute(s)}>设置</Button> },
              ]} />
          )}
        </Panel>
      </div>

      {ov && (
        <Panel icon={<BarChartOutlined />} title={`用量统计（近 ${ov.days} 天）`}>
          <div className="cx-adm-2col" style={{ gap: 18 }}>
            <div>
              <div className="cx-section-title">每日调用</div>
              <LineTrend labels={ov.daily.map((d) => d.date)} height={200} series={[
                { key: 'calls', label: '调用', color: '#1d4ed8', values: ov.daily.map((d) => d.calls) },
                { key: 'ok', label: '成功', color: '#0f8f7f', values: ov.daily.map((d) => d.ok) },
              ]} />
            </div>
            <div>
              <div className="cx-section-title">按场景</div>
              <BarChart data={ov.by_scene.filter((s) => s.calls).map((s) => ({ key: s.scene, count: s.calls }))} emptyText="这段时间没有调用" />
            </div>
          </div>
          <Table rowKey={(r) => String(r.dept_id)} size="small" pagination={false} style={{ marginTop: 14 }} dataSource={ov.by_dept}
            columns={[
              { title: '部门', dataIndex: 'name' },
              { title: '调用', dataIndex: 'calls', width: 90, render: num },
              { title: '成功率', dataIndex: 'success_rate', width: 90, render: (v: number | null) => (v === null ? '—' : `${v}%`) },
              { title: '平均延迟', dataIndex: 'avg_latency_ms', width: 110, render: ms },
              { title: 'Token', dataIndex: 'tokens', width: 120, render: num },
              { title: '未发出', dataIndex: 'skipped', width: 80, render: (v: number) => v ? <Tag color="orange">{v}</Tag> : <span className="cx-muted">0</span> },
            ]} />
          {ov.failures.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <div className="cx-section-title">失败 / 未发出原因</div>
              {ov.failures.map((f) => <div key={f.reason} className="cx-muted" style={{ lineHeight: 1.9 }}><Tag>{f.count} 次</Tag>{f.reason}</div>)}
            </div>
          )}
        </Panel>
      )}

      <Modal open={!!quotaEdit} title="设定部门配额" okText="保存" confirmLoading={saving} onOk={saveQuota} onCancel={() => setQuotaEdit(null)} destroyOnClose>
        <Form form={qForm} layout="vertical" preserve={false}>
          <Form.Item name="dept_id" label="部门（租户）" rules={[{ required: true, message: '请选择部门' }]}>
            <Select disabled={quotaEdit !== 'pick'} placeholder="选择部门" options={(quotas || []).map((q) => ({ value: q.dept_id, label: `${q.name}（${q.tenant}）` }))} />
          </Form.Item>
          <Space size={16}>
            <Form.Item name="daily_limit" label="日限额（次）" tooltip="0 = 不限"><InputNumber min={0} max={1000000} style={{ width: 160 }} /></Form.Item>
            <Form.Item name="monthly_limit" label="月限额（次）" tooltip="0 = 不限"><InputNumber min={0} max={10000000} style={{ width: 160 }} /></Form.Item>
          </Space>
          <Form.Item name="note" label="备注"><Input maxLength={200} placeholder="如：试运行期间按 50 人估算" /></Form.Item>
        </Form>
        <div className="cx-muted">只计已交给 Nexent 的调用（对话、场景调用、文书校对润色），按北京时间的自然日 / 自然月统计。</div>
      </Modal>

      <Modal open={!!routeEdit} title="设定场景路由" okText="保存" confirmLoading={saving} onOk={saveRoute} onCancel={() => setRouteEdit(null)} destroyOnClose>
        <Form form={rForm} layout="vertical" preserve={false}>
          <Form.Item name="scene" label="业务场景" rules={[{ required: true, message: '请选择场景' }]}>
            <Select disabled={routeEdit !== 'pick'} placeholder="选择场景" options={(reg?.scenes || []).map((s) => ({ value: s.key, label: `${s.name}（当前：${s.agent || '未指定'}）` }))} />
          </Form.Item>
          <Form.Item name="agent" label="交给哪个 Nexent 智能体" extra="模型由该智能体在 Nexent 里的配置决定；清空表示该场景不使用智能体（降级为规则 / 模板 / 纯检索）。">
            <Select allowClear showSearch placeholder="选择已发布的智能体" options={agentOptions}
              filterOption={(input, opt) => String(opt?.value || '').includes(input)} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
