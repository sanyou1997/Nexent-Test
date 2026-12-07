import { useCallback, useEffect, useState } from 'react'
import { Alert, Button, Card, Empty, Input, Modal, Popconfirm, Select, Space, Table, Tag, Upload, message } from 'antd'
import { SafetyOutlined, UploadOutlined, FileTextOutlined, DeleteOutlined, CopyOutlined } from '@ant-design/icons'
import { api, errMsg } from '../../api/client'
import { useAuth } from '../../auth'
import { AiBox, BoardPage, Dist, SourceBox, Stat, useSub } from './kit'

const BASE = '/inspection'
const CAT_COLOR: Record<string, string> = { 会议纪要: 'blue', 财务凭证: 'gold', 合同协议: 'purple', 制度文件: 'cyan', 人事资料: 'green', 工作报告: 'geekblue', 其他: 'default' }

function mark(text: string, terms: string[]) {
  if (!terms.length) return text
  const re = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'g')
  return text.split(re).map((s, i) => (terms.includes(s) ? <mark key={i} className="bd-mark">{s}</mark> : s))
}

function PageViewer({ hit, terms, onClose }: { hit: { doc_id: number; page: number; line: number } | null; terms: string[]; onClose: () => void }) {
  const [data, setData] = useState<any>(null)
  const [page, setPage] = useState(1)
  useEffect(() => { if (hit) setPage(hit.page) }, [hit])
  useEffect(() => {
    if (!hit) return
    api.get(`${BASE}/docs/${hit.doc_id}/page/${page}`).then((r) => setData(r.data)).catch((e) => message.error(errMsg(e)))
  }, [hit, page])
  useEffect(() => {
    const el = document.querySelector('.bd-page-view .ln.on')
    el?.scrollIntoView({ block: 'center' })
  }, [data])
  return (
    <Modal open={!!hit} onCancel={onClose} footer={null} width={820} title={data ? `${data.name} · 第 ${page} / ${data.page_count} 页` : '原文'}>
      {data && (
        <>
          <Space style={{ marginBottom: 8 }}>
            <Button size="small" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</Button>
            <Button size="small" disabled={page >= data.page_count} onClick={() => setPage(page + 1)}>下一页</Button>
            <Tag color={CAT_COLOR[data.category]}>{data.category}</Tag>
          </Space>
          <div className="bd-page-view">
            {data.lines.map((l: string, i: number) => (
              <div key={i} className={`ln${hit && page === hit.page && i + 1 === hit.line ? ' on' : ''}`}>
                <span>{i + 1}</span><span>{mark(l, terms)}</span>
              </div>
            ))}
          </div>
        </>
      )}
    </Modal>
  )
}

