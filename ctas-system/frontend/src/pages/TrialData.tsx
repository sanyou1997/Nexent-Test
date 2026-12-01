import { useCallback, useEffect, useState } from 'react'
import {
  Alert, Button, Card, DatePicker, Drawer, Form, Input, Modal, Select, Space, Table, Tabs, Tag, Tooltip, Typography, Upload, message,
} from 'antd'
import {
  DatabaseOutlined, DownloadOutlined, EyeOutlined, FileExcelOutlined, FileWordOutlined, ReloadOutlined, SearchOutlined, UploadOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, errMsg } from '../api/client'
import { useAuth } from '../auth'
import PageHeader from '../components/PageHeader'

/** 审理数据管理：审理事项、送审材料、审理文书、操作记录。
 *  案件审理室可维护；委领导与平台管理员只读（接口侧同样限制）。审理事项不提供彻底删除，只归档、可恢复。 */

interface Overview {
  readonly: boolean
  counts: { trials: number; archived: number; materials: number; materials_ocr: number; documents: number; appeals: number }
  issues: { key: string; label: string; count: number }[]
  statuses: string[]; categories: string[]; problem_types: string[]
}
const STATUS_COLOR: Record<string, string> = {
  待阅卷: 'default', 审理中: 'processing', 已报告: 'gold', 已定稿: 'green', 已执行: 'cyan', 暂缓受理: 'orange', 不予受理: 'red', 退回补充调查: 'volcano',
}
const OCR_COLOR: Record<string, string> = { 已识别: 'green', 识别失败: 'red' }

/** 带登录令牌下载（直接打开链接不带令牌） */
async function download(url: string, fallback: string, params?: any) {
  try {
    const r = await api.get(url, { params, responseType: 'blob' })
    const cd = String(r.headers['content-disposition'] || '')
    const m = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(cd) || /filename="?([^";]+)"?/.exec(cd)
    const a = document.createElement('a')
    a.href = URL.createObjectURL(r.data)
    a.download = m ? decodeURIComponent(m[1]) : fallback
    a.click()
    window.setTimeout(() => URL.revokeObjectURL(a.href), 2000)
  } catch (e: any) {
    let t = ''
    try { t = JSON.parse(await e?.response?.data?.text())?.detail } catch { /* 非 JSON */ }
    message.error(t || errMsg(e))
  }
}

