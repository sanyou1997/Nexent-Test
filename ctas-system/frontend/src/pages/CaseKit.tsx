import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, Button, Card, Col, Descriptions, Drawer, Empty, Input, InputNumber, List, Popconfirm, Progress, Row, Segmented,
  Select, Space, Statistic, Table, Tabs, Tag, Tooltip, Typography, Upload, message,
} from 'antd'
import type { UploadFile } from 'antd'
import {
  ToolOutlined, InboxOutlined, ThunderboltOutlined, DownloadOutlined, DeleteOutlined, ReloadOutlined,
  ShareAltOutlined, EyeOutlined, WechatOutlined, PhoneOutlined, BankOutlined, PictureOutlined, FolderOpenOutlined,
} from '@ant-design/icons'
import { api, errMsg } from '../api/client'
import PageHeader from '../components/PageHeader'
import ToolAssistant, { AssistantDock } from '../components/nexent/ToolAssistant'
import RelationGraph, { CAT_COLOR, GraphData, Picked, RelationGraphHandle, wan, ymd } from '../components/RelationGraph'
import { LineTrend } from '../components/StatCharts'

interface FileRep {
  name: string; size: number; format?: string; sheets?: string[]; rows?: number; kept?: number
  dropped?: Record<string, number>; persons?: string[]; note?: string
}
interface Batch {
  id: number; kind: string; kind_label: string; name: string; status: string; progress: number; stage: string; error: string
  file_count: number; rows: number; persons: string[]; common: number; pairs: number
  date_min: number | null; date_max: number | null; created_at: string; finished_at: string; has_result: boolean
  files?: FileRep[]; tables?: { key: string; label: string; rows: number }[]; summary?: any; skipped?: string[]
}
interface TablePage { key: string; label: string; columns: string[]; total: number; total_all: number; page: number; size: number; rows: any[][] }

const STATUS_COLOR: Record<string, string> = { 完成: 'green', 失败: 'red', 转换中: 'blue', 排队中: 'default' }
const MONEY = new Set(['交易金额', '余额', '转入金额', '转出金额', '净转入金额', '总交易金额', '涉及金额', '对手交易总额',
  '存现金额', '1万以上存现金额', '取现金额', '1万以上取现金额', '总交易流水金额', '净流入', '余额（不含手动部分）'])
const DATES = new Set(['交易日期', '最早交易日期', '最晚交易日期', '第一笔交易日期', '最后一笔交易日期'])
const HIDDEN = new Set(['组'])
const WIDE = new Set(['本方户名集合', '交易摘要', '对方户名', '备注1', '交易行', '本方开户行', '对方开户行'])
const money = (v: any) => (typeof v === 'number'
  ? v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : (v ?? ''))
const dateRange = (b: Batch) => (b.date_min ? `${ymd(b.date_min)} 至 ${ymd(b.date_max || 0)}` : '—')

async function downloadBlob(url: string, fallback: string) {
  const res = await api.get(url, { responseType: 'blob', timeout: 600000 })
  const cd = String(res.headers['content-disposition'] || '')
  const m = /filename\*=UTF-8''([^;]+)/i.exec(cd) || /filename="?([^";]+)"?/i.exec(cd)
  const name = m ? decodeURIComponent(m[1]) : fallback
  const href = URL.createObjectURL(res.data)
  const a = document.createElement('a')
  a.href = href; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(href), 2000)
}