function Catalog() {
  const { user } = useAuth()
  const [docs, setDocs] = useState<any>({ items: [], catalog: [] })
  const [cat, setCat] = useState('')
  const [q, setQ] = useState('')
  const [res, setRes] = useState<any>(null)
  const [hit, setHit] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => { api.get(`${BASE}/docs`).then((r) => setDocs(r.data)).catch((e) => message.error(errMsg(e))) }, [])
  useEffect(() => { load() }, [load])
  const search = async (v: string) => {
    setQ(v)
    if (!v.trim()) { setRes(null); return }
    try { setRes((await api.get(`${BASE}/search`, { params: { q: v } })).data) } catch (e) { message.error(errMsg(e)) }
  }
  const upload = async (_: File, list: File[]) => {
    if (_ !== list[0]) return false
    const fd = new FormData()
    list.forEach((f) => fd.append('files', f))
    setBusy(true)
    try {
      const r = await api.post(`${BASE}/docs`, fd)
      message.success(`已导入 ${r.data.done.length} 份${r.data.failed.length ? `，${r.data.failed.length} 份失败` : ''}`)
      r.data.failed.forEach((f: any) => message.warning(`${f.name}：${f.error}`))
      load()
    } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
    return false
  }
  const del = async (id: number) => { try { await api.delete(`${BASE}/docs/${id}`); load() } catch (e) { message.error(errMsg(e)) } }
  const shown = docs.items.filter((d: any) => !cat || d.category === cat)
  return (
    <div className="bd-grid" style={{ gridTemplateColumns: 'minmax(0, 2fr) minmax(0, 3fr)' }}>
      <Card size="small" title={`智能目录（${docs.items.length} 份）`} extra={user?.role !== 'leader' && (
        <Upload multiple accept=".pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.bmp,.tif,.tiff" showUploadList={false} beforeUpload={upload}>
          <Button size="small" type="primary" icon={<UploadOutlined />} loading={busy}>导入调阅资料</Button>
        </Upload>
      )}>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
          <Tag.CheckableTag checked={!cat} onChange={() => setCat('')}>全部 {docs.items.length}</Tag.CheckableTag>
          {docs.catalog.map(([k, n]: [string, number]) => (
            <Tag.CheckableTag key={k} checked={cat === k} onChange={() => setCat(cat === k ? '' : k)}>{k} {n}</Tag.CheckableTag>
          ))}
        </div>
        <Table size="small" rowKey="id" dataSource={shown} pagination={{ pageSize: 10 }}
          columns={[
            { title: '资料', dataIndex: 'name', ellipsis: true, render: (v, r: any) => <a onClick={() => setHit({ doc_id: r.id, page: 1, line: 0 })}><FileTextOutlined /> {v}</a> },
            { title: '目录', dataIndex: 'category', width: 90, render: (v) => <Tag color={CAT_COLOR[v]}>{v}</Tag> },
            { title: '页', dataIndex: 'page_count', width: 44 },
            {
              title: '', width: 40, render: (_, r: any) => user?.role !== 'leader' && (
                <Popconfirm title={`删除「${r.name}」？`} onConfirm={() => del(r.id)}><Button size="small" type="text" danger icon={<DeleteOutlined />} /></Popconfirm>
              ),
            },
          ]} />
        <div className="bd-note">PDF 按原页码，Word / 文本按每 40 行一页，图片（凭证影像）经图文识别后检索。</div>
      </Card>
      <Card size="small" title="凭证与资料检索（命中定位到页 / 行）">
        <Input.Search enterButton="检索" allowClear placeholder="关键词，空格分隔多个（如：加班补助 补签）" onSearch={search} />
        {res && (
          <>
            <div className="cx-muted" style={{ margin: '8px 0' }}>命中 {res.docs} 份资料、{res.hits.length} 行</div>
            <Table size="small" rowKey={(r: any) => `${r.doc_id}-${r.page}-${r.line}`} dataSource={res.hits} pagination={{ pageSize: 12 }}
              columns={[
                { title: '资料', dataIndex: 'name', width: 200, ellipsis: true },
                { title: '位置', width: 110, render: (_, r: any) => <a onClick={() => setHit(r)}>第 {r.page} 页 第 {r.line} 行</a> },
                { title: '命中内容', dataIndex: 'text', render: (v) => <span>{mark(v, res.terms)}</span> },
              ]} />
          </>
        )}
        {!res && <Empty description="导入调阅资料后可按关键词检索，点击位置查看原文" />}
      </Card>
      <PageViewer hit={hit} terms={q.split(/\s+/).filter(Boolean)} onClose={() => setHit(null)} />
    </div>
  )
}

const TALK_SAMPLE = '问：你和某建筑工程有限公司负责人李某是什么关系？\n答：我不认识李某，只是工作上见过。\n'
  + '问：办公楼维修工程为什么没有公开招标？\n答：当时工期紧，党组会研究同意先实施，大概是8月份，具体记不清了。\n'
  + '问：春节前后有没有收过李某的钱物？\n答：没有收过。\n问：有人反映你收了李某2万元礼金？\n答：李某春节来拜年，给过一个红包，里面好像是1万元礼金，我后来退了。\n'
  + '答：工程款付款审批单是我签的字，会议记录是事后补的。'

