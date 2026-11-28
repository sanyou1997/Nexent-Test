import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Block, OutputOptions, Role, CH, PITCH, PT, PAGE, LINES, CHARS, CONTENT_W, CONTENT_H,
  charW, textW, splitTitle, signLayout, fitOrgSize, HEAD_ROLES,
} from './gongwen'

// A4 版面预览：按 GB/T 9704 的 22 行 × 28 字逐行排版、分页（近似；以 Word 实际排版为准）

type Font = 'title' | 'body' | 'h1' | 'h2' | 'page'
interface Seg { t: string; f: Font; color?: string }
interface Line {
  kind: 'line'
  segs: Seg[]
  size: number // pt
  left: number // 字
  right: number // 字
  align: 'justify' | 'left' | 'center' | 'right'
  last: boolean
  pageBreak?: boolean
}
interface Box { kind: 'box'; h: number; node: (key: string) => JSX.Element; pageBreak?: boolean }
type Item = Line | Box

const FONT: Record<Font, string> = {
  title: '"Times New Roman", "方正小标宋简体", "FZXiaoBiaoSong-B05S", "华文中宋", "STZhongsong", "SimSun", serif',
  body: '"Times New Roman", "仿宋_GB2312", "FangSong_GB2312", "仿宋", "FangSong", "STFangsong", serif',
  h1: '"Times New Roman", "黑体", "SimHei", "Heiti SC", sans-serif',
  h2: '"Times New Roman", "楷体_GB2312", "KaiTi_GB2312", "楷体", "KaiTi", "STKaiti", serif',
  page: '"宋体", "SimSun", serif',
}
const NO_START = '，。、；：？！）》」』”’…%,.;:?!)'

function wrap(segs: Seg[], capFirst: number, capRest: number): Seg[][] {
  const chars: { c: string; f: Font; color?: string }[] = []
  for (const s of segs) for (const c of s.t) chars.push({ c, f: s.f, color: s.color })
  const lines: typeof chars[] = []
  let cur: typeof chars = []
  let w = 0
  let cap = capFirst
  for (const ch of chars) {
    const cw = charW(ch.c)
    if (w + cw > cap + 0.01 && cur.length && !NO_START.includes(ch.c)) {
      lines.push(cur)
      cur = []
      w = 0
      cap = capRest
    }
    cur.push(ch)
    w += cw
  }
  if (cur.length || !lines.length) lines.push(cur)
  return lines.map((ln) => {
    const out: Seg[] = []
    for (const ch of ln) {
      const last = out[out.length - 1]
      if (last && last.f === ch.f && last.color === ch.color) last.t += ch.c
      else out.push({ t: ch.c, f: ch.f, color: ch.color })
    }
    return out
  })
}

function para(segs: Seg[], o: { first?: number; left?: number; hanging?: number; right?: number; size?: number;
  align?: Line['align']; cap?: number; pageBreak?: boolean }): Line[] {
  const size = o.size ?? 16
  const per = o.cap ?? CHARS
  const left = o.left ?? 0
  const right = o.right ?? 0
  const firstStart = o.hanging ? left - o.hanging : left + (o.first ?? 0)
  const restStart = left
  const lines = wrap(segs, per - firstStart - right, per - restStart - right)
  return lines.map((ln, i) => ({
    kind: 'line', segs: ln, size, left: i === 0 ? firstStart : restStart, right, align: o.align ?? 'justify',
    last: i === lines.length - 1, pageBreak: i === 0 ? o.pageBreak : false,
  }))
}

const blank = (): Line => ({ kind: 'line', segs: [], size: 16, left: 0, right: 0, align: 'left', last: true })

function headingSegs(text: string, role: Role): Seg[] {
  const f: Font = role === 'h1' ? 'h1' : role === 'h2' ? 'h2' : 'body'
  if (role === 'h1' || role === 'h2') {
    const m = /[。！？]/.exec(text)
    if (m && m.index + 1 < text.length && m.index + 1 <= 60) {
      return [{ t: text.slice(0, m.index + 1), f }, { t: text.slice(m.index + 1), f: 'body' }]
    }
  }
  return [{ t: text, f }]
}