/** 办案技能包：随身技能包三套 Excel 宏工具的平台版（银行流水已开放；微信、话单建设中）+ 星链云图。 */
export default function CaseKit() {
  const [tab, setTab] = useState('bank')
  const [batches, setBatches] = useState<Batch[]>([])
  const [graphBatch, setGraphBatch] = useState<number | null>(null)

  const load = useCallback(async () => {
    try { setBatches((await api.get('/casekit/batches', { params: { kind: 'bank' } })).data) } catch (e) { message.error(errMsg(e)) }
  }, [])
  useEffect(() => { load() }, [load])
  const busy = batches.some((b) => b.status === '转换中' || b.status === '排队中')
  useEffect(() => {
    if (!busy) return
    const t = setInterval(load, 2000)
    return () => clearInterval(t)
  }, [busy, load])

  const openGraph = (id: number) => { setGraphBatch(id); setTab('graph') }
  return (
    <AssistantDock scene="casekit_assist" prompts={['最近一批流水里，两两转账净转入最多的前 5 个组合是谁？',
      '列出与 3 个及以上被调查人都有往来的共同对手', '每个人的存现、取现情况怎样？1 万元以上的有多少笔？']}>
      <div>
        <PageHeader icon={<ToolOutlined />} title="办案技能包"
          subtitle="随身技能包的平台版：批量导入 → 一键转换 → 按原工具各 sheet 模板出 Excel · 星链云图看人物资金关系 · 不用装 WPS、不用启用宏 · 数据与结果只归本部门" />
        <Tabs activeKey={tab} onChange={setTab} items={[
          { key: 'bank', label: <span><BankOutlined /> 银行流水 · 央地格式一键转换</span>,
            children: <BankTool batches={batches} reload={load} onGraph={openGraph} /> },
          { key: 'wechat', label: <span><WechatOutlined /> 微信数据清洗</span>, children: <Pending kind="wechat" /> },
          { key: 'cdr', label: <span><PhoneOutlined /> 话单清洗分析</span>, children: <Pending kind="cdr" /> },
          { key: 'graph', label: <span><ShareAltOutlined /> 星链云图</span>,
            children: <GraphTool batches={batches.filter((b) => b.status === '完成')} batchId={graphBatch} setBatchId={setGraphBatch} /> },
        ]} />
      </div>
    </AssistantDock>
  )
}

/* ============================== 银行流水 ============================== */