function Talk({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const run = async () => { try { setRes((await api.post(`${BASE}/talk`, { text })).data) } catch (e) { message.error(errMsg(e)) } }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="谈话记录（可先用「语音识别」把录音转写成文字）">
          <SourceBox seg="inspection" value={text} onChange={setText} rows={12} samples={[{ label: '示例：谈话记录', text: TALK_SAMPLE }]} />
          <Button type="primary" style={{ marginTop: 10 }} disabled={!text.trim()} onClick={run}>梳理要点</Button>
        </Card>
        <AiBox agent="ctas_analyst" disabled={!text.trim()} title="谈话分析（智能体）"
          prompt={() => `请分析下面的巡察谈话记录，输出三部分：一、谈话要点（逐条，引用原话）；二、前后矛盾点（指出矛盾的两处原话）；三、待核事项清单（需调取哪些资料、找谁核实）。不下结论。\n\n${text}`} />
      </div>
      <Card size="small" title="梳理结果（规则引擎）">
        {!res ? <Empty description="粘贴或导入谈话记录后点「梳理要点」" /> : (
          <>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>要点（{res.points.length}）</div>
            {res.points.map((s: string, i: number) => <div key={i} className="bd-quote">{s}</div>)}
            <div style={{ fontWeight: 600, margin: '12px 0 6px' }}>矛盾点（{res.conflicts.length}）</div>
            {res.conflicts.map((c: any, i: number) => (
              <div key={i} className="bd-issue conflict" style={{ display: 'block' }}>
                <div><Tag color="red">{c.topic}</Tag>{c.msg}</div>
                <div className="bd-quote">① {c.a}</div><div className="bd-quote">② {c.b}</div>
              </div>
            ))}
            {!res.conflicts.length && <div className="cx-muted">未发现明显矛盾</div>}
            <div style={{ fontWeight: 600, margin: '12px 0 6px' }}>待核事项（{res.todo.length}）</div>
            {res.todo.map((t: any, i: number) => <div key={i} className="bd-issue miss"><Tag color="orange">待核</Tag><span>{t.text}<div className="cx-muted">{t.why}</div></span></div>)}
          </>
        )}
      </Card>
    </div>
  )
}

function useLedger() {
  const [data, setData] = useState<any>(null)
  useEffect(() => { api.get(`${BASE}/ledger`).then((r) => setData(r.data)).catch((e) => message.error(errMsg(e))) }, [])
  return data
}

function Draft() {
  const led = useLedger()
  const [fid, setFid] = useState<number | null>(null)
  const [content, setContent] = useState('')
  const [res, setRes] = useState<any>(null)
  const findings = (led?.items || []).flatMap((i: any) => i.findings.map((f: any) => ({ ...f, insp: `${i.target} · ${i.round_name}` })))
  const run = async () => { try { setRes((await api.post(`${BASE}/draft`, { finding_id: fid, content })).data) } catch (e) { message.error(errMsg(e)) } }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="选择问题（或直接填写问题描述）">
          <Select allowClear showSearch optionFilterProp="label" style={{ width: '100%' }} placeholder="从巡察问题清单选择" value={fid ?? undefined}
            onChange={(v) => { setFid(v ?? null); setContent('') }}
            options={findings.map((f: any) => ({ value: f.id, label: `[${f.insp}] ${f.content}` }))} />
          <Input.TextArea rows={4} style={{ marginTop: 8 }} value={content} placeholder="或直接填写问题描述"
            onChange={(e) => { setContent(e.target.value); setFid(null) }} />
          <Button type="primary" style={{ marginTop: 10 }} disabled={!fid && !content.trim()} onClick={run}>生成底稿</Button>
        </Card>
        <AiBox agent="ctas_writer" disabled={!res} title="完善底稿（智能体）" buttonText="完善"
          prompt={() => `请把下面的巡察问题底稿完善为规范表述：事实描述要素齐全（时间、单位、金额、经过），证据索引保持原样，适用条款只用给出的条款，不得编造事实；缺少的写【待核实】。\n\n${res?.text || ''}`} />
      </div>
      <Card size="small" title="问题底稿（草稿，人工确认后使用）" extra={res && <Button size="small" icon={<CopyOutlined />}
        onClick={() => { navigator.clipboard?.writeText(res.text); message.success('已复制') }}>复制</Button>}>
        {res ? <pre className="bd-pre">{res.text}</pre> : <Empty description="选择问题后生成：事实描述 + 证据索引（调阅资料命中页 / 行）+ 适用条款" />}
      </Card>
    </div>
  )
}

