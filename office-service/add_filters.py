"""给智能体中心加分类筛选按钮（全部 / 纪委综合 / 办公 / 办案 / 其他）。可重复执行。"""
ROOT = "/opt/Nexent-Test/ctas-system"
P = f"{ROOT}/frontend/src/pages/AgentCenter.tsx"

s = open(P, encoding="utf-8").read()

if "CATEGORIES" in s:
    print("已改过")
    raise SystemExit

# 1) 分类定义
s = s.replace(
    """const QUICK: Record<string, string[]> = {""",
    """const CATEGORIES: { key: string; label: string; match: (name: string) => boolean }[] = [
  { key: 'all', label: '全部', match: () => true },
  { key: 'ctas', label: '纪委综合', match: (n) => n.startsWith('ctas_') || n === 'discipline_case_review' },
  { key: 'office', label: '办公', match: (n) => n.startsWith('office_') },
  { key: 'casekit', label: '办案', match: (n) => n.startsWith('casekit_') },
  { key: 'other', label: '其他', match: (n) => !n.startsWith('ctas_') && !n.startsWith('office_') && !n.startsWith('casekit_') && n !== 'discipline_case_review' },
]

const QUICK: Record<string, string[]> = {""")

# 2) 状态
s = s.replace(
    """  const [kw, setKw] = useState('')
  const shown = useMemo(() => (only ? agents.filter((a) => a.name.startsWith(only)) : agents), [agents, only])""",
    """  const [kw, setKw] = useState('')
  const [cat, setCat] = useState('all')
  const pool = useMemo(() => (only ? agents.filter((a) => a.name.startsWith(only)) : agents), [agents, only])
  const counts = useMemo(() => {
    const m: Record<string, number> = {}
    CATEGORIES.forEach((c) => { m[c.key] = pool.filter((a) => c.match(a.name)).length })
    return m
  }, [pool])
  const shown = useMemo(() => {
    const conf = CATEGORIES.find((c) => c.key === cat) || CATEGORIES[0]
    return pool.filter((a) => conf.match(a.name))
  }, [pool, cat])""")

# 3) 筛选按钮 UI（放在搜索框上方，办公专区页不显示）
s = s.replace(
    """              <div style={{ padding: '0 12px 8px' }}>
                <Input size="small" allowClear prefix={<SearchOutlined />} placeholder="搜索智能体" value={kw} onChange={(e) => setKw(e.target.value)} />
              </div>""",
    """              {!only && (
                <div style={{ padding: '0 12px 8px', display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {CATEGORIES.map((c) => (
                    <Tag.CheckableTag key={c.key} checked={cat === c.key} onChange={() => setCat(c.key)}>
                      {c.label}
                      <span style={{ opacity: 0.55, marginLeft: 4 }}>{counts[c.key] ?? 0}</span>
                    </Tag.CheckableTag>
                  ))}
                </div>
              )}
              <div style={{ padding: '0 12px 8px' }}>
                <Input size="small" allowClear prefix={<SearchOutlined />} placeholder="搜索智能体" value={kw} onChange={(e) => setKw(e.target.value)} />
              </div>""")

open(P, "w", encoding="utf-8").write(s)
print("已修改 AgentCenter.tsx")