function usePaged<T = any>(url: string, params: Record<string, any>) {
  const [items, setItems] = useState<T[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const [loading, setLoading] = useState(false)
  const key = JSON.stringify(params)
  const load = useCallback(() => {
    setLoading(true)
    api.get(url, { params: { ...JSON.parse(key), page, per_page: size } })
      .then(({ data }) => { setItems(data.items); setTotal(data.total) })
      .catch((e) => { message.error(errMsg(e)); setItems([]); setTotal(0) })
      .finally(() => setLoading(false))
  }, [url, key, page, size])
  useEffect(() => { load() }, [load])
  useEffect(() => { setPage(1) }, [key])
  return {
    items, loading, load, total,
    pagination: { current: page, pageSize: size, total, showSizeChanger: true, showTotal: (t: number) => `共 ${t} 条`, onChange: (p: number, s: number) => { setPage(p); setSize(s) } },
  }
}

function SearchBox({ placeholder, onSearch, width = 240 }: { placeholder: string; onSearch: (v: string) => void; width?: number }) {
  return <Input.Search allowClear enterButton={<SearchOutlined />} placeholder={placeholder} style={{ width }} onSearch={(v) => onSearch(v.trim())} />
}

/* ---------------------------------------------------------------- 审理事项 */
function TrialsTab({ ov, reload, ro, issue, setIssue }: { ov: Overview | null; reload: () => void; ro: boolean; issue: string; setIssue: (v: string) => void }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [problem, setProblem] = useState('')
  const [archived, setArchived] = useState('0')
  const filter = { q, status, problem, issue, archived }
  const t = usePaged('/trial-data/trials', filter)
  const [edit, setEdit] = useState<any>(null)
  const [saving, setSaving] = useState(false)
  const [form] = Form.useForm()
  const [result, setResult] = useState<any>(null)
  const refresh = () => { t.load(); reload() }

  const openEdit = (r: any) => { setEdit(r); form.setFieldsValue({ ...r, opened_at: r.opened_at ? dayjs(r.opened_at) : null }) }
  const save = async () => {
    const v = await form.validateFields()
    setSaving(true)
    try {
      await api.put(`/trial-data/trials/${edit.id}`, { ...v, opened_at: v.opened_at ? v.opened_at.format('YYYY-MM-DD') : '' })
      message.success('已保存'); setEdit(null); refresh()
    } catch (e) { message.error(errMsg(e)) } finally { setSaving(false) }
  }
  const archive = (r: any, on: boolean) => {
    let reason = ''
    Modal.confirm({
      title: on ? `归档「${r.title}」？` : `恢复「${r.title}」？`, okText: on ? '归档' : '恢复',
      content: on ? (
        <div>
          <div style={{ marginBottom: 8, color: '#64748b' }}>归档后不在台账和统计里出现；材料、文书、轨迹都保留，可随时恢复。</div>
          <Input placeholder="归档原因（未办结的事项必填）" onChange={(e) => { reason = e.target.value }} maxLength={200} />
        </div>) : '恢复后重新出现在审理台账和统计中。',
      onOk: () => api.post(`/trial-data/trials/${r.id}/archive`, { archived: on, reason })
        .then(() => { message.success(on ? '已归档' : '已恢复'); refresh() })
        .catch((e) => { message.error(errMsg(e)); throw e }),
    })
  }
  const importFile = (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    api.post('/trial-data/trials/import', fd, { timeout: 120000 }).then(({ data }) => { setResult(data); refresh() }).catch((e) => message.error(errMsg(e)))
    return false
  }

  return (
    <>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
        <SearchBox placeholder="事项 / 被审查人 / 单位 / 文号" onSearch={setQ} />
        <Select allowClear placeholder="审理状态" style={{ width: 130 }} value={status || undefined} onChange={(v) => setStatus(v || '')}
          options={(ov?.statuses || []).map((s) => ({ label: s, value: s }))} />
        <Select allowClear placeholder="问题性质" style={{ width: 150 }} value={problem || undefined} onChange={(v) => setProblem(v || '')}
          options={(ov?.problem_types || []).map((s) => ({ label: s, value: s }))} />
        <Select allowClear placeholder="数据问题" style={{ width: 190 }} value={issue || undefined} onChange={(v) => setIssue(v || '')}
          options={(ov?.issues || []).map((s) => ({ label: `${s.label}（${s.count}）`, value: s.key }))} />
        <Select style={{ width: 120 }} value={archived} onChange={setArchived}
          options={[{ label: '在办与办结', value: '0' }, { label: '已归档', value: '1' }, { label: '全部', value: 'all' }]} />
        <div style={{ marginLeft: 'auto' }}>
          <Space wrap>
            {!ro && <Button icon={<DownloadOutlined />} onClick={() => download('/trial-data/trials/template', '审理事项导入模板.xlsx')}>导入模板</Button>}
            {!ro && <Upload accept=".xlsx" showUploadList={false} beforeUpload={importFile}><Button icon={<UploadOutlined />}>批量导入</Button></Upload>}
            <Button icon={<FileExcelOutlined />} onClick={() => download('/trial-data/trials/export', '审理事项.xlsx', filter)}>导出 Excel</Button>
          </Space>
        </div>
      </div>
      <Table rowKey="id" size="middle" loading={t.loading} dataSource={t.items} pagination={t.pagination} scroll={{ x: 1090 }}
        columns={[
          { title: '审理事项', dataIndex: 'title', width: 230, fixed: 'left', render: (v: string, r: any) => (
            <div>
              <a onClick={() => nav(`/trials?open=${r.id}`)}>{v}</a>
              <div style={{ fontSize: 12, color: '#64748b' }}>{r.subject || '—'}{r.unit ? ` · ${r.unit}` : ''}</div>
            </div>) },
          { title: '状态', dataIndex: 'status', width: 100, render: (v: string, r: any) => (
            <Space size={4} wrap><Tag color={STATUS_COLOR[v]}>{v}</Tag>{r.archived_at && <Tag>已归档</Tag>}{r.overdue && <Tag color="red">超期</Tag>}{r.attention && <Tag color="orange">临期</Tag>}</Space>) },
          { title: '问题性质', dataIndex: 'problem_type', width: 115, render: (v: string) => v || <span style={{ color: '#94a3b8' }}>未填写</span> },
          { title: '移送部门', dataIndex: 'transfer_from', width: 110, ellipsis: true, render: (v: string) => v || '—' },
          { title: '受理 / 期限', dataIndex: 'accepted_at', width: 120, render: (v: string, r: any) => v ? <div>{v}<div style={{ fontSize: 12, color: '#64748b' }}>期限 {r.due_at}</div></div> : <span style={{ color: '#94a3b8' }}>未受理</span> },
          { title: '材料', dataIndex: 'materials', width: 110, render: (v: number, r: any) => r.missing.length
            ? <Tooltip title={`缺：${r.missing.join('、')}`}><Tag color="orange">{v} 份 · 缺 {r.missing.length} 类</Tag></Tooltip> : <Tag color="green">{v} 份 · 齐备</Tag> },
          { title: '文书', key: 'doc', width: 80, render: (_: any, r: any) => <Space size={4} wrap>{r.has_report && <Tag color="blue">报告</Tag>}{r.has_decision && <Tag color="purple">决定书</Tag>}{!r.has_report && !r.has_decision && '—'}</Space> },
          { title: '数据问题', dataIndex: 'issues', width: 85, render: (v: string[]) => v.length ? <Tooltip title={v.join('；')}><Tag color="gold">{v.length} 项</Tag></Tooltip> : <Tag color="green">完整</Tag> },
          { title: '操作', key: 'op', width: ro ? 70 : 150, fixed: 'right', render: (_: any, r: any) => (
            <Space size={0}>
              <Button size="small" type="link" style={{ paddingInline: 6 }} onClick={() => nav(`/trials?open=${r.id}`)}>打开</Button>
              {!ro && <Button size="small" type="link" style={{ paddingInline: 6 }} onClick={() => openEdit(r)}>编辑</Button>}
              {!ro && (r.archived_at
                ? <Button size="small" type="link" style={{ paddingInline: 6 }} onClick={() => archive(r, false)}>恢复</Button>
                : <Button size="small" type="link" style={{ paddingInline: 6 }} onClick={() => archive(r, true)}>归档</Button>)}
            </Space>) },
        ]} />

      <Drawer title={`编辑建档信息 · ${edit?.title || ''}`} open={!!edit} width={640} onClose={() => setEdit(null)} destroyOnClose
        extra={<Button type="primary" loading={saving} onClick={save}>保存</Button>}>
        {edit && ['已定稿', '已执行'].includes(edit.status) && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`该事项${edit.status}：只能补充空项，不能改已有内容`} />}
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="事项名称" rules={[{ required: true, whitespace: true, max: 200 }]}><Input /></Form.Item>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', columnGap: 12 }}>
            <Form.Item name="subject" label="被审查调查人" rules={[{ max: 80 }]}><Input /></Form.Item>
            <Form.Item name="unit" label="单位职务" rules={[{ max: 120 }]}><Input /></Form.Item>
            <Form.Item name="rank" label="职级" rules={[{ max: 40 }]}><Input /></Form.Item>
            <Form.Item name="political_status" label="政治面貌" rules={[{ max: 20 }]}><Input /></Form.Item>
            <Form.Item name="problem_type" label="问题性质" rules={[{ max: 40 }]}><Input placeholder="如：违反廉洁纪律" /></Form.Item>
            <Form.Item name="involved_amount" label="涉案金额" rules={[{ max: 40 }]}><Input /></Form.Item>
            <Form.Item name="source" label="线索来源" rules={[{ max: 20 }]}><Input /></Form.Item>
            <Form.Item name="case_status" label="立案状态" rules={[{ max: 20 }]}><Input /></Form.Item>
            <Form.Item name="opened_at" label="立案时间"><DatePicker style={{ width: '100%' }} /></Form.Item>
            <Form.Item name="transfer_from" label="移送部门" rules={[{ max: 120 }]}><Input placeholder="如：第一监督检查室" /></Form.Item>
          </div>
          <Form.Item name="brief" label="简要案情" rules={[{ max: 5000 }]}><Input.TextArea autoSize={{ minRows: 4, maxRows: 14 }} /></Form.Item>
        </Form>
      </Drawer>

      <Modal title="导入结果" open={!!result} onCancel={() => setResult(null)} footer={<Button type="primary" onClick={() => setResult(null)}>知道了</Button>}>
        {result && <>
          <div style={{ marginBottom: 8 }}>新建 <b>{result.created}</b> 项，跳过 <b>{result.skipped_total}</b> 行。</div>
          {result.skipped.length > 0 && <Table size="small" rowKey="row" pagination={false} scroll={{ y: 260 }} dataSource={result.skipped}
            columns={[{ title: '行', dataIndex: 'row', width: 60 }, { title: '原因', dataIndex: 'reason' }]} />}
        </>}
      </Modal>
    </>
  )
}

