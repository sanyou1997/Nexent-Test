import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Empty, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Timeline, message } from 'antd'
import { BulbOutlined, IdcardOutlined, FundOutlined, AlertOutlined, PlusOutlined, DeleteOutlined, EditOutlined } from '@ant-design/icons'
import type { EChartsInstance } from '../../vendor/echarts.esm.js'
import { api, errMsg } from '../../api/client'
import { useAuth } from '../../auth'
import AlertFeedback from '../../components/AlertFeedback'
import { AiBox, BoardPage, Dist, SourceBox, Stat, Tags } from './kit'

// ============================ 线索研判 ============================

const CLUE_SAMPLE = '反映某县自然资源局副局长周某某在2025年6月至2026年3月期间，多次接受辖区房地产开发商宴请，收受购物卡共计3万元，'
  + '其中2025年中秋节1万元、2026年春节1万元。并在土地出让审批中为该开发商打招呼。其表弟吴某某名下公司近两年承接了该局多个土地整理项目。'
  + '有微信聊天记录截图和转账记录可以证实。此前已有群众多次反映，媒体也有报道。'

const DISP_COLOR: Record<string, string> = { 初步核实: 'red', 谈话函询: 'orange', 暂存待查: 'blue', 予以了结: 'default', 转申诉复查: 'purple' }