function BankTool({ batches, reload, onGraph }: { batches: Batch[]; reload: () => void; onGraph: (id: number) => void }) {
  const [files, setFiles] = useState<UploadFile[]>([])
  const [name, setName] = useState('')
  const [uploading, setUploading] = useState(false)
  const [pct, setPct] = useState(0)
  const [detailId, setDetailId] = useState<number | null>(null)

  const submit = async () => {
    if (!files.length) { message.warning('请先选择流水文件'); return }
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f.originFileObj as File, (f.originFileObj as any)?.webkitRelativePath || f.name))
    fd.append('name', name)
    setUploading(true); setPct(0)
    try {
      const { data } = await api.post('/casekit/bank', fd, {
        timeout: 0, onUploadProgress: (e) => e.total && setPct(Math.round((e.loaded / e.total) * 100)),
      })
      message.success(`已导入 ${data.file_count} 个文件，正在转换${data.skipped?.length ? `（跳过 ${data.skipped.length} 个不支持的文件）` : ''}`)
      setFiles([]); setName('')
      reload()
      setDetailId(data.id)
    } catch (e) { message.error(errMsg(e)) } finally { setUploading(false) }
  }

  const act = async (fn: () => Promise<any>, ok: string) => {
    try { await fn(); message.success(ok); reload() } catch (e) { message.error(errMsg(e)) }
  }

  return (
    <>
      <Card size="small" title={<><InboxOutlined /> 批量导入</>} style={{ marginBottom: 12 }}
        extra={<Typography.Text type="secondary" style={{ fontSize: 12 }}>一个文件对应一个账户，文件名建议「户名-账号或卡号-银行」</Typography.Text>}>
        <Row gutter={16}>
          <Col xs={24} lg={15}>
            <Upload.Dragger multiple fileList={files} beforeUpload={() => false}
              accept=".xlsx,.xls,.xlsm,.csv,.zip" onChange={({ fileList }) => setFiles(fileList)}
              style={{ padding: '6px 0' }}>
              <p className="ant-upload-drag-icon"><InboxOutlined /></p>
              <p className="ant-upload-text">把多个银行流水文件拖到这里，或点击选择（可多选）</p>
              <p className="ant-upload-hint">支持央地格式（含「流水信息」表）、粤数站模板、其他银行导出的 .xlsx / .xls / .csv；整个文件夹可打包成 .zip 上传</p>
            </Upload.Dragger>
            <Upload directory multiple showUploadList={false} beforeUpload={() => false}
              onChange={({ fileList }) => setFiles((old) => {
                const seen = new Set(old.map((f) => f.uid))
                return [...old, ...fileList.filter((f) => !seen.has(f.uid) && /\.(xlsx|xls|xlsm|csv)$/i.test(f.name))]
              })}>
              <Button size="small" type="link" icon={<FolderOpenOutlined />} style={{ paddingLeft: 0, marginTop: 4 }}>选择整个文件夹</Button>
            </Upload>
          </Col>
          <Col xs={24} lg={9}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Input placeholder="批次名称（可不填，按户名自动命名）" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
              <Button type="primary" size="large" block icon={<ThunderboltOutlined />} loading={uploading} onClick={submit}
                disabled={!files.length}>一键转换{files.length ? `（${files.length} 个文件）` : ''}</Button>
              {uploading && <Progress percent={pct} size="small" status="active" format={(p) => `上传 ${p}%`} />}
              <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
                输出与原工具一致：合并、存取现、两两转账、各账户简况、共同对手清单 / 总表、相同收支（含不含整百）；
                另加资金曲线（按月）与说明页。全部为确定性计算，不调用大模型。
              </Typography.Paragraph>
            </Space>
          </Col>
        </Row>
      </Card>

      <Table<Batch> rowKey="id" size="middle" dataSource={batches} pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: <Empty description="还没有导入过流水" /> }} scroll={{ x: 900 }}
        onRow={(r) => ({ onDoubleClick: () => setDetailId(r.id) })}
        columns={[
          { title: '批次', dataIndex: 'name', width: 280, render: (v, r) => (
            <div style={{ minWidth: 0 }}>
              <Typography.Link ellipsis style={{ display: 'block', maxWidth: 260 }} title={v} onClick={() => setDetailId(r.id)}>{v}</Typography.Link>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {r.file_count} 个文件{r.rows ? ` · ${r.rows.toLocaleString()} 笔` : ''} · {r.created_at}
              </Typography.Text>
            </div>
          ) },
          { title: '状态', dataIndex: 'status', width: 150, render: (v, r) => (v === '转换中' || v === '排队中')
            ? <Tooltip title={r.stage}><Progress percent={r.progress} size="small" status="active" /></Tooltip>
            : <Tooltip title={r.error || ''}><Tag color={STATUS_COLOR[v]}>{v}</Tag></Tooltip> },
          { title: '涉及人员', dataIndex: 'persons', ellipsis: { showTitle: false }, render: (v: string[]) => (
            <Tooltip title={v.join('、')}><span>{v.join('、') || '—'}</span></Tooltip>) },
          { title: '共同对手', dataIndex: 'common', width: 86, align: 'right' },
          { title: '交易日期', width: 200, render: (_, r) => <span style={{ whiteSpace: 'nowrap' }}>{dateRange(r)}</span> },
          { title: '操作', width: 220, fixed: 'right', render: (_, r) => (
            <Space size={0}>
              <Button size="small" type="link" icon={<EyeOutlined />} onClick={() => setDetailId(r.id)}>查看</Button>
              <Button size="small" type="link" icon={<DownloadOutlined />} disabled={!r.has_result}
                onClick={() => downloadBlob(`/casekit/batches/${r.id}/download`, `${r.name}.xlsx`).catch((e) => message.error(errMsg(e)))}>Excel</Button>
              <Button size="small" type="link" icon={<ShareAltOutlined />} disabled={r.status !== '完成'} onClick={() => onGraph(r.id)}>云图</Button>
              <Popconfirm title="删除该批次及其原件、结果？" onConfirm={() => act(() => api.delete(`/casekit/batches/${r.id}`), '已删除')}>
                <Tooltip title="删除"><Button size="small" type="link" danger icon={<DeleteOutlined />} aria-label="删除"
                  disabled={r.status === '转换中' || r.status === '排队中'} /></Tooltip>
              </Popconfirm>
            </Space>
          ) },
        ]} />

      <BatchDrawer id={detailId} onClose={() => setDetailId(null)} reload={reload} onGraph={onGraph}
        listed={batches.find((b) => b.id === detailId)} />
    </>
  )
}

