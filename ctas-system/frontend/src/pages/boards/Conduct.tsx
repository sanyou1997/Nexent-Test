import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Card, Empty, Input, InputNumber, Radio, Space, Table, Tag, Upload, message } from 'antd'
import { FlagOutlined, UploadOutlined, CopyOutlined } from '@ant-design/icons'
import { api, errMsg } from '../../api/client'
import { AiBox, BoardPage, Dist, Stat, useSub } from './kit'

const BASE = '/conduct'
const KIND_COLOR: Record<string, string> = { 勾稽不平: 'red', 口径异常: 'orange', 异常波动: 'purple' }

function ReportCheck() {
  const [table, setTable] = useState<{ title?: string; header: string[]; rows: any[][] } | null>(null)
  const [res, setRes] = useState<any>(null)
  const [wave, setWave] = useState(50)
  const check = async (t = table, w = wave) => {
    if (!t) return
    try { setRes((await api.post(`${BASE}/report-check`, { header: t.header, rows: t.rows, wave: w / 100 })).data) } catch (e) { message.error(errMsg(e)) }
  }
  const sample = async () => {
    const r = await api.get(`${BASE}/report-sample`)
    setTable(r.data)
    check(r.data)
  }
  const upload = async (f: File) => {
    const fd = new FormData()
    fd.append('file', f)
    try {
      const r = await api.post(`${BASE}/report-check/upload`, fd)
      setTable({ title: r.data.name, header: r.data.header, rows: r.data.rows })
      setRes(r.data)
    } catch (e) { message.error(errMsg(e)) }
    return false
  }
  // 单元格是否有问题（用于表格标色）
  const bad = useMemo(() => {
    const m = new Map<string, string>()
    for (const x of res?.issues || []) m.set(`${x.row}|${String(x.col).split('→').pop()}`, x.kind)
    return m
  }, [res])
  return (
    <div className="bd-col">
      <Card size="small" title={table?.title || '统计报表'} extra={
        <Space>
          <span className="cx-muted">波动阈值</span>
          <InputNumber size="small" min={10} max={500} value={wave} onChange={(v) => setWave(Number(v) || 50)} addonAfter="%" style={{ width: 110 }} />
          <Button size="small" onClick={() => check()} disabled={!table}>重新校验</Button>
          <Button size="small" type="dashed" onClick={sample}>载入示例报表</Button>
          <Upload accept=".xlsx,.csv" showUploadList={false} beforeUpload={upload}>
            <Button size="small" type="primary" icon={<UploadOutlined />}>上传报表（Excel / CSV）</Button>
          </Upload>
        </Space>
      }>
        <Alert type="info" showIcon style={{ marginBottom: 10 }}
          message="校验：合计行 / 合计列与分项是否相等，「其中」项不大于上级项，负数、比例超过 100%、人数件数出现小数，相邻期变动超过阈值的异常波动。第一列为项目名。" />
        {!table ? <Empty description="上传报表或载入示例" /> : (
          <Table size="small" rowKey={(_, i) => String(i)} pagination={false} scroll={{ x: true }}
            dataSource={table.rows.map((r) => r)}
            columns={table.header.map((h, j) => ({
              title: h, key: String(j), render: (_: any, r: any[]) => {
                const kind = j ? bad.get(`${r[0]}|${h}`) : ''
                return <span style={kind ? { background: kind === '勾稽不平' ? '#fee2e2' : kind === '口径异常' ? '#ffedd5' : '#ede9fe', padding: '1px 6px', borderRadius: 4, fontWeight: 600 } : undefined}>{String(r[j] ?? '')}</span>
              },
            }))} />
        )}
      </Card>
      {res && (
        <Card size="small" title={`校验结果：${res.issues.length} 处提示`}>
          <Space style={{ marginBottom: 8 }}>{Object.entries(res.kinds).map(([k, v]) => <Tag key={k} color={KIND_COLOR[k]}>{k} {String(v)}</Tag>)}</Space>
          {res.issues.map((x: any, i: number) => (
            <div key={i} className={`bd-issue ${x.kind === '勾稽不平' ? 'conflict' : 'miss'}`}>
              <Tag color={KIND_COLOR[x.kind]}>{x.kind}</Tag><span><b>{x.row}</b> · {x.col}：{x.msg}</span>
            </div>
          ))}
          {!res.issues.length && <div className="bd-issue ok"><Tag color="green">通过</Tag>勾稽关系与口径未发现问题。</div>}
        </Card>
      )}
    </div>
  )
}

const KINDS = [
  { value: 'checklist', label: '监督清单' },
  { value: 'outline', label: '谈话提纲' },
  { value: 'notice', label: '通报草稿' },
]