function layout(blocks: Block[], opts: OutputOptions): { items: Item[]; banji: Block[] } {
  const items: Item[] = []
  const list = blocks.filter((b) => b.kind === 'table' || b.text.trim())
  const find = (r: Role) => list.find((b) => b.role === r)?.text.trim() ?? ''
  const orgMark = (opts.org_mark || find('org_mark')).trim()
  const redhead = opts.layout === 'redhead' && !!orgMark
  let flow = list
  if (redhead) {
    flow = list.filter((b) => !HEAD_ROLES.includes(b.role))
    const marks = list.filter((b) => b.role === 'mark').map((b) => b.text.trim())
    for (const m of marks) items.push(...para([{ t: m, f: 'h1' }], { align: 'left' }))
    const size = fitOrgSize(orgMark)
    const gap = Math.max(0, 35 - marks.length * PITCH)
    const orgH = size * 1.3 * PT
    const docNo = (opts.doc_no || find('doc_no')).replace(/\s*签\s*发\s*人.*$/, '')
    const signer = opts.signer
    items.push({
      kind: 'box', h: (gap + orgH) / PITCH + 2,
      node: (key) => (
        <div key={key} style={{ height: `calc(var(--mm) * ${gap + orgH + 2 * PITCH})`, position: 'relative' }}>
          <div style={{ position: 'absolute', top: `calc(var(--mm) * ${gap})`, left: 0, right: 0, textAlign: 'center',
            color: '#e00', fontFamily: FONT.title, fontSize: `calc(var(--mm) * ${size * PT})`, lineHeight: 1.3, whiteSpace: 'nowrap' }}>
            {orgMark}
          </div>
        </div>
      ),
    })
    items.push({
      kind: 'box', h: 3,
      node: (key) => (
        <div key={key} style={{ height: `calc(var(--mm) * ${PITCH * 3})` }}>
          <div className="gw-docno" style={{ height: `calc(var(--mm) * ${PITCH})`, fontSize: `calc(var(--mm) * ${16 * PT})`,
            fontFamily: FONT.body, borderBottom: 'calc(var(--mm) * 0.5) solid #e00',
            justifyContent: signer ? 'space-between' : 'center',
            paddingLeft: signer ? `calc(var(--mm) * ${CH})` : 0, paddingRight: signer ? `calc(var(--mm) * ${CH})` : 0 }}>
            <span>{docNo}</span>
            {signer && <span>签发人：<span style={{ fontFamily: FONT.h2 }}>{signer}</span></span>}
          </div>
        </div>
      ),
    })
    items.push(blank(), blank())
  }

  const banji: Block[] = []
  for (let k = 0; k < flow.length;) {
    const b = flow[k]
    const r = b.role
    const t = b.text.trim()
    if (r === 'cc' || r === 'imprint') { banji.push(b); k++; continue }
    if (r === 'title' || r === 'attach_title') {
      const lines: string[] = []
      while (k < flow.length && flow[k].role === r) { lines.push(flow[k].text.trim()); k++ }
      for (const l of lines.length === 1 ? splitTitle(lines[0]) : lines) {
        items.push(...para([{ t: l, f: 'title' }], { size: 22, cap: CONTENT_W / (22 * PT), align: 'center' }))
      }
      items.push(blank())
      continue
    }
    if (r === 'attachment') {
      const group: string[] = []
      while (k < flow.length && flow[k].role === 'attachment') { group.push(flow[k].text.trim()); k++ }
      items.push(blank())
      const m0 = /^附件：\s*(\d{1,2}\.)?/.exec(group[0])
      const numbered = !!(m0 && m0[1]) || group.length > 1
      const nw = m0 && m0[1] ? textW(m0[1]) : numbered ? 1 : 0
      group.forEach((g, gi) => {
        if (gi === 0) items.push(...para([{ t: g, f: 'body' }], { left: 5 + nw, hanging: 3 + nw }))
        else {
          const mm = /^\d{1,2}\./.exec(g)
          const w2 = mm ? textW(mm[0]) : 0
          items.push(...para([{ t: g, f: 'body' }], { left: 5 + Math.max(nw, w2), hanging: w2 }))
        }
      })
      continue
    }
    if (r === 'signature' || r === 'date') {
      const sigs: string[] = []
      while (k < flow.length && flow[k].role === 'signature') { sigs.push(flow[k].text.trim()); k++ }
      let date = ''
      if (k < flow.length && flow[k].role === 'date') { date = flow[k].text.trim(); k++ }
      const L = signLayout(sigs, date, opts.seal)
      for (let i = 0; i < L.blank; i++) items.push(blank())
      sigs.forEach((s, i) => items.push(...para([{ t: s, f: 'body' }], { align: 'right', right: L.sig[i] })))
      if (date) items.push(...para([{ t: date, f: 'body' }], { align: 'right', right: L.date }))
      continue
    }
    if (r === 'table') {
      const rows = b.rows ?? []
      const cols = Math.max(1, ...rows.map((x) => x.length))
      const cellCap = (CONTENT_W / cols) / (14 * PT) - 0.6
      const rowLines = rows.map((row) => Math.max(1, ...row.map((c) => Math.ceil(textW(c || ' ') / Math.max(1, cellCap)))))
      const hMm = rowLines.reduce((s, n) => s + n * 14 * 1.25 * PT + 1.2, 0)
      items.push({
        kind: 'box', h: hMm / PITCH + 1,
        node: (key) => (
          <div key={key} style={{ paddingBottom: `calc(var(--mm) * ${PITCH})` }}>
            <table className="gw-table" style={{ fontSize: `calc(var(--mm) * ${14 * PT})` }}>
              <tbody>
                {rows.map((row, ri) => (
                  <tr key={ri}>
                    {Array.from({ length: cols }, (_, ci) => (
                      <td key={ci} style={{ fontFamily: ri === 0 ? FONT.h1 : FONT.body, textAlign: ri === 0 ? 'center' : 'left' }}>{row[ci] ?? ''}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ),
      })
      k++
      continue
    }
    if (r === 'recipient') items.push(...para([{ t, f: 'body' }], {}))
    else if (r === 'body' || r === 'h1' || r === 'h2' || r === 'h3' || r === 'h4') items.push(...para(headingSegs(t, r), { first: 2 }))
    else if (r === 'note') items.push(...para([{ t, f: 'body' }], { first: 2 }))
    else if (r === 'attach_head') items.push(...para([{ t: t.replace(/\s/g, ''), f: 'h1' }], { align: 'left', pageBreak: true }))
    else if (r === 'mark') items.push(...para([{ t, f: 'h1' }], { align: 'left' }))
    else if (r === 'org_mark') items.push(...para([{ t, f: 'title' }], { size: 22, cap: 20, align: 'center' }))
    else if (r === 'doc_no') items.push(...para([{ t, f: 'body' }], { align: 'center' }))
    else if (r === 'signer') items.push(...para([{ t, f: 'body' }], { align: 'right' }))
    else items.push(...para([{ t, f: 'body' }], { first: 2 }))
    k++
  }
  return { items, banji }
}

function paginate(items: Item[], banjiRows: number): Item[][] {
  const pages: Item[][] = [[]]
  let used = 0
  for (const it of items) {
    const h = it.kind === 'line' ? 1 : it.h
    if (it.pageBreak && pages[pages.length - 1].length) { pages.push([]); used = 0 }
    if (used + h > LINES + 0.01 && used > 0) { pages.push([]); used = 0 }
    pages[pages.length - 1].push(it)
    used += h
  }
  if (banjiRows && used + banjiRows > LINES + 0.01) pages.push([])
  return pages
}

function renderLine(l: Line, key: string) {
  const just = l.align === 'justify'
  return (
    <div key={key} className="gw-line" style={{
      height: `calc(var(--mm) * ${PITCH})`, lineHeight: `calc(var(--mm) * ${PITCH})`,
      paddingLeft: `calc(var(--mm) * ${l.left * CH})`, paddingRight: `calc(var(--mm) * ${l.right * CH})`,
      fontSize: `calc(var(--mm) * ${l.size * PT})`,
      textAlign: just ? 'justify' : l.align, textAlignLast: just && !l.last ? 'justify' : (just ? 'left' : l.align),
      letterSpacing: l.size === 16 ? `calc(var(--mm) * ${CH - 16 * PT})` : undefined,
    }}>
      {l.segs.map((s, i) => <span key={i} style={{ fontFamily: FONT[s.f], color: s.color }}>{s.t}</span>)}
    </div>
  )
}

export default function GongwenPreview({ blocks, opts }: { blocks: Block[]; opts: OutputOptions }) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const [mm, setMm] = useState(2.6)
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setMm(Math.min(3.78, Math.max(1.4, (el.clientWidth - 24) / PAGE.w))))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const { pages, banji } = useMemo(() => {
    const { items, banji } = layout(blocks, opts)
    return { pages: paginate(items, banji.length), banji }
  }, [blocks, opts])

  return (
    <div ref={wrapRef} className="gw-preview" style={{ ['--mm' as string]: `${mm}px` }}>
      {pages.map((items, pi) => {
        const isLast = pi === pages.length - 1
        const odd = (pi + 1) % 2 === 1
        return (
          <div key={pi} className="gw-page" style={{ width: `calc(var(--mm) * ${PAGE.w})`, height: `calc(var(--mm) * ${PAGE.h})` }}>
            <div className="gw-content" style={{
              left: `calc(var(--mm) * ${PAGE.left})`, top: `calc(var(--mm) * ${PAGE.top})`,
              width: `calc(var(--mm) * ${CONTENT_W})`, height: `calc(var(--mm) * ${CONTENT_H})`,
            }}>
              {items.map((it, i) => (it.kind === 'line' ? renderLine(it, `${pi}-${i}`) : it.node(`${pi}-${i}`)))}
              {isLast && banji.length > 0 && (
                <div className="gw-banji" style={{ fontSize: `calc(var(--mm) * ${14 * PT})`, fontFamily: FONT.body }}>
                  {banji.map((b, i) => {
                    const t = b.text.trim()
                    if (b.role === 'imprint') {
                      const [org, date] = t.includes('\t') ? t.split('\t') : [t.replace(/\s*\d{4}年.*$/, ''), (t.match(/\d{4}年.*$/) || [''])[0]]
                      return (
                        <div key={i} className="gw-banji-row" style={{ height: `calc(var(--mm) * ${PITCH})`, display: 'flex', justifyContent: 'space-between',
                          padding: `0 calc(var(--mm) * ${14 * PT})` }}>
                          <span>{org}</span><span>{date}</span>
                        </div>
                      )
                    }
                    return (
                      <div key={i} className="gw-banji-row" style={{ minHeight: `calc(var(--mm) * ${PITCH})`,
                        paddingLeft: `calc(var(--mm) * ${14 * PT * 4})`, textIndent: `calc(var(--mm) * ${-14 * PT * 3})`,
                        paddingRight: `calc(var(--mm) * ${14 * PT})` }}>{t}</div>
                    )
                  })}
                </div>
              )}
            </div>
            {opts.page_number && (
              <div className="gw-pageno" style={{
                top: `calc(var(--mm) * ${PAGE.top + CONTENT_H + 7 - 2.6})`, fontFamily: FONT.page,
                fontSize: `calc(var(--mm) * ${14 * PT})`,
                ...(odd ? { right: `calc(var(--mm) * ${PAGE.right + 14 * PT})` } : { left: `calc(var(--mm) * ${PAGE.left + 14 * PT})` }),
              }}>— {pi + 1} —</div>
            )}
          </div>
        )
      })}
      <div className="gw-preview-note">预览按每页 22 行、每行 28 字近似排版；分页、字体以下载的 Word 为准（需安装方正小标宋简体、仿宋_GB2312 等字体）。</div>
    </div>
  )
}