function BatchDrawer({ id, onClose, reload, onGraph, listed }: {
  id: number | null; onClose: () => void; reload: () => void; onGraph: (id: number) => void; listed?: Batch
}) {
  const [b, setB] = useState<Batch | null>(null)
  const [tab, setTab] = useState('files')
  const status = listed?.status
  useEffect(() => {
    if (!id) { setB(null); return }
    setTab('files')
    api.get(`/casekit/batches/${id}`).then(({ data }) => setB(data)).catch((e) => message.error(errMsg(e)))
  }, [id, status])
  const s = b?.summary || {}
  const done = b?.status === '完成'
  return (
    <Drawer open={!!id} onClose={onClose} width="min(1280px, 94vw)" destroyOnClose
      title={b ? <span>{b.name} <Tag color={STATUS_COLOR[b.status]}>{b.status}</Tag></span> : '批次详情'}
      extra={b && (
        <Space>
          {done && <ToolAssistant scene="casekit_assist" buttonText="办案技能包助手" subject={{ kind: 'casekit', id: b.id, title: b.name }}
            prompts={['概括这批流水的资金特征：谁转入最多、谁和谁往来最密切', '共同对手里哪些是个人？分别和哪些被调查人往来？', '列出相同金额反复收支 10 次以上的情况']} />}
          {done && <Button icon={<ShareAltOutlined />} onClick={() => { onClose(); onGraph(b.id) }}>星链云图</Button>}
          {done && <Button type="primary" icon={<DownloadOutlined />}
            onClick={() => downloadBlob(`/casekit/batches/${b.id}/download`, `${b.name}.xlsx`).catch((e) => message.error(errMsg(e)))}>下载 Excel</Button>}
          {b.status === '失败' && <Button icon={<ReloadOutlined />}
            onClick={() => api.post(`/casekit/batches/${b.id}/rerun`).then(() => { message.success('已重新开始转换'); reload() }).catch((e) => message.error(errMsg(e)))}>重新转换</Button>}
        </Space>
      )}>
      {!b ? null : (
        <>
          {(b.status === '转换中' || b.status === '排队中') && (
            <Alert type="info" showIcon style={{ marginBottom: 12 }} message={`正在转换：${listed?.stage || b.stage}`}
              description={<Progress percent={listed?.progress ?? b.progress} status="active" />} />
          )}
          {b.status === '失败' && <Alert type="error" showIcon style={{ marginBottom: 12 }} message="转换失败" description={b.error} />}
          {done && (
            <Row gutter={12} style={{ marginBottom: 12 }}>
              <Col span={4}><Statistic title="文件" value={s.files} suffix="个" /></Col>
              <Col span={4}><Statistic title="有效笔数" value={s.rows} /></Col>
              <Col span={4}><Statistic title="剔除重复" value={s.dup} suffix="笔" /></Col>
              <Col span={4}><Statistic title="转入合计（万元）" value={wan(s.total_in || 0)} /></Col>
              <Col span={4}><Statistic title="转出合计（万元）" value={wan(s.total_out || 0)} /></Col>
              <Col span={4}><Statistic title="共同对手" value={s.common} suffix="个" /></Col>
            </Row>
          )}
          <Tabs activeKey={tab} onChange={setTab} destroyInactiveTabPane items={[
            { key: 'files', label: '导入情况', children: <FilesPane b={b} /> },
            ...(done ? (b.tables || []).filter((t) => !['customers', 'accounts_info', 'ysz_accounts'].includes(t.key) || t.rows > 0)
              .map((t) => ({ key: t.key, label: `${t.label}（${t.rows}）`,
                children: t.key === 'monthly'
                  ? <CurvePane id={b.id} persons={(s.persons || []).map((p: any) => p.name)} />
                  : <TablePane id={b.id} tk={t.key} persons={(s.persons || []).map((p: any) => p.name)} /> })) : []),
          ]} />
        </>
      )}
    </Drawer>
  )
}