/* ---------------------------------------------------------------- 送审材料 */
function MaterialsTab({ ov }: { ov: Overview | null }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [ocr, setOcr] = useState('')
  const t = usePaged('/trial-data/materials', { q, category, ocr })
  const [text, setText] = useState<any>(null)
  const view = (id: number) => api.get(`/trial-data/materials/${id}/text`).then(({ data }) => setText(data)).catch((e) => message.error(errMsg(e)))
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <SearchBox placeholder="材料名称 / 文件名 / 来源 / 识别内容" width={280} onSearch={setQ} />
        <Select allowClear placeholder="材料类别" style={{ width: 150 }} value={category || undefined} onChange={(v) => setCategory(v || '')}
          options={(ov?.categories || []).map((c) => ({ label: c, value: c }))} />
        <Select allowClear placeholder="识别情况" style={{ width: 130 }} value={ocr || undefined} onChange={(v) => setOcr(v || '')}
          options={[{ label: '已识别', value: 'done' }, { label: '识别失败', value: 'failed' }, { label: '未识别', value: 'none' }]} />
      </Space>
      <Table rowKey="id" size="middle" loading={t.loading} dataSource={t.items} pagination={t.pagination} scroll={{ x: 1150 }}
        columns={[
          { title: '材料名称', dataIndex: 'name', width: 220, render: (v: string, r: any) => <div>{v || r.category}<div style={{ fontSize: 12, color: '#64748b' }}>{r.file_name}</div></div> },
          { title: '类别', dataIndex: 'category', width: 130, render: (v: string, r: any) => <Tag color={r.required ? 'blue' : undefined}>{v}</Tag> },
          { title: '所属事项', dataIndex: 'trial_title', width: 220, ellipsis: true, render: (v: string, r: any) => <a onClick={() => nav(`/trials?open=${r.trial_id}`)}>{v || `#${r.trial_id}`}</a> },
          { title: '序号', dataIndex: 'seq', width: 90 }, { title: '页数', dataIndex: 'pages', width: 64 },
          { title: '来源', dataIndex: 'source', width: 110, ellipsis: true }, { title: '原件', dataIndex: 'is_original', width: 80 },
          { title: '识别', dataIndex: 'ocr_status', width: 130, render: (v: string, r: any) => <Tag color={OCR_COLOR[v]}>{v || '未识别'}{r.ocr_chars ? ` · ${r.ocr_chars} 字` : ''}</Tag> },
          { title: '登记', dataIndex: 'created_at', width: 100 },
          { title: '操作', key: 'op', width: 170, fixed: 'right', render: (_: any, r: any) => (
            <Space size={0}>
              <Button size="small" type="link" icon={<EyeOutlined />} disabled={!r.ocr_chars} onClick={() => view(r.id)}>识别文本</Button>
              <Tooltip title={r.has_file ? '' : '没有上传原件'}><Button size="small" type="link" icon={<DownloadOutlined />} disabled={!r.has_file}
                onClick={() => download(`/trial-data/materials/${r.id}/file`, r.file_name || '材料')}>原件</Button></Tooltip>
            </Space>) },
        ]} />
      <Drawer title={text?.name || '识别文本'} open={!!text} width={720} onClose={() => setText(null)}>
        {text?.note && <Alert type="info" style={{ marginBottom: 12 }} message={text.note} />}
        <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{text?.text || '（无）'}</Typography.Paragraph>
      </Drawer>
    </>
  )
}