function Match({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const run = async () => { try { setRes((await api.post(`${BASE}/match`, { text })).data) } catch (e) { message.error(errMsg(e)) } }
  return (
    <div className="bd-grid">
      <Card size="small" title="问题描述">
        <Input.TextArea rows={5} value={text} onChange={(e) => setText(e.target.value)} placeholder="如：以加班补助名义违规发放津补贴，大额支出事后补签" />
        <Space style={{ marginTop: 10 }}>
          <Button type="primary" disabled={!text.trim()} onClick={run}>匹配条款与定性</Button>
          {['违规发放津补贴', '工程未公开招标、大额支出未集体研究', '惠农补贴优亲厚友', '公车私用'].map((s) => (
            <Button key={s} size="small" type="dashed" onClick={() => setText(s)}>{s}</Button>
          ))}
        </Space>
      </Card>
      <Card size="small" title="问题—条款—定性">
        {!res ? <Empty description="输入问题描述后匹配" /> : (
          <>
            <Alert type="info" showIcon message={res.note} style={{ marginBottom: 10 }} />
            <Table size="small" rowKey="problem" dataSource={res.matches} pagination={false}
              columns={[
                { title: '问题', dataIndex: 'problem', width: 160 },
                { title: '适用条款', dataIndex: 'clause' },
                { title: '定性参考', dataIndex: 'nature', width: 150, render: (v) => <Tag color="red">{v}</Tag> },
              ]} />
            <div style={{ fontWeight: 600, margin: '12px 0 6px' }}>法规库检索</div>
            {res.regulations.map((h: any, i: number) => <div key={i} className="bd-quote"><b>《{h.regulation}》{h.article_no}</b>：{h.content}</div>)}
          </>
        )}
      </Card>
    </div>
  )
}

function Report() {
  const led = useLedger()
  const [iid, setIid] = useState<number | null>(null)
  const [res, setRes] = useState<any>(null)
  const run = async () => { try { setRes((await api.post(`${BASE}/report`, { inspection_id: iid })).data) } catch (e) { message.error(errMsg(e)) } }
  return (
    <div className="bd-grid">
      <div className="bd-col">
        <Card size="small" title="选择巡察">
          <Select style={{ width: '100%' }} placeholder="选择巡察对象" value={iid ?? undefined} onChange={setIid}
            options={(led?.items || []).map((i: any) => ({ value: i.id, label: `${i.round_name} · ${i.target}（${i.findings.length} 个问题）` }))} />
          <Button type="primary" style={{ marginTop: 10 }} disabled={!iid} onClick={run}>按「四个聚焦」生成框架与初稿</Button>
          {res && res.groups.map((g: any) => (
            <div key={g.title} style={{ marginTop: 10 }}>
              <b>{g.title}</b> <Tag>{g.items.length}</Tag>
              {g.items.map((f: any, i: number) => <div key={i} className="bd-quote">{f.content}</div>)}
            </div>
          ))}
        </Card>
        <AiBox agent="ctas_writer" disabled={!res} title="扩写初稿（公文写作智能体）" buttonText="扩写"
          prompt={() => `请依据下面的巡察报告框架扩写为报告初稿，按「四个聚焦」分节，每个问题写清表现和危害，不得编造未列出的事实和数据，缺少的写【待补充】。\n\n${res?.draft || ''}`} />
      </div>
      <Card size="small" title="报告初稿（框架）">
        {res ? <pre className="bd-pre">{res.draft}</pre> : <Empty description="选择巡察对象后生成" />}
      </Card>
    </div>
  )
}

function History({ text, setText }: { text: string; setText: (v: string) => void }) {
  const [res, setRes] = useState<any>(null)
  const run = async () => { try { setRes((await api.post(`${BASE}/history`, { text })).data) } catch (e) { message.error(errMsg(e)) } }
  return (
    <div className="bd-col">
      <Card size="small" title="本轮发现的问题">
        <Space.Compact style={{ width: '100%' }}>
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="如：违规发放津补贴、惠农补贴优亲厚友" onPressEnter={run} />
          <Button type="primary" disabled={!text.trim()} onClick={run}>与历史问题库比对</Button>
        </Space.Compact>
      </Card>
      {res && (
        <Card size="small" title={res.summary}>
          {res.repeat_targets.length > 0 && <Alert type="error" showIcon style={{ marginBottom: 10 }}
            message={`反复发生：${res.repeat_targets.join('、')} 在不同轮次巡察中出现同类问题，请关注上轮整改实效`} />}
          <Table size="small" rowKey="id" dataSource={res.items} pagination={false}
            columns={[
              { title: '巡察', dataIndex: 'inspection', width: 240 },
              { title: '问题', dataIndex: 'content' },
              { title: '同类', dataIndex: 'same_type', width: 60, render: (v) => (v ? <Tag color="red">同类</Tag> : '') },
              { title: '相似度', dataIndex: 'sim', width: 70, render: (v) => `${Math.round(v * 100)}%` },
              { title: '整改', dataIndex: 'fix_status', width: 80, render: (v) => <Tag color={v === '已销号' ? 'green' : 'orange'}>{v}</Tag> },
              { title: '成效', dataIndex: 'fix_effect', width: 70 },
            ]} />
        </Card>
      )}
    </div>
  )
}

function Ledger() {
  const led = useLedger()
  if (!led) return <Card loading />
  return (
    <div className="bd-col">
      <div className="bd-grid-4">
        <Stat label="巡察轮次 / 对象" value={led.stats.inspections} />
        <Stat label="发现问题" value={led.stats.findings} tone="orange" />
        <Stat label="已销号" value={(led.stats.fix_status.find((x: any) => x[0] === '已销号') || [0, 0])[1]} tone="green" />
        <Stat label="超期未整改" value={led.items.flatMap((i: any) => i.findings).filter((f: any) => f.overdue).length} tone="red" />
      </div>
      <div className="bd-grid">
        <Dist title="问题类别" data={led.stats.category} color="#c2410c" />
        <Dist title="整改状态" data={led.stats.fix_status} color="#15803d" />
      </div>
      <Card size="small" title="巡察台账">
        <Table size="small" rowKey="id" dataSource={led.items} pagination={false}
          expandable={{
            defaultExpandAllRows: true,
            expandedRowRender: (r: any) => (
              <Table size="small" rowKey="id" dataSource={r.findings} pagination={false}
                columns={[
                  { title: '问题', dataIndex: 'content' },
                  { title: '类别', dataIndex: 'category', width: 100 },
                  { title: '程度', dataIndex: 'severity', width: 60, render: (v) => <Tag color={v === '高' ? 'red' : v === '中' ? 'orange' : 'default'}>{v}</Tag> },
                  { title: '整改', dataIndex: 'fix_status', width: 80 },
                  { title: '时限', dataIndex: 'due_at', width: 100, render: (v, f: any) => <span style={f.overdue ? { color: '#b91c1c', fontWeight: 600 } : undefined}>{v.slice(0, 10)}{f.overdue ? ' 超期' : ''}</span> },
                ]} />
            ),
          }}
          columns={[
            { title: '编号', dataIndex: 'code', width: 140 },
            { title: '轮次', dataIndex: 'round_name', width: 180 },
            { title: '巡察对象', dataIndex: 'target' },
            { title: '巡察组', dataIndex: 'group_name', width: 100 },
            { title: '时间', width: 200, render: (_, r: any) => `${r.start_date} 至 ${r.end_date}` },
            { title: '状态', dataIndex: 'status', width: 80 },
            { title: '问题数', width: 70, render: (_, r: any) => r.findings.length },
          ]} />
      </Card>
    </div>
  )
}

export default function Inspection() {
  const sub = useSub(BASE)
  const [talk, setTalk] = useState('')
  const [match, setMatch] = useState('')
  const [hist, setHist] = useState('')
  return (
    <BoardPage icon={<SafetyOutlined />} title="智慧巡察" base={BASE}
      sub="调阅资料智能目录与凭证检索（命中到页 / 行）、谈话要点梳理、问题底稿、问题—条款—定性、按「四个聚焦」生成报告初稿、历史问题比对；生成内容人工确认后使用。"
      tabs={[{ key: '', label: '调阅资料检索' }, { key: 'talk', label: '谈话要点' }, { key: 'draft', label: '问题底稿' },
        { key: 'match', label: '问题—条款—定性' }, { key: 'report', label: '四个聚焦报告' }, { key: 'history', label: '历史问题比对' },
        { key: 'ledger', label: '巡察台账' }]}>
      {sub === '' && <Catalog />}
      {sub === 'talk' && <Talk text={talk} setText={setTalk} />}
      {sub === 'draft' && <Draft />}
      {sub === 'match' && <Match text={match} setText={setMatch} />}
      {sub === 'report' && <Report />}
      {sub === 'history' && <History text={hist} setText={setHist} />}
      {sub === 'ledger' && <Ledger />}
    </BoardPage>
  )
}