function FilesPane({ b }: { b: Batch }) {
  const s = b.summary || {}
  return (
    <>
      {(s.persons || []).length > 0 && (
        <Descriptions size="small" bordered column={1} style={{ marginBottom: 12 }}>
          <Descriptions.Item label="交易日期">{dateRange(b)}</Descriptions.Item>
          <Descriptions.Item label="本方户名（笔数 · 转入 / 转出 万元）">
            {(s.persons || []).map((p: any) => (
              <Tag key={p.name} style={{ marginBottom: 4 }}>{p.name}（{p.rows} · {wan(p.in)} / {wan(p.out)}）</Tag>
            ))}
          </Descriptions.Item>
        </Descriptions>
      )}
      <Table<FileRep> size="small" rowKey="name" dataSource={b.files || []} pagination={false}
        columns={[
          { title: '文件', dataIndex: 'name', ellipsis: true },
          { title: '识别格式', dataIndex: 'format', width: 110, render: (v) => v ? <Tag color={v === '无法读取' || v === '无法识别' ? 'red' : v.includes('通用') ? 'orange' : 'blue'}>{v}</Tag> : <Tag>待转换</Tag> },
          { title: '读取行数', dataIndex: 'rows', width: 90, align: 'right' },
          { title: '有效笔数', dataIndex: 'kept', width: 90, align: 'right' },
          { title: '剔除', dataIndex: 'dropped', width: 160, render: (v) => Object.entries(v || {}).map(([k, n]) => `${k} ${n}`).join('；') },
          { title: '户名', dataIndex: 'persons', width: 160, render: (v) => (v || []).join('、') },
          { title: '说明', dataIndex: 'note', ellipsis: true },
        ]} />
      {(s.skipped || []).length > 0 && (
        <Alert type="warning" showIcon style={{ marginTop: 12 }} message={`跳过 ${s.skipped.length} 个文件`}
          description={s.skipped.slice(0, 20).join('；')} />
      )}
      {(s.notes || []).length > 0 && (
        <Card size="small" title="与原 Excel 工具的差异（原宏的统计漏洞按业务本意修正）" style={{ marginTop: 12 }}>
          <List size="small" dataSource={s.notes as string[]} renderItem={(t, i) => <List.Item>{i + 1}. {t}</List.Item>} />
        </Card>
      )}
    </>
  )
}

function TablePane({ id, tk, persons, lockPerson }: { id: number; tk: string; persons: string[]; lockPerson?: string }) {
  const [data, setData] = useState<TablePage | null>(null)
  const [loading, setLoading] = useState(false)
  const [q, setQ] = useState('')
  const [picked, setPerson] = useState<string | undefined>()
  const person = lockPerson ?? picked
  useEffect(() => { setPage(1) }, [lockPerson])
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(50)
  const [sort, setSort] = useState<{ col?: string; order?: string }>({})

  useEffect(() => {
    setLoading(true)
    api.get(`/casekit/batches/${id}/table/${tk}`, { params: { page, size, q, person, sort: sort.col, order: sort.order } })
      .then(({ data }) => setData(data)).catch((e) => message.error(errMsg(e))).finally(() => setLoading(false))
  }, [id, tk, page, size, q, person, sort.col, sort.order])

  const hasPerson = data?.columns.includes('本方户名')
  const groupIdx = data?.columns.indexOf('组') ?? -1
  const columns = (data?.columns || []).map((c, i) => ({ c, i })).filter(({ c }) => !HIDDEN.has(c)).map(({ c, i }) => ({
    title: c, key: c, dataIndex: i, sorter: true, ellipsis: WIDE.has(c),
    width: WIDE.has(c) ? 220 : (MONEY.has(c) ? 130 : undefined),
    align: (MONEY.has(c) || typeof data?.rows[0]?.[i] === 'number') && !DATES.has(c) ? 'right' as const : undefined,
    render: (v: any) => DATES.has(c) ? ymd(v) : MONEY.has(c) ? money(v) : (v ?? ''),
  }))
  return (
    <>
      <Space style={{ marginBottom: 10 }} wrap>
        <Input.Search allowClear placeholder="在文字列中查找（户名、摘要、账号…）" style={{ width: 300 }}
          onSearch={(v) => { setQ(v.trim()); setPage(1) }} />
        {hasPerson && persons.length > 0 && lockPerson === undefined && (
          <Select allowClear placeholder="按本方户名筛选" style={{ width: 180 }} value={person}
            onChange={(v) => { setPerson(v); setPage(1) }} options={persons.map((p) => ({ label: p, value: p }))} />
        )}
        {data && <Typography.Text type="secondary">共 {data.total.toLocaleString()} 行{data.total !== data.total_all ? `（全表 ${data.total_all.toLocaleString()} 行）` : ''}；默认顺序即原工具的排序</Typography.Text>}
      </Space>
      <Table size="small" loading={loading} rowKey={(_, i) => String(i)} dataSource={data?.rows || []} columns={columns as any}
        scroll={{ x: 'max-content', y: 520 }}
        rowClassName={(r: any) => (groupIdx >= 0 && r[groupIdx] % 2 === 0 ? 'cx-band' : '')}
        onChange={(_p, _f, sorter: any) => {
          const col = sorter?.order ? sorter.columnKey : undefined
          setSort({ col, order: sorter?.order === 'ascend' ? 'asc' : 'desc' }); setPage(1)
        }}
        pagination={{ current: page, pageSize: size, total: data?.total || 0, showSizeChanger: true, pageSizeOptions: [50, 100, 200],
          onChange: (p, s) => { setPage(p); setSize(s) } }} />
    </>
  )
}