/* ---------------------------------------------------------------- 审理文书 */
function DocumentsTab() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('')
  const [rows, setRows] = useState<any[]>([])
  const [kinds, setKinds] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [doc, setDoc] = useState<any>(null)
  useEffect(() => {
    setLoading(true)
    api.get('/trial-data/documents', { params: { q, kind } }).then(({ data }) => { setRows(data.items); setKinds(data.kinds) })
      .catch((e) => message.error(errMsg(e))).finally(() => setLoading(false))
  }, [q, kind])
  const view = (id: number) => api.get(`/trial-data/documents/${id}`).then(({ data }) => setDoc(data)).catch((e) => message.error(errMsg(e)))
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <SearchBox placeholder="文书标题 / 所属事项" onSearch={setQ} />
        <Select allowClear placeholder="文书种类" style={{ width: 170 }} value={kind || undefined} onChange={(v) => setKind(v || '')} options={kinds.map((x) => ({ label: x, value: x }))} />
      </Space>
      <Table rowKey="doc_id" size="middle" loading={loading} dataSource={rows} pagination={{ pageSize: 20, hideOnSinglePage: true, showTotal: (t) => `共 ${t} 份` }} scroll={{ x: 980 }}
        columns={[
          { title: '文书', dataIndex: 'title', width: 340, render: (v: string, r: any) => <a onClick={() => view(r.doc_id)}>{v}</a> },
          { title: '种类', dataIndex: 'kind', width: 150, render: (v: string) => <Tag color="blue">{v}</Tag> },
          { title: '所属事项', dataIndex: 'owner', ellipsis: true, render: (v: string, r: any) => <a onClick={() => nav(r.appeal_id ? '/trials?view=appeal' : `/trials?open=${r.trial_id}`)}>{v}</a> },
          { title: '状态', dataIndex: 'status', width: 100, render: (v: string) => <Tag color={v === '已定稿' ? 'green' : 'orange'}>{v}</Tag> },
          { title: '字数', dataIndex: 'chars', width: 80 }, { title: '生成', dataIndex: 'created_at', width: 110 },
          { title: '操作', key: 'op', width: 150, fixed: 'right', render: (_: any, r: any) => (
            <Space size={0}>
              <Button size="small" type="link" icon={<EyeOutlined />} onClick={() => view(r.doc_id)}>查看</Button>
              <Button size="small" type="link" icon={<FileWordOutlined />} onClick={() => download(`/trial-data/documents/${r.doc_id}/docx`, `${r.title}.docx`)}>Word</Button>
            </Space>) },
        ]} />
      <Drawer title={doc?.title} open={!!doc} width={760} onClose={() => setDoc(null)}
        extra={<Button icon={<FileWordOutlined />} onClick={() => download(`/trial-data/documents/${doc.id}/docx`, `${doc.title}.docx`)}>导出 Word</Button>}>
        <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{doc?.content}</Typography.Paragraph>
      </Drawer>
    </>
  )
}

