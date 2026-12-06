import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { Spin } from 'antd'
import type { EChartsInstance } from '../vendor/echarts.esm.js'

/** 星链云图：人物关系力导向图（ECharts 本地内置版，按需加载，不进首屏包）。 */
export interface GraphNode { id: string; name: string; category: number; amount: number; subjects: string[]; symbolSize: number }
export interface GraphLink {
  source: string; target: string; total: number; net: number; a: string; b: string
  a_to_b: number; a_to_b_n: number; b_to_a: number; b_to_a_n: number; first: number; last: number
  subjects_pair: boolean; width: number
}
export interface GraphData {
  nodes: GraphNode[]; links: GraphLink[]; categories: string[]
  stats: { subjects: number; common?: number; edges: number; shown_edges?: number; candidates?: number }
  truncated: boolean
}
export type Picked = { kind: 'node'; node: GraphNode } | { kind: 'link'; link: GraphLink } | null
export interface RelationGraphHandle { toPng: () => string | null; focus: (name: string) => void }

// 分类色按固定顺序取（已用 dataviz 校验器校验：亮色背景下色觉障碍可区分），并配不同形状，不只靠颜色区分
export const CAT_COLOR = ['#257de0', '#f47230', '#00b894', '#f2a600']
const CAT_SYMBOL = ['circle', 'diamond', 'circle', 'roundRect']

export const wan = (v: number) => (v / 10000).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
export const ymd = (v: number) => {
  const s = String(v || '')
  return s.length === 8 ? `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6)}` : s
}

const RelationGraph = forwardRef<RelationGraphHandle, { data: GraphData | null; height?: number; onPick?: (p: Picked) => void }>(
  function RelationGraph({ data, height = 620, onPick }, ref) {
    const box = useRef<HTMLDivElement>(null)
    const chart = useRef<EChartsInstance | null>(null)
    const [ready, setReady] = useState(false)
    const [failed, setFailed] = useState(false)
    const [layoutKey, setLayoutKey] = useState(0)
    const pickRef = useRef(onPick)
    pickRef.current = onPick

    useEffect(() => {
      let disposed = false
      let ro: ResizeObserver | null = null
      import('../vendor/echarts.esm.js').then((ec) => {
        if (disposed || !box.current) return
        const c = ec.init(box.current, null, { renderer: 'canvas' })
        chart.current = c
        c.on('click', (p: any) => {
          if (p.dataType === 'node') pickRef.current?.({ kind: 'node', node: p.data.raw })
          else if (p.dataType === 'edge') pickRef.current?.({ kind: 'link', link: p.data.raw })
        })
        // 力导向布局以初始画布中心为准、不会随容器变宽变窄重新居中：宽度变化明显时重新布局一次
        let lastW = box.current.clientWidth
        let timer = 0
        ro = new ResizeObserver(() => {
          c.resize()
          const w = box.current?.clientWidth || 0
          if (Math.abs(w - lastW) < 40) return
          lastW = w
          window.clearTimeout(timer)
          timer = window.setTimeout(() => setLayoutKey((k) => k + 1), 250)
        })
        ro.observe(box.current)
        setReady(true)
      }).catch(() => setFailed(true))
      return () => { disposed = true; ro?.disconnect(); chart.current?.dispose(); chart.current = null }
    }, [])

    useEffect(() => {
      if (!ready || !chart.current || !data) return
      const cats = data.categories.map((name, i) => ({ name, itemStyle: { color: CAT_COLOR[i] }, symbol: CAT_SYMBOL[i] }))
      chart.current.setOption({
        animationDurationUpdate: 400,
        legend: [{ data: data.categories, top: 6, left: 8, icon: 'circle', textStyle: { color: '#475569' } }],
        tooltip: {
          confine: true,
          formatter: (p: any) => {
            if (p.dataType === 'node') {
              const n: GraphNode = p.data.raw
              const subs = n.subjects?.length ? `<br/>与被调查人往来：${n.subjects.join('、')}` : ''
              return `<b>${n.name}</b>（${data.categories[n.category]}）<br/>图中往来合计 ${wan(n.amount)} 万元${subs}`
            }
            if (p.dataType === 'edge') {
              const l: GraphLink = p.data.raw
              return `<b>${l.a} ⇄ ${l.b}</b><br/>${l.a} → ${l.b}：${wan(l.a_to_b)} 万元（${l.a_to_b_n} 笔）`
                + `<br/>${l.b} → ${l.a}：${wan(l.b_to_a)} 万元（${l.b_to_a_n} 笔）`
                + `<br/>${ymd(l.first)} 至 ${ymd(l.last)}`
            }
            return ''
          },
        },
        series: [{
          type: 'graph', layout: 'force', roam: true, draggable: true, categories: cats,
          force: { repulsion: [420, 1000], edgeLength: [100, 240], gravity: 0.1, friction: 0.12 },
          edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 7,
          label: { position: 'right', fontSize: 11, color: '#1e293b' },
          labelLayout: { hideOverlap: true },
          emphasis: { focus: 'adjacency', lineStyle: { width: 4 }, label: { show: true } },
          lineStyle: { color: 'source', curveness: 0.12, opacity: 0.55 },
          data: data.nodes.map((n) => ({
            id: n.id, name: n.name, category: n.category, symbolSize: n.symbolSize, symbol: CAT_SYMBOL[n.category],
            value: n.amount, raw: n,
            itemStyle: { borderColor: '#ffffff', borderWidth: 2 },
            label: { show: n.category <= 1 || n.symbolSize >= 22, fontWeight: n.category === 0 ? 600 : 400 },
          })),
          links: data.links.map((l) => ({
            source: l.source, target: l.target, value: l.total, raw: l,
            lineStyle: { width: l.width, ...(l.subjects_pair ? { color: '#c2410c', opacity: 0.85, type: 'solid' } : {}) },
          })),
        }],
      }, true)
    }, [ready, data, layoutKey])

    useImperativeHandle(ref, () => ({
      toPng: () => chart.current?.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#ffffff' }) ?? null,
      focus: (name: string) => {
        if (!chart.current || !data) return
        const idx = data.nodes.findIndex((n) => n.name === name)
        if (idx < 0) return
        chart.current.dispatchAction({ type: 'downplay', seriesIndex: 0 })
        chart.current.dispatchAction({ type: 'highlight', seriesIndex: 0, dataIndex: idx })
        chart.current.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: idx })
      },
    }), [data])

    return (
      <div style={{ position: 'relative', height, border: '1px solid #eef1f5', borderRadius: 8, background: '#fff' }}>
        <div ref={box} style={{ position: 'absolute', inset: 0 }} role="img"
          aria-label={data ? `人物关系图：${data.nodes.length} 个节点，${data.links.length} 条资金往来` : '人物关系图'} />
        {!ready && !failed && <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center' }}><Spin /></div>}
        {failed && <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', color: '#94a3b8' }}>图表组件加载失败，请刷新页面</div>}
      </div>
    )
  })

export default RelationGraph