function Writer() {
  const [items, setItems] = useState<any[]>([])
  const [sel, setSel] = useState<number[]>([])
  const [kind, setKind] = useState('checklist')
  const [topic, setTopic] = useState('')
  const [text, setText] = useState('')
  useEffect(() => { api.get(`${BASE}/ledger`).then((r) => setItems(r.data.items)).catch((e) => message.error(errMsg(e))) }, [])
  const gen = async () => {
    try { setText((await api.post(`${BASE}/draft`, { kind, ids: sel, topic })).data.text) } catch (e) { message.error(errMsg(e)) }
  }
  const label = KINDS.find((k) => k.value === kind)?.label
  return (
    <div className="bd-grid">
      <Card size="small" title="选择依据的问题（四风问题台账）">
        <Table size="small" rowKey="id" dataSource={items} pagination={{ pageSize: 8 }}
          rowSelection={{ selectedRowKeys: sel, onChange: (k) => setSel(k as number[]) }}
          columns={[
            { title: '类别', dataIndex: 'category', width: 110, render: (v) => <Tag color="orange">{v}</Tag> },
            { title: '对象', dataIndex: 'subject', width: 80 },
            { title: '问题', dataIndex: 'title', ellipsis: true },
            { title: '状态', dataIndex: 'status', width: 70 },
          ]} />
        <Space direction="vertical" style={{ width: '100%', marginTop: 8 }}>
          <Radio.Group value={kind} onChange={(e) => setKind(e.target.value)} optionType="button" buttonStyle="solid" options={KINDS} />
          <Input placeholder="主题（可选，如：中秋国庆节日期间纠治四风）" value={topic} onChange={(e) => setTopic(e.target.value)} />
          <Button type="primary" onClick={gen}>按模板生成{label}</Button>
        </Space>
      </Card>
      <div className="bd-col">
        <Card size="small" title={`${label}（草稿）`} extra={text && <Button size="small" icon={<CopyOutlined />}
          onClick={() => { navigator.clipboard?.writeText(text); message.success('已复制') }}>复制</Button>}>
          {text ? <Input.TextArea value={text} onChange={(e) => setText(e.target.value)} autoSize={{ minRows: 12, maxRows: 26 }} />
            : <Empty description="勾选问题、选择文稿类型后生成" />}
        </Card>
        <AiBox agent="ctas_writer" disabled={!text.trim()} title="润色成稿（公文写作智能体）" buttonText="润色"
          prompt={() => `请把下面的${label}草稿润色为规范的纪检监察公文表述，保持事实不变，不编造人名、数字和处理结果，缺少的信息用【待补充】标出。\n\n${text}`} />
      </div>
    </div>
  )
}

function Ledger() {
  const [q, setQ] = useState('')
  const [data, setData] = useState<any>(null)
  useEffect(() => { api.get(`${BASE}/ledger`, { params: { q } }).then((r) => setData(r.data)).catch((e) => message.error(errMsg(e))) }, [q])
  if (!data) return <Card loading />
  return (
    <div className="bd-col">
      <div className="bd-grid-4">
        <Stat label="问题总数" value={data.stats.total} />
        <Stat label="通报曝光" value={data.stats.exposed} tone="red" />
        <Stat label="整改中" value={(data.stats.status.find((x: any) => x[0] === '整改中') || [0, 0])[1]} tone="orange" />
        <Stat label="待处置" value={(data.stats.status.find((x: any) => x[0] === '待处置') || [0, 0])[1]} tone="blue" />
      </div>
      <div className="bd-grid">
        <Dist title="问题类别" data={data.stats.category} color="#c2410c" onPick={setQ} />
        <Dist title="处置状态" data={data.stats.status} color="#15803d" />
      </div>
      <Card size="small" title="四风问题台账" extra={<Input.Search allowClear size="small" placeholder="对象、单位、类别" style={{ width: 220 }} onSearch={setQ} />}>
        <Table size="small" rowKey="id" dataSource={data.items} pagination={{ pageSize: 12 }}
          columns={[
            { title: '编号', dataIndex: 'code', width: 140 },
            { title: '类别', dataIndex: 'category', width: 120, render: (v) => <Tag color="orange">{v}</Tag> },
            { title: '对象', dataIndex: 'subject', width: 80 },
            { title: '单位', dataIndex: 'unit', width: 140 },
            { title: '问题', dataIndex: 'title', ellipsis: true },
            { title: '来源', dataIndex: 'source', width: 90 },
            { title: '状态', dataIndex: 'status', width: 80 },
            { title: '通报', dataIndex: 'exposure', width: 60, render: (v) => (v === '是' ? <Tag color="red">是</Tag> : '否') },
          ]} />
      </Card>
    </div>
  )
}

export default function Conduct() {
  const sub = useSub(BASE)
  return (
    <BoardPage icon={<FlagOutlined />} title="智慧党风" base={BASE}
      sub="报表勾稽与口径校验、异常波动提示；按问题台账生成监督清单、谈话提纲、通报草稿，经智能体润色后人工审核使用。"
      tabs={[{ key: '', label: '报表勾稽校验' }, { key: 'writer', label: '清单·提纲·通报' }, { key: 'ledger', label: '四风问题台账' }]}>
      {sub === '' && <ReportCheck />}
      {sub === 'writer' && <Writer />}
      {sub === 'ledger' && <Ledger />}
    </BoardPage>
  )
}