/* ---------------------------------------------------------------- 操作记录 */
function LogsTab() {
  const [q, setQ] = useState('')
  const t = usePaged('/trial-data/logs', { q })
  return (
    <>
      <Space style={{ marginBottom: 12 }}><SearchBox placeholder="操作人 / 操作 / 编号" onSearch={setQ} /></Space>
      <Table rowKey="id" size="middle" loading={t.loading} dataSource={t.items} pagination={t.pagination} scroll={{ x: 820 }}
        columns={[
          { title: '时间', dataIndex: 'at', width: 170 }, { title: '操作人', dataIndex: 'username', width: 120 },
          { title: '操作', dataIndex: 'action', width: 180, render: (v: string) => <Tag>{v}</Tag> },
          { title: '对象', key: 'res', width: 150, render: (_: any, r: any) => `${r.resource}${r.resource_id ? ` #${r.resource_id}` : ''}` },
          { title: '内容', dataIndex: 'detail', ellipsis: true, render: (v: any) => {
            const s = Object.entries(v || {}).map(([a, b]) => `${a}：${typeof b === 'object' && b !== null ? JSON.stringify(b) : b}`).join('；')
            return <Tooltip title={s} placement="topLeft"><span style={{ color: '#64748b', fontSize: 12.5 }}>{s || '—'}</span></Tooltip>
          } },
        ]} />
    </>
  )
}

export default function TrialData() {
  const { user } = useAuth()
  const nav = useNavigate()
  const ro = !!user?.trial_readonly
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') || 'trials'
  const [ov, setOv] = useState<Overview | null>(null)
  const [issue, setIssue] = useState('')
  const load = useCallback(() => { api.get('/trial-data/overview').then(({ data }) => setOv(data)).catch((e) => message.error(errMsg(e))) }, [])
  useEffect(() => { load() }, [load])
  const c = ov?.counts
  const cards: [string, number | undefined, string, () => void][] = [
    ['审理事项', c?.trials, c?.archived ? `另归档 ${c.archived} 项` : '在办与办结', () => setParams({ tab: 'trials' })],
    ['送审材料', c?.materials, `已识别 ${c?.materials_ocr ?? 0} 份`, () => setParams({ tab: 'materials' })],
    ['审理文书', c?.documents, '报告、决定书、复查决定', () => setParams({ tab: 'documents' })],
    ['申诉复查', c?.appeals, '在审理台账办理', () => nav('/trials?view=appeal')],
  ]
  return (
    <>
      <PageHeader icon={<DatabaseOutlined />} title="审理数据管理"
        subtitle="审理事项、送审材料、审理文书与操作记录。仅案件审理室可维护；委领导与平台管理员只读查看。"
        extra={<Space>
          <Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>
          <Button type="primary" onClick={() => nav('/trial-dashboard')}>统计面板</Button>
        </Space>} />
      {ro && <Alert type="info" showIcon icon={<EyeOutlined />} style={{ marginBottom: 12 }} message="只读查看：当前账号可查看、检索和导出审理数据，不能新建、修改、归档或导入。" />}
      <div className="cx-kpis" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(190px, 1fr))', marginBottom: 12 }}>
        {cards.map(([label, value, foot, go]) => (
          <div key={label} className="cx-card cx-kpi" onClick={go}>
            <div className="cx-kpi-label">{label}</div>
            <div className="cx-kpi-value">{value ?? '—'}</div>
            <div className="cx-kpi-foot">{foot}</div>
          </div>
        ))}
      </div>
      {!!ov?.issues.length && (
        <div className="cx-card" style={{ padding: '10px 14px', marginBottom: 12, display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 13, color: '#475569' }}>待补充的数据：</span>
          {ov.issues.map((i) => (
            <Tag.CheckableTag key={i.key} checked={issue === i.key} style={{ border: '1px solid #fcd34d', color: issue === i.key ? undefined : '#92400e' }}
              onChange={(on) => { setIssue(on ? i.key : ''); setParams({ tab: 'trials' }) }}>{i.label} {i.count}</Tag.CheckableTag>
          ))}
        </div>
      )}
      <Card>
        <Tabs activeKey={tab} onChange={(v) => setParams({ tab: v })} destroyInactiveTabPane items={[
          { key: 'trials', label: '审理事项', children: <TrialsTab ov={ov} reload={load} ro={ro} issue={issue} setIssue={setIssue} /> },
          { key: 'materials', label: '送审材料', children: <MaterialsTab ov={ov} /> },
          { key: 'documents', label: '审理文书', children: <DocumentsTab /> },
          { key: 'logs', label: '操作记录', children: <LogsTab /> },
        ]} />
      </Card>
    </>
  )
}