export function Clue() {
  const [text, setText] = useState('')
  const [res, setRes] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const run = async () => {
    setBusy(true)
    try { setRes((await api.post('/clue/analyze', { text })).data) } catch (e) { message.error(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <BoardPage icon={<BulbOutlined />} title="线索研判" base="/clue"
      sub="对问题线索做长文本分析：要素、问题类型、可查性、风险点、关联记录、可能涉及的条款，给出四种处置方式的参考建议；推理由本部门智能体完成，结论须集体研判。">
      <div className="bd-grid">
        <div className="bd-col">
          <Card size="small" title="线索材料">
            <SourceBox seg="clue" value={text} onChange={setText} rows={12} samples={[{ label: '示例：问题线索', text: CLUE_SAMPLE }]} />
            <Button type="primary" style={{ marginTop: 10 }} loading={busy} disabled={!text.trim()} onClick={run}>生成研判底稿</Button>
          </Card>
          <AiBox agent="ctas_analyst" disabled={!text.trim()} title="长文本推理研判（智能体）" buttonText="深度研判"
            prompt={() => `你是纪检监察线索研判助手。请对下面的问题线索做研判：1. 梳理被反映人、主要问题、时间、金额、证据线索；`
              + `2. 分析可查性（哪些事实具体可查、哪些模糊）；3. 推理可能的违纪违法性质和需要重点核查的方向；`
              + `4. 按谈话函询、初步核实、暂存待查、予以了结四类给出处置建议及理由；5. 列出初核需调取的材料清单。不得编造材料里没有的事实。\n\n${text}`
              + (res ? `\n\n（规则底稿参考：问题类型 ${res.problem_types.map((t: any) => t.type).join('、') || '未识别'}；建议 ${res.disposition}）` : '')} />
        </div>
        <Card size="small" title="研判底稿（规则引擎）">
          {!res ? <Empty description="粘贴或导入线索材料后生成" /> : (
            <div className="bd-col" style={{ gap: 12 }}>
              <div className="bd-issue miss" style={{ display: 'block' }}>
                <div>处置建议：<Tag color={DISP_COLOR[res.disposition]} style={{ fontSize: 14, padding: '2px 10px' }}>{res.disposition}</Tag></div>
                <div style={{ marginTop: 4 }}>{res.reason}</div>
              </div>
              <div className="bd-kv">
                <span className="k">被反映人</span><span><Tags items={res.elements.被反映人} color="red" /></span>
                <span className="k">单位 / 职务</span><span><Tags items={[...res.elements.单位, ...res.elements.职务]} color="blue" /></span>
                <span className="k">时间</span><span><Tags items={res.elements.时间} color="purple" /></span>
                <span className="k">金额</span><span><Tags items={res.elements.金额} color="gold" empty="未提及" /></span>
                <span className="k">问题类型</span>
                <span>{res.problem_types.length ? res.problem_types.map((t: any) => <Tag key={t.type} color="orange">{t.type}（{t.evidence.join('、')}）</Tag>) : <span className="cx-muted">未识别</span>}</span>
                <span className="k">风险点</span><span><Tags items={res.risks} color="red" empty="无" /></span>
                <span className="k">要素缺口</span>
                <span>{[...res.quality.missing, ...res.quality.conflicts].map((m: any, i: number) => <div key={i} className="cx-muted">· {m.msg}</div>)}
                  {!res.quality.missing.length && !res.quality.conflicts.length && <span className="cx-muted">无</span>}</span>
              </div>
              {res.related.length > 0 && (
                <div>
                  <b>本部门关联记录</b>
                  {res.related.map((r: any, i: number) => <div key={i} className="bd-quote"><Tag>{r.kind}</Tag>{r.code} {r.title}（{r.status}）</div>)}
                </div>
              )}
              <div>
                <b>可能涉及的条款（法规库检索）</b>
                {res.regulations.slice(0, 4).map((h: any, i: number) => <div key={i} className="bd-quote"><b>《{h.regulation}》{h.article_no}</b>：{h.content}</div>)}
              </div>
            </div>
          )}
        </Card>
      </div>
    </BoardPage>
  )
}

// ============================ 廉政档案画像 ============================

const CAT_COLOR: Record<string, string> = {
  本人: '#1d4ed8', 关系人: '#64748b', 问题人员: '#b91c1c', 案件线索: '#c2410c', 四风问题: '#a16207', 信访举报: '#7c3aed', 监督预警: '#dc2626',
}

function ProfileGraph({ graph }: { graph: { nodes: any[]; edges: any[] } }) {
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<EChartsInstance | null>(null)
  useEffect(() => {
    let disposed = false
    let ro: ResizeObserver | null = null
    import('../../vendor/echarts.esm.js').then((ec) => {
      if (disposed || !box.current) return
      chart.current = ec.init(box.current, null, { renderer: 'canvas' })
      ro = new ResizeObserver(() => chart.current?.resize())
      ro.observe(box.current)
      draw()
    })
    return () => { disposed = true; ro?.disconnect(); chart.current?.dispose(); chart.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  const draw = () => {
    if (!chart.current) return
    const cats = Object.keys(CAT_COLOR)
    chart.current.setOption({
      tooltip: { formatter: (p: any) => (p.dataType === 'edge' ? p.data.label?.formatter || '' : `${p.data.name}（${p.data.cat}）`) },
      legend: [{ data: cats, top: 4, left: 4, textStyle: { color: '#475569', fontSize: 11 }, icon: 'circle' }],
      series: [{
        type: 'graph', layout: 'force', roam: true, draggable: true,
        categories: cats.map((c) => ({ name: c, itemStyle: { color: CAT_COLOR[c] } })),
        force: { repulsion: 260, edgeLength: [70, 130] },
        label: { show: true, fontSize: 11, color: '#0f172a' },
        edgeLabel: { show: true, fontSize: 10, color: '#64748b', formatter: (p: any) => p.data.label?.formatter || '' },
        lineStyle: { color: '#cbd5e1', width: 1.4, curveness: 0.1 },
        data: graph.nodes.map((n) => ({ id: n.id, name: n.name, cat: n.cat, category: cats.indexOf(n.cat), symbolSize: n.cat === '本人' ? 46 : 26 })),
        links: graph.edges.map((e) => ({ source: e.source, target: e.target, label: { formatter: e.label || '' } })),
      }],
    }, true)
  }
  useEffect(draw, [graph])
  return <div ref={box} className="bd-graph" />
}

export function Integrity() {
  const { user } = useAuth()
  const [q, setQ] = useState('')
  const [people, setPeople] = useState<any[]>([])
  const [name, setName] = useState('')
  const [p, setP] = useState<any>(null)
  const [edit, setEdit] = useState(false)
  const [rel, setRel] = useState(false)
  const [form] = Form.useForm()
  const [rform] = Form.useForm()
  const loadPeople = useCallback(() => {
    api.get('/integrity/persons', { params: { q } }).then((r) => {
      setPeople(r.data)
      if (!name && r.data.length) setName(r.data[0].name)
    }).catch((e) => message.error(errMsg(e)))
  }, [q, name])
  useEffect(() => { loadPeople() }, [q]) // eslint-disable-line react-hooks/exhaustive-deps
  const loadProfile = useCallback(() => {
    if (!name) return
    api.get('/integrity/profile', { params: { name } }).then((r) => setP(r.data)).catch((e) => message.error(errMsg(e)))
  }, [name])
  useEffect(() => { loadProfile() }, [loadProfile])
  const saveArchive = async () => {
    try { await api.put('/integrity/archive', { person: name, ...form.getFieldsValue() }); setEdit(false); loadProfile(); loadPeople() } catch (e) { message.error(errMsg(e)) }
  }
  const addRel = async () => {
    const v = await rform.validateFields()
    try { await api.post('/integrity/relations', { person: name, ...v }); setRel(false); rform.resetFields(); loadProfile() } catch (e) { message.error(errMsg(e)) }
  }
  const delRel = async (id: number) => { try { await api.delete(`/integrity/relations/${id}`); loadProfile() } catch (e) { message.error(errMsg(e)) } }
  const ro = user?.role === 'leader'
  const lv = p?.level === '高' ? 'high' : p?.level === '中' ? 'mid' : 'low'
  return (
    <BoardPage icon={<IdcardOutlined />} title="廉政档案画像" base="/integrity"
      sub="汇集本部门的案件线索、四风问题、信访举报、监督预警和人工维护的档案，形成人员画像、关系图谱与风险评分；只看得到本部门的数据。"
      extra={!ro && <Button icon={<PlusOutlined />} onClick={() => { const n = window.prompt('新建档案：请输入姓名'); if (n?.trim()) { setName(n.trim()); form.resetFields(); setEdit(true) } }}>新建档案</Button>}>
      <div className="bd-grid" style={{ gridTemplateColumns: '300px minmax(0, 1fr)' }}>
        <Card size="small" title={`人员（${people.length}）`} extra={<Input.Search size="small" allowClear placeholder="姓名 / 单位" style={{ width: 150 }} onSearch={setQ} />}>
          <div style={{ maxHeight: 640, overflowY: 'auto' }}>
            {people.map((x) => (
              <div key={x.name} onClick={() => setName(x.name)} className={`bd-issue ${x.name === name ? 'ok' : ''}`}
                style={{ cursor: 'pointer', justifyContent: 'space-between', border: x.name === name ? undefined : '1px solid var(--cx-border)' }}>
                <span><b>{x.name}</b> <span className="cx-muted">{x.unit}</span>
                  <div className="cx-muted">{Object.entries(x.counts).map(([k, v]) => `${k} ${v}`).join(' · ') || (x.archive ? '仅档案' : '')}</div></span>
                <Tag color={x.level === '高' ? 'red' : x.level === '中' ? 'orange' : 'green'}>{x.score}</Tag>
              </div>
            ))}
            {!people.length && <Empty description="本部门暂无人员数据" />}
          </div>
        </Card>
        {!p ? <Card><Empty description="选择左侧人员查看画像" /></Card> : (
          <div className="bd-col">
            <div className="bd-grid-4">
              <div className="bd-stat"><div className={`bd-risk ${lv}`}>{p.score}</div><div className="bd-stat-l">风险评分（{p.level}）</div></div>
              <Stat label="案件线索" value={p.counts['案件线索']} tone="orange" />
              <Stat label="信访举报" value={p.counts['信访举报']} tone="blue" />
              <Stat label="四风问题 / 监督预警" value={`${p.counts['四风问题']} / ${p.counts['监督预警']}`} tone="red" />
            </div>
            <Card size="small" title={<span>{p.name} <span className="cx-muted">{p.unit}</span></span>}
              extra={!ro && <Button size="small" icon={<EditOutlined />} onClick={() => { form.setFieldsValue(p.archive || {}); setEdit(true) }}>维护档案</Button>}>
              <div style={{ marginBottom: 8 }}>画像标签：<Tags items={p.tags} color="volcano" empty="无" /></div>
              {p.archive ? (
                <div className="bd-kv">
                  <span className="k">职务 / 职级</span><span>{[p.archive.post, p.archive.rank].filter(Boolean).join(' · ') || '-'}</span>
                  <span className="k">组织掌握情况</span><span>{p.archive.org_notes || '-'}</span>
                  <span className="k">个人事项要点</span><span>{p.archive.personal_report || '-'}</span>
                </div>
              ) : <div className="cx-muted">尚无人工档案（上面的数据由系统从本部门业务数据中聚合）</div>}
            </Card>
            <div className="bd-grid">
              <Card size="small" title="关系图谱" extra={!ro && <Button size="small" icon={<PlusOutlined />} onClick={() => setRel(true)}>添加关系</Button>}>
                <ProfileGraph graph={p.graph} />
                {p.relations.map((r: any) => (
                  <div key={r.id} className="cx-muted" style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span>{r.person} — <Tag>{r.relation_type}</Tag>{r.related_name}{r.flagged && <Tag color="red">问题人员</Tag>}{r.note && `（${r.note}）`}</span>
                    {!ro && <Popconfirm title="删除这条关系？" onConfirm={() => delRel(r.id)}><Button size="small" type="text" danger icon={<DeleteOutlined />} /></Popconfirm>}
                  </div>
                ))}
              </Card>
              <Card size="small" title="时间线">
                <div style={{ maxHeight: 460, overflowY: 'auto', paddingTop: 6 }}>
                  <Timeline items={p.timeline.map((t: any) => ({ color: CAT_COLOR[t.kind] ? 'red' : 'blue', children: <span><Tag>{t.kind}</Tag><span className="cx-muted">{t.date}</span><div>{t.text}</div></span> }))} />
                  {!p.timeline.length && <Empty description="暂无记录" />}
                </div>
              </Card>
            </div>
            <AiBox agent="ctas_analyst" title="画像分析（智能体）" buttonText="生成画像分析"
              prompt={() => `请根据下面的廉政档案数据，写一段人员廉政风险画像分析：主要风险点、关系网络中需关注的人、建议的监督措施。只依据给出的数据，不得编造。\n\n${JSON.stringify({ 姓名: p.name, 单位: p.unit, 评分: p.score, 标签: p.tags, 档案: p.archive, 关系: p.relations.map((r: any) => `${r.related_name}（${r.relation_type}${r.flagged ? '，问题人员' : ''}）`), 记录: p.timeline.slice(0, 20) }, null, 1)}`} />
          </div>
        )}
      </div>
      <Modal open={edit} title={`维护档案：${name}`} onOk={saveArchive} onCancel={() => setEdit(false)} okText="保存">
        <Form form={form} layout="vertical">
          <Form.Item name="unit" label="单位"><Input /></Form.Item>
          <Space><Form.Item name="post" label="职务"><Input /></Form.Item><Form.Item name="rank" label="职级"><Input /></Form.Item></Space>
          <Form.Item name="org_notes" label="组织掌握的其他情况"><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="personal_report" label="个人事项报告要点"><Input.TextArea rows={2} /></Form.Item>
          <Form.Item name="remark" label="备注"><Input /></Form.Item>
        </Form>
      </Modal>
      <Modal open={rel} title={`添加关系：${name}`} onOk={addRel} onCancel={() => setRel(false)} okText="添加">
        <Form form={rform} layout="vertical" initialValues={{ relation_type: '亲属' }}>
          <Form.Item name="related_name" label="关联人" rules={[{ required: true, message: '请填写关联人' }]}><Input /></Form.Item>
          <Form.Item name="relation_type" label="关系">
            <Select options={['家庭成员', '亲属', '同事', '特定关系人', '利益关联', '其他'].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="note" label="说明"><Input /></Form.Item>
        </Form>
      </Modal>
    </BoardPage>
  )
}

// ============================ 办案台账与统计 ============================

export function CaseLedger() {
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<any>({ total: 0, items: [] })
  const [st, setSt] = useState<any>(null)
  useEffect(() => { api.get('/case-ledger/stats').then((r) => setSt(r.data)).catch((e) => message.error(errMsg(e))) }, [])
  useEffect(() => {
    api.get('/case-ledger', { params: { q, status, page, size: 15 } }).then((r) => setData(r.data)).catch((e) => message.error(errMsg(e)))
  }, [q, status, page])
  return (
    <BoardPage icon={<FundOutlined />} title="办案台账与统计" base="/case-ledger"
      sub="本部门问题线索与案件台账（只读）：状态、领域、来源、处置方式分布与超期提示。">
      {st && (
        <>
          <div className="bd-grid-4">
            <Stat label="线索 / 案件" value={st.total} />
            <Stat label="审查调查超期" value={st.overdue.length} tone="red" />
            <Stat label="已立案" value={(st.status.find((x: any) => x[0] === '已立案') || [0, 0])[1]} tone="orange" />
            <Stat label="待研判" value={(st.status.find((x: any) => x[0] === '待研判') || [0, 0])[1]} tone="blue" />
          </div>
          <div className="bd-grid-3">
            <Dist title="办理状态（点击筛选）" data={st.status} onPick={(k) => { setStatus(k === status ? '' : k); setPage(1) }} />
            <Dist title="问题类型" data={st.problem_type} color="#c2410c" />
            <Dist title="线索来源" data={st.source} color="#15803d" />
          </div>
        </>
      )}
      <Card size="small" title={`台账（${data.total}）${status ? ` · ${status}` : ''}`}
        extra={<Input.Search allowClear size="small" placeholder="编号、被反映人、单位、案由" style={{ width: 240 }} onSearch={(v) => { setQ(v); setPage(1) }} />}>
        <Table size="small" rowKey="id" dataSource={data.items}
          pagination={{ current: page, pageSize: 15, total: data.total, onChange: setPage, showSizeChanger: false }}
          columns={[
            { title: '编号', dataIndex: 'code', width: 150 },
            { title: '来源', dataIndex: 'source', width: 80 },
            { title: '被反映人', dataIndex: 'subject', width: 90 },
            { title: '单位 / 职务', dataIndex: 'unit', width: 180, ellipsis: true },
            { title: '案由', dataIndex: 'title', ellipsis: true },
            { title: '问题类型', dataIndex: 'problem_type', width: 150 },
            { title: '状态', dataIndex: 'status', width: 80, render: (v) => <Tag>{v}</Tag> },
            { title: '处置方式', dataIndex: 'disposition', width: 110 },
            { title: '时限', dataIndex: 'due_at', width: 110, render: (v, r: any) => (v ? <span style={r.overdue ? { color: '#b91c1c', fontWeight: 600 } : undefined}>{v.slice(0, 10)}{r.overdue ? ' 超期' : ''}</span> : '-') },
          ]} />
      </Card>
    </BoardPage>
  )
}

// ============================ 监督预警 ============================

export function Alerts() {
  const [rows, setRows] = useState<any[]>([])
  const [level, setLevel] = useState('')
  const [stats, setStats] = useState<any>(null)
  const load = useCallback(() => {
    api.get('/alerts', { params: { level } }).then((r) => setRows(r.data)).catch((e) => message.error(errMsg(e)))
    api.get('/alerts/feedback/stats').then((r) => setStats(r.data)).catch(() => undefined)
  }, [level])
  useEffect(() => { load() }, [load])
  const cnt = (k: string) => rows.filter((r) => r.level === k).length
  return (
    <BoardPage icon={<AlertOutlined />} title="监督预警" base="/alerts"
      sub="「监督模型工厂」里本部门模型的命中预警：按级别查看、标记误报（必填理由，模型再次运行不再产出）或属实。只看得到本部门的预警。">
      <div className="bd-grid-4">
        <Stat label="预警总数" value={rows.length} />
        <Stat label="高" value={cnt('高')} tone="red" />
        <Stat label="中" value={cnt('中')} tone="orange" />
        <Stat label="已反馈" value={rows.filter((r) => r.verdict).length} tone="green" />
      </div>
      {stats && <Alert type="info" showIcon message={`已反馈 ${stats.feedback ?? 0} 条：属实 ${stats.true ?? 0}、误报 ${stats.false ?? 0}${stats.false_rate != null ? `（误报率 ${Math.round(stats.false_rate * 100)}%）` : ''}。误报反馈是模型调优的依据，到「监督模型工厂」查看各模型的反馈情况。`} />}
      <Card size="small" title="预警清单" extra={
        <Select size="small" value={level} onChange={setLevel} style={{ width: 110 }}
          options={[{ value: '', label: '全部级别' }, ...['高', '中', '低'].map((v) => ({ value: v, label: v }))]} />
      }>
        <Table size="small" rowKey="id" dataSource={rows} pagination={{ pageSize: 15 }}
          columns={[
            { title: '级别', dataIndex: 'level', width: 60, render: (v) => <Tag color={v === '高' ? 'red' : v === '中' ? 'orange' : 'default'}>{v}</Tag> },
            { title: '预警', dataIndex: 'title' },
            { title: '模型', dataIndex: 'model_key', width: 160, ellipsis: true },
            { title: '最近命中', dataIndex: 'last_seen', width: 140 },
            { title: '反馈', width: 160, render: (_, r) => <AlertFeedback row={r} onDone={load} /> },
          ]} />
      </Card>
    </BoardPage>
  )
}