function CurvePane({ id, persons }: { id: number; persons: string[] }) {
  const [person, setPerson] = useState<string>(persons[0] || '')
  const [rows, setRows] = useState<any[][]>([])
  const [cols, setCols] = useState<string[]>([])
  useEffect(() => {
    api.get(`/casekit/batches/${id}/curve`, { params: { person } })
      .then(({ data }) => { setRows(data.rows); setCols(data.columns) }).catch((e) => message.error(errMsg(e)))
  }, [id, person])
  const ix = (c: string) => cols.indexOf(c)
  const labels = rows.map((r) => String(r[ix('月份')]))
  const ser = (c: string) => rows.map((r) => Math.round(Number(r[ix(c)] || 0) / 100) / 100)
  return (
    <>
      <Space style={{ marginBottom: 10 }}>
        <Select style={{ width: 200 }} value={person} onChange={setPerson} options={persons.map((p) => ({ label: p, value: p }))} />
        <Typography.Text type="secondary">每月转入、转出金额（万元），悬停看当月数值；完整数据见下表与 Excel「资金曲线（按月）」</Typography.Text>
      </Space>
      {rows.length ? (
        <Card size="small" style={{ marginBottom: 12 }}>
          <LineTrend height={260} labels={labels} series={[
            { key: 'in', label: '转入（万元）', color: CAT_COLOR[0], values: ser('转入金额') },
            { key: 'out', label: '转出（万元）', color: CAT_COLOR[1], values: ser('转出金额') },
          ]} />
        </Card>
      ) : <Empty description="没有该人员的流水" />}
      <TablePane id={id} tk="monthly" persons={persons} lockPerson={person} />
    </>
  )
}

/* ============================== 星链云图 ============================== */

