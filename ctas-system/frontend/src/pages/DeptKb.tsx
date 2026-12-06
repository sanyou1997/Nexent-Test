import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Alert, Button, Drawer, Empty, Input, Popconfirm, Result, Select, Space, Spin, Switch, Table, Tag, Tooltip, Typography, Upload,
  message,
} from 'antd'
import type { UploadFile } from 'antd'
import {
  FolderOpenOutlined, InboxOutlined, DeleteOutlined, DownloadOutlined, EyeOutlined, ReloadOutlined, BookOutlined,
  LockOutlined, CopyOutlined, CloudUploadOutlined,
} from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'
import { api, errMsg } from '../api/client'
import PageHeader from '../components/PageHeader'
import { useAuth } from '../auth'

type SyncState = 'synced' | 'changed' | 'new' | 'processing' | 'off' | ''
interface Doc {
  id: number; title: string; category: string; filename: string; size: number; chars: number; in_kb: boolean; note: string
  uploader: string; created_at: string; updated_at: string; has_file: boolean; sync: SyncState; text?: string
}
interface SyncInfo {
  synced_at: string; kb: string; total: number; synced: number; changed: number; new: number; processing: number
  removed: string[]; in_sync: boolean; ever_synced: boolean
}
interface DeptRow { dept_id: number; name: string; docs: number; in_kb: number; pending: number; synced_at: string; link: string }
interface Overview {
  categories: string[]; public: { kb: string; regulations: number }; allowed: string[]; max_files: number; max_file_mb: number
  dept: { id: number; name: string } | null; link?: 'linked' | 'shared_mode' | 'not_opened'; sync?: SyncInfo; items?: Doc[]
  message?: string; admin?: boolean; depts?: DeptRow[]; sync_command?: string
}

