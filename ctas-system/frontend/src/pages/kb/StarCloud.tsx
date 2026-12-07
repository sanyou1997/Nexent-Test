import { useEffect, useRef, useState } from 'react'
import { api } from '../../api/client'
import { err, useKb } from './ctx'

/**
 * 星链云图（画布版）：深空网格 + 雷达扫描 + 闪烁星点 + 视差；节点按热度从圆心向外排布（热度最高者居中，不写死任何人），
 * 碰撞松弛避免重叠；共现关系为弧形流光连线；标签框互不遮挡；悬停看证据文档，滚轮缩放、拖动平移、点击下钻。
 */
type Mode = 'tag' | 'entity' | 'law'
const TYPE_RGB: Record<string, number[]> = { 人物: [96, 165, 250], 机构: [251, 191, 36], 法规: [52, 211, 153], 标签: [125, 185, 255] }
const MODE_TYPES: Record<Mode, string[]> = { tag: ['标签'], entity: ['人物', '机构', '法规'], law: ['法规'] }
const MODE_NAME: Record<Mode, string> = { tag: '标签', entity: '实体', law: '法规' }
const rgba = (c: number[], a: number) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`
const html = (s: string) => String(s ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]!))

interface Nd {
  key: string; label: string; type: string; n: number; clicks: number; heat: number; docs: { id: number; code: string; title: string }[]
  x: number; y: number; tx: number; ty: number; r: number; rank: number
}
interface Lk { a: Nd; b: Nd; w: number; kind: string; phase: number; speed: number }

function layout(g: any): { nodes: Nd[]; links: Lk[] } {
  const raw = [...(g.nodes || [])].sort((a: any, b: any) => b.heat - a.heat)
  const maxH = Math.max(1, ...raw.map((n: any) => n.heat))
  const nodes: Nd[] = raw.map((n: any, i: number) => {
    const ang = i * 2.39996323 + 0.6
    const rad = i === 0 ? 0 : 78 + 54 * Math.sqrt(i)
    const x = Math.cos(ang) * rad
    const y = Math.sin(ang) * rad * 0.8
    return { ...n, x, y, tx: x, ty: y, r: i === 0 ? 24 : 6 + 15 * Math.sqrt(n.heat / maxH), rank: i }
  })
  const by = new Map(nodes.map((n) => [n.key, n]))
  const links: Lk[] = (g.links || []).filter((l: any) => by.has(l.a) && by.has(l.b))
    .sort((a: any, b: any) => b.w - a.w).slice(0, 46)
    .map((l: any) => ({ a: by.get(l.a)!, b: by.get(l.b)!, w: l.w, kind: l.kind, phase: Math.random(), speed: 0.05 + Math.random() * 0.08 }))
  const STEPS = 600
  for (let s = 0; s < STEPS; s++) {
    const k = 1 - s / STEPS
    for (let i = 0; i < nodes.length; i++) {
      const a = nodes[i]
      for (let j = i + 1; j < nodes.length; j++) {
        const b = nodes[j]
        let dx = b.x - a.x
        let dy = b.y - a.y
        const d = Math.hypot(dx, dy) || 0.01
        const min = a.r + b.r + 30
        if (d < min) {
          const push = ((min - d) / 2) * 0.5
          dx /= d; dy /= d
          if (a.rank) { a.x -= dx * push; a.y -= dy * push }
          if (b.rank) { b.x += dx * push; b.y += dy * push }
        }
      }
    }
    for (const l of links) {
      const dx = l.b.x - l.a.x
      const dy = l.b.y - l.a.y
      const d = Math.hypot(dx, dy) || 1
      const f = ((d - 150) / d) * 0.004 * k * Math.min(3, l.w)
      if (l.a.rank) { l.a.x += dx * f; l.a.y += dy * f }
      if (l.b.rank) { l.b.x -= dx * f; l.b.y -= dy * f }
    }
    for (const n of nodes) if (n.rank) { n.x += (n.tx - n.x) * 0.01; n.y += (n.ty - n.y) * 0.01 }
  }
  return { nodes, links }
}

function boxPath(c: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  c.beginPath()
  c.moveTo(x + r, y); c.lineTo(x + w - r, y); c.quadraticCurveTo(x + w, y, x + w, y + r)
  c.lineTo(x + w, y + h - r); c.quadraticCurveTo(x + w, y + h, x + w - r, y + h)
  c.lineTo(x + r, y + h); c.quadraticCurveTo(x, y + h, x, y + h - r)
  c.lineTo(x, y + r); c.quadraticCurveTo(x, y, x + r, y)
  c.closePath()
}

export default function StarCloud() {
  const kb = useKb()
  const [mode, setMode] = useState<Mode>(() => (['tag', 'entity', 'law'].includes(localStorage.getItem('kb.star.mode') || '') ? localStorage.getItem('kb.star.mode') as Mode : 'tag'))
  const [g, setG] = useState<any>(null)
  const [filter, setFilter] = useState('')
  const [hidden, setHidden] = useState<string[]>([])
  const cv = useRef<HTMLCanvasElement>(null)
  const tip = useRef<HTMLDivElement>(null)
  const wrap = useRef<HTMLDivElement>(null)
  const S = useRef<any>({ scale: 1, px: 0, py: 0, nodes: [] as Nd[], links: [] as Lk[], hover: null as Nd | null, adj: new Set<Nd>(), filter: '', hidden: new Set<string>(), stars: [], W: 0, H: 0, fit: false })
  const pickRef = useRef<(n: Nd) => void>(() => undefined)
  pickRef.current = (n: Nd) => {
    api.post('/kb/tags/click', { key: n.key }).then((r) => { n.clicks = r.data.clicks }).catch(() => undefined)
    kb.push(mode === 'tag' ? { k: 'tag', tag: n.key } : { k: 'entity', key: n.key })
  }

  useEffect(() => {
    localStorage.setItem('kb.star.mode', mode)
    let off = false
    api.get('/kb/graph', { params: { mode } }).then((r) => { if (!off) setG(r.data) }).catch((e) => kb.toast(err(e), 'err'))
    return () => { off = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, kb.tick])

  useEffect(() => {
    if (!g) return
    const s = S.current
    const { nodes, links } = layout(g)
    s.nodes = nodes; s.links = links; s.hover = null; s.adj = new Set()
    s.fit = true
  }, [g])
  useEffect(() => { S.current.filter = filter.trim() }, [filter])
  useEffect(() => { S.current.hidden = new Set(hidden) }, [hidden])
  useEffect(() => { setHidden([]); setFilter('') }, [mode])

  // 绘制循环 + 交互
  useEffect(() => {
    const c = cv.current!
    const ctx = c.getContext('2d')!
    const s = S.current
    if (!s.stars.length) {
      s.stars = Array.from({ length: 170 }, () => ({ x: Math.random(), y: Math.random(), z: 0.2 + Math.random() * 0.8, p: Math.random() * 6.28, sp: 0.6 + Math.random() * 1.6 }))
    }
    let raf = 0
    let dpr = 1
    let visible = true
    const resize = () => {
      dpr = window.devicePixelRatio || 1
      s.W = c.clientWidth; s.H = c.clientHeight
      c.width = Math.round(s.W * dpr); c.height = Math.round(s.H * dpr)
    }
    resize()
    const ro = new ResizeObserver(resize)
    ro.observe(c)
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting })
    io.observe(c)
    const scr = (x: number, y: number) => [s.W / 2 + s.px + x * s.scale, s.H / 2 + s.py + y * s.scale]
    const rad = (n: Nd) => n.r * Math.pow(s.scale, 0.6)
    const vis = (n: Nd) => !s.hidden.has(n.type)
    const match = (n: Nd) => !s.filter || n.label.includes(s.filter)
    const fit = () => {
      if (!s.nodes.length || !s.W) return
      let mx = 1
      let my = 1
      for (const n of s.nodes) { mx = Math.max(mx, Math.abs(n.x) + n.r + 50); my = Math.max(my, Math.abs(n.y) + n.r + 40) }
      s.scale = Math.min(1.6, Math.max(0.55, Math.min(s.W / 2 / mx, s.H / 2 / my)))
      s.px = 0; s.py = 0
      s.fit = false
    }

    const draw = (tms: number) => {
      raf = requestAnimationFrame(draw)
      if (!visible || !s.W) return
      if (s.fit) fit()
      const t = tms / 1000
      const W = s.W
      const H = s.H
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.fillStyle = '#070f20'
      ctx.fillRect(0, 0, W, H)
      // 网格（视差）
      const gx = (((s.px * 0.35) % 46) + 46) % 46
      const gy = (((s.py * 0.35) % 46) + 46) % 46
      ctx.strokeStyle = 'rgba(96,165,250,0.055)'
      ctx.lineWidth = 1
      ctx.beginPath()
      for (let x = gx; x < W; x += 46) { ctx.moveTo(x, 0); ctx.lineTo(x, H) }
      for (let y = gy; y < H; y += 46) { ctx.moveTo(0, y); ctx.lineTo(W, y) }
      ctx.stroke()
      // 星点（闪烁 + 视差）
      for (const st of s.stars) {
        const x = (((st.x * W + s.px * st.z * 0.25) % W) + W) % W
        const y = (((st.y * H + s.py * st.z * 0.25) % H) + H) % H
        const a = (0.2 + 0.6 * (0.5 + 0.5 * Math.sin(t * st.sp + st.p))) * st.z
        ctx.fillStyle = `rgba(200,222,255,${a.toFixed(3)})`
        ctx.fillRect(x, y, st.z * 1.7, st.z * 1.7)
      }
      const [cx, cy] = scr(0, 0)
      // 同心环 + 雷达扫描
      ctx.setLineDash([3, 7])
      ctx.strokeStyle = 'rgba(96,165,250,0.09)'
      for (const r of [130, 260, 390, 520]) { ctx.beginPath(); ctx.arc(cx, cy, r * s.scale, 0, 6.2832); ctx.stroke() }
      ctx.setLineDash([])
      const ang = (t * 0.45) % (Math.PI * 2)
      const R = Math.hypot(W, H)
      const anyCtx = ctx as any
      if (anyCtx.createConicGradient) {
        const cg = anyCtx.createConicGradient(ang - 0.9, cx, cy)
        cg.addColorStop(0, 'rgba(56,189,248,0)')
        cg.addColorStop(0.9 / 6.2832, 'rgba(56,189,248,0.10)')
        cg.addColorStop(0.9 / 6.2832 + 0.001, 'rgba(56,189,248,0)')
        cg.addColorStop(1, 'rgba(56,189,248,0)')
        ctx.fillStyle = cg
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, R, ang - 0.9, ang); ctx.closePath(); ctx.fill()
      }
      ctx.strokeStyle = 'rgba(125,211,252,0.22)'
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(ang) * R, cy + Math.sin(ang) * R); ctx.stroke()

      const hov: Nd | null = s.hover
      // 连线：弧形 + 流光
      for (const l of s.links as Lk[]) {
        if (!vis(l.a) || !vis(l.b)) continue
        const [x1, y1] = scr(l.a.x, l.a.y)
        const [x2, y2] = scr(l.b.x, l.b.y)
        const dx = x2 - x1
        const dy = y2 - y1
        const qx = (x1 + x2) / 2 - dy * 0.18
        const qy = (y1 + y2) / 2 + dx * 0.18
        const on = !!hov && (l.a === hov || l.b === hov)
        const dim = (!!hov && !on) || (!!s.filter && !(match(l.a) || match(l.b)))
        const col = l.kind === '跨类' ? [251, 191, 36] : [96, 165, 250]
        ctx.strokeStyle = rgba(col, dim ? 0.05 : on ? 0.78 : 0.22)
        ctx.lineWidth = (on ? 1.6 : 0.8) + Math.min(2.5, l.w * 0.25)
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.quadraticCurveTo(qx, qy, x2, y2); ctx.stroke()
        if (!dim) {
          const p = (t * l.speed + l.phase) % 1
          const u = 1 - p
          const px = u * u * x1 + 2 * u * p * qx + p * p * x2
          const py = u * u * y1 + 2 * u * p * qy + p * p * y2
          ctx.fillStyle = on ? 'rgba(224,242,254,1)' : 'rgba(186,230,253,0.8)'
          ctx.beginPath(); ctx.arc(px, py, on ? 2.5 : 1.7, 0, 6.2832); ctx.fill()
        }
      }
      // 节点：光晕 + 脉冲 + 球体
      const pulseN = Math.max(1, Math.ceil(s.nodes.length * 0.08))
      const nodes: Nd[] = s.nodes
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i]
        if (!vis(n)) continue
        const [x, y] = scr(n.x, n.y)
        const r = rad(n)
        const col = TYPE_RGB[n.type] || TYPE_RGB['标签']
        const dim = (!!s.filter && !match(n)) || (!!hov && hov !== n && !s.adj.has(n))
        const a = dim ? 0.16 : 1
        const hg = ctx.createRadialGradient(x, y, r * 0.3, x, y, r * 2.8)
        hg.addColorStop(0, rgba(col, 0.38 * a)); hg.addColorStop(1, rgba(col, 0))
        ctx.fillStyle = hg
        ctx.beginPath(); ctx.arc(x, y, r * 2.8, 0, 6.2832); ctx.fill()
        if (n.rank < pulseN && !dim) {
          const ph = ((t + n.rank * 0.37) % 2.4) / 2.4
          ctx.strokeStyle = rgba(col, 0.55 * (1 - ph))
          ctx.lineWidth = 1.4
          ctx.beginPath(); ctx.arc(x, y, r * (1 + ph * 1.4), 0, 6.2832); ctx.stroke()
        }
        const bg = ctx.createRadialGradient(x - r * 0.35, y - r * 0.35, r * 0.1, x, y, r)
        bg.addColorStop(0, `rgba(255,255,255,${0.95 * a})`)
        bg.addColorStop(0.35, rgba(col, 0.95 * a))
        bg.addColorStop(1, rgba(col.map((v) => v * 0.5), 0.9 * a))
        ctx.fillStyle = bg
        ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832); ctx.fill()
        if (n === hov || n.rank === 0) {
          ctx.strokeStyle = 'rgba(255,255,255,0.85)'
          ctx.lineWidth = 1.5
          ctx.stroke()
        }
        if (n === hov) {
          const k = Math.min(6, Math.max(2, n.n))
          for (let j = 0; j < k; j++) {
            const aa = t * 1.3 + (j * 6.2832) / k
            ctx.fillStyle = rgba(col, 0.95)
            ctx.beginPath(); ctx.arc(x + Math.cos(aa) * (r + 10), y + Math.sin(aa) * (r + 10), 2.2, 0, 6.2832); ctx.fill()
          }
        }
      }
      // 标签框：按热度依次放置，互不遮挡
      const placed: number[][] = []
      const order = hov ? [hov, ...nodes.filter((n) => n !== hov)] : nodes
      ctx.textBaseline = 'middle'
      for (const n of order) {
        if (!vis(n)) continue
        const dim = (!!s.filter && !match(n)) || (!!hov && hov !== n && !s.adj.has(n))
        if (dim && n !== hov) continue
        if (s.scale < 0.8 && n.rank > 24 && n !== hov) continue
        const [x, y] = scr(n.x, n.y)
        const r = rad(n)
        const fs = n.rank === 0 ? 13 : 11.5
        ctx.font = `${n.rank === 0 || n === hov ? 600 : 400} ${fs}px -apple-system, "Microsoft YaHei", sans-serif`
        const lab = n.label.length > 14 ? `${n.label.slice(0, 13)}…` : n.label
        const tw = ctx.measureText(lab).width + 12
        const th = fs + 8
        const cands = [[x - tw / 2, y + r + 5], [x + r + 6, y - th / 2], [x - tw / 2, y - r - 5 - th], [x - r - 6 - tw, y - th / 2]]
        let pos: number[] | null = null
        for (const [bx, by] of cands) {
          if (!placed.some((p) => bx < p[0] + p[2] && bx + tw > p[0] && by < p[1] + p[3] && by + th > p[1])) { pos = [bx, by]; break }
        }
        if (!pos) { if (n !== hov) continue; pos = cands[0] }
        placed.push([pos[0], pos[1], tw, th])
        const col = TYPE_RGB[n.type] || TYPE_RGB['标签']
        boxPath(ctx, pos[0], pos[1], tw, th, 5)
        ctx.fillStyle = n === hov ? 'rgba(20,38,74,0.95)' : 'rgba(8,16,34,0.72)'
        ctx.fill()
        ctx.strokeStyle = rgba(col, n === hov ? 0.8 : 0.35)
        ctx.lineWidth = 1
        ctx.stroke()
        ctx.fillStyle = n === hov || n.rank === 0 ? '#ffffff' : '#dbe7fb'
        ctx.fillText(lab, pos[0] + 6, pos[1] + th / 2 + 0.5)
      }
    }
    raf = requestAnimationFrame(draw)

    const at = (e: MouseEvent) => {
      const b = c.getBoundingClientRect()
      return [e.clientX - b.left, e.clientY - b.top]
    }
    const pick = (mx: number, my: number): Nd | null => {
      let best: Nd | null = null
      let bd = Infinity
      for (const n of s.nodes as Nd[]) {
        if (!vis(n)) continue
        const [x, y] = scr(n.x, n.y)
        const d = Math.hypot(mx - x, my - y)
        if (d < rad(n) + 5 && d < bd) { bd = d; best = n }
      }
      return best
    }
    const showTip = (n: Nd | null, mx: number, my: number) => {
      const el = tip.current
      if (!el) return
      if (!n) { el.style.display = 'none'; return }
      const docs = (n.docs || []).map((d) => `<div class="mini-doc">· ${html(d.code)} ${html(d.title)}</div>`).join('')
      el.innerHTML = `<div class="t">${html(n.label)}</div><div class="m">${html(n.type)} · 关联文档 ${n.n} 篇 · 点击 ${n.clicks} 次 · 热度 ${n.heat}</div>${docs}<div class="d">点击节点下钻，查看全部证据文档</div>`
      el.style.display = 'block'
      const w = el.offsetWidth
      const h = el.offsetHeight
      el.style.left = `${Math.max(8, Math.min(mx + 16, s.W - w - 8))}px`
      el.style.top = `${Math.max(8, Math.min(my + 16, s.H - h - 8))}px`
    }
    let drag: { x: number; y: number; px: number; py: number; moved: boolean } | null = null
    const onDown = (e: MouseEvent) => {
      const [mx, my] = at(e)
      drag = { x: mx, y: my, px: s.px, py: s.py, moved: false }
    }
    const onMove = (e: MouseEvent) => {
      const [mx, my] = at(e)
      if (drag && (e.buttons & 1)) {
        if (Math.abs(mx - drag.x) + Math.abs(my - drag.y) > 4) drag.moved = true
        if (drag.moved) {
          s.px = drag.px + mx - drag.x; s.py = drag.py + my - drag.y
          c.classList.add('dragging')
          showTip(null, 0, 0)
          return
        }
      }
      const n = pick(mx, my)
      if (n !== s.hover) {
        s.hover = n
        s.adj = new Set<Nd>()
        if (n) for (const l of s.links as Lk[]) { if (l.a === n) s.adj.add(l.b); if (l.b === n) s.adj.add(l.a) }
      }
      c.style.cursor = n ? 'pointer' : ''
      showTip(n, mx, my)
    }
    const onUp = (e: MouseEvent) => {
      c.classList.remove('dragging')
      if (drag && !drag.moved) {
        const [mx, my] = at(e)
        const n = pick(mx, my)
        if (n) pickRef.current(n)
      }
      drag = null
    }
    const onLeave = () => { s.hover = null; s.adj = new Set(); showTip(null, 0, 0); drag = null; c.classList.remove('dragging') }
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const [mx, my] = at(e)
      const ns = Math.min(2.4, Math.max(0.55, s.scale * (e.deltaY < 0 ? 1.12 : 1 / 1.12)))
      const ox = mx - s.W / 2
      const oy = my - s.H / 2
      s.px = ox - (ox - s.px) * (ns / s.scale)
      s.py = oy - (oy - s.py) * (ns / s.scale)
      s.scale = ns
    }
    c.addEventListener('mousedown', onDown)
    c.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    c.addEventListener('mouseleave', onLeave)
    c.addEventListener('wheel', onWheel, { passive: false })
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); io.disconnect()
      c.removeEventListener('mousedown', onDown); c.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp); c.removeEventListener('mouseleave', onLeave); c.removeEventListener('wheel', onWheel)
    }
  }, [])

  const zoom = (f: number) => { const s = S.current; s.scale = Math.min(2.4, Math.max(0.55, s.scale * f)) }
  const q = g?.quality || {}
  const pct = q.docs ? Math.round((q.entity_rate || 0) * 1000) / 10 : 0
  const types = MODE_TYPES[mode]
  const present = new Set((g?.nodes || []).map((n: any) => n.type))
  return (
    <div className="panel star-panel">
      <div className="star-head">
        <div>
          <h2><span className="bar-ic" />星链云图 · {MODE_NAME[mode]}关联</h2>
          <div className="tip">
            {mode === 'tag' ? '标签共现网络：同一篇文档里同时出现的标签连成一线。节点大小 = 热度（点击 × 3 + 关联文档数），热度最高的标签位于中心。'
              : mode === 'entity' ? '人物 / 机构 / 法规的同篇共现网络：从正文自动识别，关系只表示在同一文档中共同出现，不代表问题线索。'
                : '法规引用网络：同一文档里共同引用的法规连成一线，便于查看哪些规定常被一起适用。'}
          </div>
        </div>
        <div className="star-tools">
          {(['tag', 'entity', 'law'] as Mode[]).map((m) => (
            <button key={m} className={`btn sm star-btn mode${mode === m ? ' on' : ''}`} onClick={() => setMode(m)}>{MODE_NAME[m]}</button>
          ))}
          <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="筛选节点名称…" />
          <button className="btn sm star-btn" title="放大" onClick={() => zoom(1.2)}>＋</button>
          <button className="btn sm star-btn" title="缩小" onClick={() => zoom(1 / 1.2)}>－</button>
          <button className="btn sm star-btn" title="复位" onClick={() => { S.current.fit = true }}>⟲</button>
        </div>
      </div>
      {g && (
        <div className="star-quality">
          {mode === 'tag' ? (
            <>
              <span>标签 <b>{g.total}</b> 个，展示热度前 <b>{g.shown}</b> 个</span>·
              <span>共现关系 <b>{Math.min(46, g.links.length)}</b> 条</span>·
              <span>覆盖文档 <b>{q.docs}</b> 篇</span>·
              <span className="mini">中心 = 热度最高的节点（{g.nodes.find((n: any) => n.key === g.center)?.label || '—'}）</span>
            </>
          ) : (
            <>
              <span>实体识别率 <b className={pct < 60 ? 'warn' : 'ok'}>{pct}%</b>（{q.docs_with_entities}/{q.docs} 篇）</span>·
              <span>疑似噪声已隐藏 <b>{q.entity_noise}</b> 个</span>·
              <span>节点 <b>{g.shown}</b> / {g.total}</span>·
              <span>共现关系 <b>{Math.min(46, g.links.length)}</b> 条</span>·
              <span className="mini">数据不全时显式标注，不以猜测补齐</span>
            </>
          )}
        </div>
      )}
      <div className="star-wrap" ref={wrap}>
        <canvas ref={cv} className="star-canvas" />
        {g && !g.nodes.length && <div className="star-empty">还没有可展示的{MODE_NAME[mode]}节点{mode !== 'tag' ? '（正文里没有识别出人物、机构或法规）' : ''}</div>}
        {!g && <div className="star-empty">正在加载……</div>}
        <div className="star-tip" ref={tip} />
      </div>
      <div className="star-foot">
        <div className="legend">
          {types.map((t) => (
            <span key={t} className={`type-chip${hidden.includes(t) ? '' : ' on'}`} title={hidden.includes(t) ? '点击显示' : '点击隐藏'}
              style={{ opacity: present.has(t) ? 1 : 0.5 }}
              onClick={() => setHidden((h) => (h.includes(t) ? h.filter((x) => x !== t) : [...h, t]))}>
              <i style={{ background: rgba(TYPE_RGB[t], 1), color: rgba(TYPE_RGB[t], 1) }} />{t}
            </span>
          ))}
          <span>◌ 节点大小 = 热度</span>
          <span>〰 流光连线 = 同篇共现{mode === 'entity' ? '（金色为跨类）' : ''}</span>
        </div>
        <span>滚轮缩放 · 拖动平移 · 悬停看证据 · 点击节点下钻</span>
      </div>
    </div>
  )
}