function GraphTool({ batches, batchId, setBatchId }: { batches: Batch[]; batchId: number | null; setBatchId: (v: number | null) => void }) {
  const [withIds, setWithIds] = useState<number[]>([])
  const [minWan, setMinWan] = useState<number | null>(0)
  const [limit, setLimit] = useState(200)
  const [mode, setMode] = useState('all')
  const [data, setData] = useState<GraphData | null>(null)
  const [loading, setLoading] = useState(false)
  const [picked, setPicked] = useState<Picked>(null)
  const [focus, setFocus] = useState<string | undefined>()
  const g = useRef<RelationGraphHandle>(null)
  const current = batchId ?? batches[0]?.id ?? null

  useEffect(() => {
    if (!current) { setData(null); return }
    setLoading(true); setPicked(null)
    api.get(`/casekit/batches/${current}/graph`, {
      params: { min_amount: (minWan || 0) * 10000, limit, mode, with_ids: withIds.filter((x) => x !== current).join(',') },
    }).then(({ data }) => setData(data)).catch((e) => message.error(errMsg(e))).finally(() => setLoading(false))
  }, [current, withIds, minWan, limit, mode])

  const names = useMemo(() => (data?.nodes || []).map((n) => n.name), [data])
  if (!batches.length) return <Empty description="先在「银行流水」里导入并转换一批流水，再来看星链云图" />
  const exportPng = () => {
    const url = g.current?.toPng()
    if (!url) return
    const a = document.createElement('a')
    a.href = url; a.download = `星链云图-${batches.find((b) => b.id === current)?.name || current}.png`; a.click()
  }
  return (
    <Row gutter={12}>
      <Col xs={24} xl={18}>
        <Space wrap style={{ marginBottom: 10 }}>
          <Select style={{ width: 280 }} value={current ?? undefined} onChange={(v) => { setBatchId(v); setWithIds([]) }}
            options={batches.map((b) => ({ label: b.name, value: b.id }))} />
          <Select mode="multiple" allowClear placeholder="合并其他批次一起看" style={{ minWidth: 200 }} maxTagCount={1}
            value={withIds} onChange={setWithIds}
            options={batches.filter((b) => b.id !== current).map((b) => ({ label: b.name, value: b.id }))} />
          <Segmented value={mode} onChange={(v) => setMode(String(v))} options={[
            { label: '全部', value: 'all' }, { label: '被调查人 + 共同对手', value: 'common' }, { label: '只看被调查人之间', value: 'subjects' },
          ]} />
          <InputNumber min={0} step={1} value={minWan} onChange={setMinWan} addonBefore="往来≥" addonAfter="万元" style={{ width: 170 }} />
          <Select value={limit} onChange={setLimit} style={{ width: 120 }}
            options={[100, 200, 500, 1000].map((n) => ({ label: `最多 ${n} 条线`, value: n }))} />
          <Select showSearch allowClear placeholder="定位某人" style={{ width: 150 }} value={focus}
            onChange={(v) => { setFocus(v); if (v) g.current?.focus(v) }} options={names.map((n) => ({ label: n, value: n }))} />
          <Button icon={<PictureOutlined />} onClick={exportPng} disabled={!data?.nodes.length}>导出图片</Button>
        </Space>
        {data?.truncated && <Alert type="info" showIcon style={{ marginBottom: 8 }}
          message={`往来较多，只显示金额最大的 ${data.links.length} 条（共 ${data.stats.candidates} 条）；被调查人之间、与共同对手的往来优先显示。可调高金额下限或连线数量。`} />}
        <div style={{ position: 'relative' }}>
          <RelationGraph ref={g} data={data} onPick={setPicked} />
          {loading && <div style={{ position: 'absolute', top: 10, right: 12, color: '#64748b', fontSize: 12 }}>加载中…</div>}
          {data && !data.nodes.length && !loading && (
            <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', pointerEvents: 'none' }}>
              <Empty description="当前条件下没有资金往来，试试降低金额下限" />
            </div>
          )}
        </div>
      </Col>
      <Col xs={24} xl={6}>
        <Card size="small" title="图例与说明" style={{ marginBottom: 12 }}>
          {(data?.categories || ['被调查人', '共同对手', '个人', '单位及其他']).map((c, i) => (
            <div key={c} style={{ display: 'flex', alignItems: 'center', gap: 8, lineHeight: '24px', fontSize: 13 }}>
              <i style={{ width: 10, height: 10, background: CAT_COLOR[i], display: 'inline-block',
                borderRadius: i === 1 ? 2 : i === 3 ? 3 : 10, transform: i === 1 ? 'rotate(45deg)' : undefined }} />{c}
            </div>
          ))}
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: '8px 0 0' }}>
            被调查人 = 导入流水的本方户名；共同对手 = 与 2 个及以上被调查人有往来的对方。线越粗往来越多，箭头指向净收款方；
            被调查人之间的往来用深橙色线，双方流水各记的同一笔已去重。节点按户名归并，同名不同人请以明细核对。
          </Typography.Paragraph>
          {data && <Typography.Paragraph style={{ fontSize: 12, margin: '8px 0 0' }}>
            被调查人 {data.stats.subjects} 人 · 共同对手 {data.stats.common ?? 0} 个 · 往来关系 {data.stats.edges} 条
          </Typography.Paragraph>}
        </Card>
        <Card size="small" title="点选详情">
          {!picked ? <Typography.Text type="secondary">点击图中的人或连线查看往来明细</Typography.Text>
            : picked.kind === 'node' ? (
              <Descriptions size="small" column={1}>
                <Descriptions.Item label="户名"><b>{picked.node.name}</b></Descriptions.Item>
                <Descriptions.Item label="类别"><Tag color={CAT_COLOR[picked.node.category]}>{data?.categories[picked.node.category]}</Tag></Descriptions.Item>
                <Descriptions.Item label="图中往来合计">{wan(picked.node.amount)} 万元</Descriptions.Item>
                {picked.node.subjects.length > 0 && <Descriptions.Item label="往来的被调查人">{picked.node.subjects.join('、')}</Descriptions.Item>}
              </Descriptions>
            ) : (
              <Descriptions size="small" column={1}>
                <Descriptions.Item label={`${picked.link.a} → ${picked.link.b}`}>{wan(picked.link.a_to_b)} 万元（{picked.link.a_to_b_n} 笔）</Descriptions.Item>
                <Descriptions.Item label={`${picked.link.b} → ${picked.link.a}`}>{wan(picked.link.b_to_a)} 万元（{picked.link.b_to_a_n} 笔）</Descriptions.Item>
                <Descriptions.Item label="起止日期">{ymd(picked.link.first)} 至 {ymd(picked.link.last)}</Descriptions.Item>
              </Descriptions>
            )}
        </Card>
      </Col>
    </Row>
  )
}