const SYNC_TAG: Record<string, { label: string; color: string }> = {
  synced: { label: '已同步', color: 'green' },
  changed: { label: '有更新待同步', color: 'orange' },
  new: { label: '待同步', color: 'gold' },
  processing: { label: '入库中', color: 'blue' },
  off: { label: '不进智能体', color: 'default' },
}
const LINK: Record<string, { color: string; text: string }> = {
  linked: { color: 'green', text: '已联动：同步后本部门智能体即可检索' },
  shared_mode: { color: 'default', text: '共享租户模式：资料只在平台内可查，不进入智能体' },
  not_opened: { color: 'orange', text: '本部门 Nexent 租户未开通：资料暂不进入智能体' },
}
const kb = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`)

function LayerCard({ icon, title, children, extra }: { icon: React.ReactNode; title: string; children: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <div className="cx-card" style={{ padding: '12px 16px', flex: 1, minWidth: 300, display: 'flex', gap: 12, alignItems: 'flex-start' }}>
      <span style={{ width: 34, height: 34, borderRadius: 8, background: '#eef3ff', color: '#1d4ed8', flex: 'none',
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 17 }}>{icon}</span>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 600, color: '#0f172a' }}>{title}</div>
        <div style={{ fontSize: 12.5, color: '#475569', marginTop: 2, lineHeight: 1.7 }}>{children}</div>
      </div>
      {extra}
    </div>
  )
}

/** 平台管理员：看不到各部门资料，只看各部门联动概况（数量）与同步方式 */
function AdminView({ data }: { data: Overview }) {
  const copy = () => navigator.clipboard?.writeText(data.sync_command || '').then(() => message.success('已复制同步命令'))
  return (
    <>
      <Alert type="info" showIcon style={{ marginBottom: 12 }} message={data.message}
        description="各部门资料只对本部门可见，平台管理员看不到标题与内容；下表只有数量，供核对同步情况。" />
      <div className="cx-card" style={{ padding: 16, marginBottom: 12 }}>
        <Table<DeptRow> size="small" rowKey="dept_id" pagination={false} dataSource={data.depts || []} columns={[
          { title: '部门', dataIndex: 'name' },
          { title: '资料份数', dataIndex: 'docs', width: 100 },
          { title: '进入智能体', dataIndex: 'in_kb', width: 110 },
          { title: '待同步', dataIndex: 'pending', width: 90, render: (v: number) => (v ? <Tag color="orange" bordered={false}>{v}</Tag> : 0) },
          { title: '最近同步', dataIndex: 'synced_at', width: 150, render: (v: string) => v || '—' },
          { title: '联动', dataIndex: 'link', render: (v: string) => <Tag color={LINK[v]?.color} bordered={false}>{LINK[v]?.text || v}</Tag> },
        ]} />
      </div>
      <div className="cx-card" style={{ padding: 16, fontSize: 13, lineHeight: 1.8 }}>
        <b>如何同步进各部门智能体</b>：入库必须走 Nexent 自身流水线，在部署机上执行（只同步有变化的部门，没有变化几秒内结束）：
        <div style={{ margin: '8px 0', padding: '6px 10px', background: '#f6f8fb', borderRadius: 6, fontFamily: 'Consolas, monospace' }}>
          {data.sync_command}
        </div>
        <Button size="small" icon={<CopyOutlined />} onClick={copy}>复制命令</Button>
        <div style={{ color: '#64748b', marginTop: 8 }}>
          建议加入定时任务（每 5 分钟一次），见《Docker部署说明》；部署脚本开通部门租户时会建好各部门的「本部门资料库」并绑定给场景智能体。
        </div>
      </div>
    </>
  )
}

export default function DeptKb() {
  const nav = useNavigate()
  const { can } = useAuth()
  const [data, setData] = useState<Overview | null>(null)
  const [loading, setLoading] = useState(false)
  const [files, setFiles] = useState<UploadFile[]>([])
  const [category, setCategory] = useState('工作制度')
  const [uploading, setUploading] = useState(false)
  const [report, setReport] = useState<{ added: Doc[]; skipped: { file: string; reason: string }[]; failed: { file: string; error: string }[] } | null>(null)
  const [q, setQ] = useState('')
  const [cat, setCat] = useState<string | undefined>()
  const [view, setView] = useState<Doc | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const { data } = await api.get<Overview>('/dept-kb')
      setData(data)
    } catch (e) {
      message.error(errMsg(e))
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => { load() }, [load])

  const items = useMemo(() => (data?.items || []).filter((d) =>
    (!q || d.title.includes(q) || d.filename.includes(q)) && (!cat || d.category === cat)), [data, q, cat])

  const doUpload = async () => {
    if (!files.length) return
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f as unknown as File))
    fd.append('category', category)
    setUploading(true)
    try {
      const { data: r } = await api.post('/dept-kb/upload', fd, { timeout: 900000 })
      setReport(r)
      setFiles([])
      if (r.added.length) message.success(`已入库 ${r.added.length} 份`)
      load()
    } catch (e) {
      message.error(errMsg(e))
    } finally {
      setUploading(false)
    }
  }

  const patch = async (d: Doc, body: Partial<Pick<Doc, 'title' | 'category' | 'in_kb'>>) => {
    try {
      const { data: r } = await api.patch<Doc>(`/dept-kb/${d.id}`, body)
      if (view?.id === d.id) setView({ ...view, ...r })
      load()
    } catch (e) {
      message.error(errMsg(e))
    }
  }
  const remove = async (d: Doc) => {
    try {
      await api.delete(`/dept-kb/${d.id}`)
      message.success('已删除；下次同步时从本部门智能体的知识库中移除')
      if (view?.id === d.id) setView(null)
      load()
    } catch (e) {
      message.error(errMsg(e))
    }
  }
  const open = async (d: Doc) => {
    try {
      const { data: r } = await api.get<Doc>(`/dept-kb/${d.id}`)
      setView({ ...r, sync: d.sync })
    } catch (e) {
      message.error(errMsg(e))
    }
  }
  const download = async (d: Doc) => {
    try {
      const res = await api.get(`/dept-kb/${d.id}/file`, { responseType: 'blob', timeout: 300000 })
      const a = document.createElement('a')
      a.href = URL.createObjectURL(res.data)
      a.download = d.filename || `${d.title}`
      a.click()
      URL.revokeObjectURL(a.href)
    } catch (e) {
      message.error(errMsg(e))
    }
  }

  const header = (
    <PageHeader title="本部门资料库" icon={<FolderOpenOutlined />}
      subtitle={data?.dept ? `${data.dept.name}专用 · 只对本部门可见 · 与公共法规库一起供本部门智能体检索`
        : '各部门的私有资料库：只对本部门可见，与公共法规库一起供本部门智能体检索'}
      extra={<Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>} />
  )
  if (!data) return <>{header}<div style={{ padding: 48, textAlign: 'center' }}><Spin /></div></>
  if (!data.dept) {
    return <>{header}{data.admin ? <AdminView data={data} />
      : <Result status="info" title="本账号不属于业务部门" subTitle={data.message} />}</>
  }

  const s = data.sync
  const pending = s ? s.changed + s.new + s.processing + s.removed.length : 0
  const link = LINK[data.link || 'not_opened']
  return (
    <>
      {header}
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginBottom: 12 }}>
        <LayerCard icon={<BookOutlined />} title="公共库 · 法规库"
          extra={can('regulations') ? <Button size="small" onClick={() => nav('/regulations')}>查看</Button> : undefined}>
          平台管理员统一维护，各部门只读；进入智能体问答的 {data.public.regulations} 部（现行有效，以及带标注的业务指引、参考资料）。
          每个部门的智能体都检索同一份公共库。
        </LayerCard>
        <LayerCard icon={<LockOutlined />} title={`本部门资料 · ${data.dept.name}`}>
          共 {data.items?.length || 0} 份，进入智能体 {s?.total || 0} 份
          {' · '}<Tag color={link.color} bordered={false} style={{ marginInlineEnd: 0 }}>{link.text}</Tag>
          <br />
          {data.link === 'linked' && (s?.ever_synced
            ? <>最近同步 {s.synced_at}{pending ? <>，<b style={{ color: '#d97706' }}>{pending} 项待同步</b>（运维定时同步，一般几分钟）</> : '，已全部同步'}</>
            : <>尚未同步过：首次同步后，本部门智能体即可检索这些资料</>)}
          {s && s.removed.length > 0 && <div style={{ color: '#b45309' }}>已删除、待从智能体知识库移除：{s.removed.join('、')}</div>}
        </LayerCard>
      </div>

      <div className="cx-card" style={{ padding: 16, marginBottom: 12 }}>
        <Space style={{ marginBottom: 10 }} wrap>
          <span>分类</span>
          <Select value={category} onChange={setCategory} style={{ width: 140 }}
            options={data.categories.map((c) => ({ value: c, label: c }))} />
          <Typography.Text type="secondary" style={{ fontSize: 12.5 }}>
            支持 {data.allowed.join(' / ')}，一次最多 {data.max_files} 个、每个不超过 {data.max_file_mb}MB；同一文件不会重复入库
          </Typography.Text>
        </Space>
        <Upload.Dragger multiple fileList={files} accept={data.allowed.join(',')}
          beforeUpload={(f) => { setFiles((old) => [...old, f]); return false }}
          onRemove={(f) => setFiles((old) => old.filter((x) => x.uid !== f.uid))}>
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p className="ant-upload-text">点击或拖入本部门资料（制度、指引、典型案例、会议纪要等）</p>
          <p className="ant-upload-hint">资料只对本部门可见；同步后，本部门的智能体回答问题时会一并参考（标注为「本部门资料」，不作为法规依据）</p>
        </Upload.Dragger>
        <div style={{ marginTop: 10, display: 'flex', justifyContent: 'flex-end' }}>
          <Button type="primary" icon={<CloudUploadOutlined />} disabled={!files.length} loading={uploading} onClick={doUpload}>
            上传 {files.length ? `${files.length} 个文件` : ''}
          </Button>
        </div>
        {report && (report.skipped.length > 0 || report.failed.length > 0) && (
          <Alert style={{ marginTop: 10 }} type={report.failed.length ? 'warning' : 'info'} showIcon closable onClose={() => setReport(null)}
            message={`入库 ${report.added.length} 份${report.skipped.length ? `，跳过 ${report.skipped.length} 份` : ''}${report.failed.length ? `，失败 ${report.failed.length} 份` : ''}`}
            description={<>
              {report.skipped.map((x) => <div key={`s${x.file}`}>跳过 {x.file}：{x.reason}</div>)}
              {report.failed.map((x) => <div key={`f${x.file}`}>失败 {x.file}：{x.error}</div>)}
            </>} />
        )}
      </div>

      <div className="cx-card" style={{ padding: 16 }}>
        <Space style={{ marginBottom: 10 }} wrap>
          <Input.Search allowClear placeholder="按标题 / 文件名查找" onSearch={setQ} onChange={(e) => !e.target.value && setQ('')} style={{ width: 260 }} />
          <Select allowClear placeholder="全部分类" value={cat} onChange={setCat} style={{ width: 140 }}
            options={data.categories.map((c) => ({ value: c, label: c }))} />
        </Space>
        <Table<Doc> rowKey="id" size="middle" dataSource={items} loading={loading}
          locale={{ emptyText: <Empty description="本部门还没有上传资料" /> }}
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          columns={[
            { title: '标题', dataIndex: 'title', render: (v: string, d) => <a onClick={() => open(d)}>{v}</a> },
            { title: '分类', dataIndex: 'category', width: 110, render: (v: string) => <Tag bordered={false}>{v}</Tag> },
            { title: '字数', dataIndex: 'chars', width: 90, render: (v: number) => v.toLocaleString() },
            { title: '大小', dataIndex: 'size', width: 90, render: kb },
            { title: '上传人', dataIndex: 'uploader', width: 160, ellipsis: true },
            { title: '上传时间', dataIndex: 'created_at', width: 150 },
            {
              title: '智能体联动', dataIndex: 'sync', width: 120,
              render: (v: SyncState) => (data.link === 'linked' || v === 'off'
                ? <Tag color={SYNC_TAG[v]?.color} bordered={false}>{SYNC_TAG[v]?.label || '—'}</Tag>
                : <Typography.Text type="secondary">仅平台内可查</Typography.Text>),
            },
            {
              title: <Tooltip title="关闭后资料仍保留在本库，但不再供智能体检索（下次同步时从智能体知识库移除）">进入智能体</Tooltip>,
              dataIndex: 'in_kb', width: 100, render: (v: boolean, d) => <Switch size="small" checked={v} onChange={(x) => patch(d, { in_kb: x })} />,
            },
            {
              title: '操作', width: 130, render: (_: unknown, d) => (
                <Space size={2}>
                  <Tooltip title="查看正文"><Button type="text" size="small" icon={<EyeOutlined />} onClick={() => open(d)} /></Tooltip>
                  {d.has_file && <Tooltip title="下载原件"><Button type="text" size="small" icon={<DownloadOutlined />} onClick={() => download(d)} /></Tooltip>}
                  <Popconfirm title="删除这份资料？" description="原件与正文一并删除；下次同步时从本部门智能体的知识库中移除。" onConfirm={() => remove(d)}>
                    <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]} />
      </div>

      <Drawer width={760} open={!!view} onClose={() => setView(null)} destroyOnClose
        title={view && <Typography.Text editable={{ onChange: (t) => t.trim() && t !== view.title && patch(view, { title: t }) }}>{view.title}</Typography.Text>}>
        {view && (
          <>
            <Space wrap style={{ marginBottom: 12 }}>
              <Select size="small" value={view.category} style={{ width: 130 }} onChange={(c) => patch(view, { category: c })}
                options={data.categories.map((c) => ({ value: c, label: c }))} />
              <Tag bordered={false}>{view.chars.toLocaleString()} 字</Tag>
              <Tag bordered={false}>{view.filename}</Tag>
              <span style={{ color: '#64748b', fontSize: 12.5 }}>{view.uploader} · {view.created_at}</span>
            </Space>
            {view.note && <div style={{ color: '#64748b', fontSize: 12.5, marginBottom: 8 }}>抽取：{view.note}</div>}
            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.85, fontSize: 14, background: '#f8fafc', padding: '12px 16px', borderRadius: 8 }}>
              {view.text}
            </div>
          </>
        )}
      </Drawer>
    </>
  )
}