/* ============================== 建设中 ============================== */

const PENDING = {
  wechat: {
    title: '微信数据清洗', zip: 'casekit-wechat.zip',
    points: ['合并腾讯调回的开户信息与交易 / 支付记录（遍历子文件夹，UTF-8 文本）', '按表头自动判断 2025-05-01 前后两种格式，不用再选版本',
      '金额从「分」换算为「元」，按交易单号去重、按交易时间排序', '交易对手接入星链云图，与银行流水、话单一起看'],
  },
  cdr: {
    title: '话单清洗分析', zip: 'casekit-cdr.zip',
    points: ['合并省平台调取的开户信息、语音记录、短信记录', '高频通话对手（主被叫、工作日 / 周末、工作时间占比）、高频通话基站、号码列表（最常通话城市 Top3）',
      '共同对手分析、手机串号列表（按 TAC 对照表识别品牌型号）、亲情号码', '通话关系接入星链云图'],
  },
} as const

function Pending({ kind }: { kind: 'wechat' | 'cdr' }) {
  const p = PENDING[kind]
  return (
    <Card>
      <Alert type="info" showIcon message={`${p.title}：平台版正在复刻中`}
        description="已按原工具的宏代码梳理好口径，完成后与银行流水一样批量导入、一键转换、按原模板出 Excel。现阶段可下载原 Excel 宏工具使用（需 Windows + Excel / WPS，打开时启用宏）。" />
      <List size="small" style={{ marginTop: 12 }} header={<b>平台版将提供</b>} dataSource={[...p.points]}
        renderItem={(t) => <List.Item>{t}</List.Item>} />
      <Button style={{ marginTop: 8 }} icon={<DownloadOutlined />}
        onClick={() => downloadBlob(`/office/kit/${p.zip}`, p.zip).catch((e) => message.error(`下载失败：${errMsg(e)}（工具包由办公服务提供，请联系管理员）`))}>
        下载原 Excel 宏工具
      </Button>
    </Card>
  )
}
