import { ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../../api/client'
import { canUseModule, useAuth } from '../../auth'
import { KbCtx, KbCtxT, View } from './ctx'
import { ViewHost } from './views'
import './kb.css'

/**
 * 知识库管理工具外框：客户版的深色侧栏（滑动指示、折叠、分组手风琴、悬浮菜单、拖动调宽、拖动排序）
 * + 弹窗栈（返回上一层 / 关闭全部）+ 提示条。法规库、本部门资料库两个原页面也挂在这个侧栏下（知识来源）。
 */
interface Item { key: string; path: string; ic: string; label: string; desc: string; sc?: string; mod?: string; maint?: boolean; fly?: { label: string; path: string }[] }
interface Group { key: string; label: string; items: Item[] }

const GROUPS: Group[] = [
  { key: 'ws', label: '工作区', items: [
    { key: 'dash', path: '/kb', ic: '◈', label: '总览', desc: '知识总量、星链云图、快捷操作' },
    { key: 'work', path: '/kb/work', ic: '▤', label: '知识库工作台', desc: '检索即筛选、使用热度榜、批量维护' },
  ] },
  { key: 'src', label: '知识来源', items: [
    { key: 'reg', path: '/regulations', ic: '§', label: '法规库', sc: '公共', mod: 'regulations', desc: '党内法规与国家法律：条文检索、有效性核对，全部门共用' },
    { key: 'dkb', path: '/dept-kb', ic: '◧', label: '本部门资料库', sc: '私有', mod: 'dept-kb', desc: '只有本部门可见，可同步进本部门智能体知识库' },
  ] },
  { key: 'gov', label: '资源与治理', items: [
    { key: 'imp', path: '/kb/import', ic: '⇪', label: '导入整理', maint: true, desc: '批量导入、自动打标、导入前查重' },
    { key: 'gov', path: '/kb/govern', ic: '⚖', label: '数据治理', maint: true, desc: '质检缺口、标签治理、重复检测、操作审计',
      fly: [{ label: '质检缺口', path: '/kb/govern?t=q' }, { label: '标签治理', path: '/kb/govern?t=t' }, { label: '重复检测', path: '/kb/govern?t=d' }, { label: '操作审计', path: '/kb/govern?t=a' }] },
  ] },
  { key: 'sys', label: '系统', items: [
    { key: 'set', path: '/kb/settings', ic: '⚙', label: '设置', maint: true, desc: '识别引擎、检索索引、智能体同步、数据导出' },
  ] },
]

const readJson = <T,>(k: string, d: T): T => { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) as T : d } catch { return d } }

function activeOf(path: string) {
  const p = path.replace(/\/+$/, '') || '/'
  if (p === '/kb') return 'dash'
  if (p.startsWith('/kb/work')) return 'work'
  if (p.startsWith('/kb/import')) return 'imp'
  if (p.startsWith('/kb/gov')) return 'gov'
  if (p.startsWith('/kb/settings')) return 'set'
  if (p.startsWith('/regulations')) return 'reg'
  if (p.startsWith('/dept-kb')) return 'dkb'
  return ''
}

export function KbShell({ children, embed }: { children: ReactNode; embed?: boolean }) {
  const { user } = useAuth()
  const loc = useLocation()
  const nav = useNavigate()
  const [meta, setMeta] = useState<any>(null)
  const [tick, setTick] = useState(0)
  const bump = useCallback(() => setTick((t) => t + 1), [])
  useEffect(() => { api.get('/kb/meta').then((r) => setMeta(r.data)).catch(() => setMeta((m: any) => m || {})) }, [tick])
  const canWrite = !!(meta?.can_manage_public || meta?.can_manage_dept)

  // 提示条
  const [tst, setTst] = useState({ msg: '', type: '', show: false })
  const tm = useRef(0)
  const toast = useCallback((msg: string, type: 'ok' | 'err' | '' = '') => {
    setTst({ msg, type, show: true })
    window.clearTimeout(tm.current)
    tm.current = window.setTimeout(() => setTst((x) => ({ ...x, show: false })), type === 'err' ? 4200 : 2800)
  }, [])

  // 弹窗栈
  const [stack, setStack] = useState<{ id: number; v: View }[]>([])
  const seq = useRef(0)
  const push = useCallback((v: View) => setStack((s) => [...s, { id: ++seq.current, v }]), [])
  const replace = useCallback((v: View) => setStack((s) => [...s.slice(0, -1), { id: ++seq.current, v }]), [])
  const back = useCallback(() => setStack((s) => s.slice(0, -1)), [])
  const closeAll = useCallback(() => setStack([]), [])
  useEffect(() => {
    if (!stack.length) return undefined
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') back() }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [stack.length, back])

  const ctx: KbCtxT = useMemo(() => ({ meta, tick, bump, toast, push, replace, back, closeAll, depth: stack.length, canWrite }),
    [meta, tick, bump, toast, push, replace, back, closeAll, stack.length, canWrite])

  // 侧栏：宽度、折叠、分组开合、排序（本机记住）
  const [w, setW] = useState(() => Math.min(330, Math.max(170, Number(localStorage.getItem('kb.side.w')) || 216)))
  const [col, setCol] = useState(() => localStorage.getItem('kb.side.col') === '1')
  const [closed, setClosed] = useState<string[]>(() => readJson('kb.side.closed', []))
  const [order, setOrder] = useState<Record<string, string[]>>(() => readJson('kb.side.order', {}))
  useEffect(() => { localStorage.setItem('kb.side.w', String(w)) }, [w])
  useEffect(() => { localStorage.setItem('kb.side.col', col ? '1' : '0') }, [col])
  useEffect(() => { localStorage.setItem('kb.side.closed', JSON.stringify(closed)) }, [closed])
  useEffect(() => { localStorage.setItem('kb.side.order', JSON.stringify(order)) }, [order])

  const groups = useMemo(() => GROUPS.map((g) => {
    const items = g.items.filter((i) => (!i.maint || canWrite) && (!i.mod || canUseModule(user, i.mod)))
      // 平台管理员：本部门资料库显示为各部门概况（只有数量与同步状态，看不到标题和内容）
      .map((i) => (i.key === 'dkb' && user?.role === 'admin'
        ? { ...i, label: '各部门资料库', sc: '概况', desc: '各部门私有库的份数与同步状态；资料内容只对本部门可见' } : i))
    const ord = order[g.key] || []
    items.sort((a, b) => (ord.indexOf(a.key) + 1 || 99) - (ord.indexOf(b.key) + 1 || 99))
    return { ...g, items }
  }).filter((g) => g.items.length), [canWrite, user, order])
  const active = activeOf(loc.pathname)

  // 滑动指示条
  const navRef = useRef<HTMLDivElement>(null)
  const ind = useRef<HTMLDivElement>(null)
  const links = useRef<Record<string, HTMLAnchorElement | null>>({})
  const place = useCallback(() => {
    const el = links.current[active]
    const box = ind.current
    if (!box) return
    const g = groups.find((x) => x.items.some((i) => i.key === active))
    if (!el || !g || (closed.includes(g.key) && !col)) { box.style.opacity = '0'; return }
    box.style.transform = `translateY(${el.offsetTop}px)`
    box.style.height = `${el.offsetHeight}px`
    box.style.opacity = '1'
  }, [active, groups, closed, col])
  useLayoutEffect(() => { place(); const t = window.setTimeout(place, 330); return () => window.clearTimeout(t) }, [place, w])

  // 拖动排序（同组内）
  const [drag, setDrag] = useState<{ g: string; k: string } | null>(null)
  const [over, setOver] = useState('')
  const drop = (g: Group, k: string) => {
    if (!drag || drag.g !== g.key || drag.k === k) return
    const keys = g.items.map((i) => i.key).filter((x) => x !== drag.k)
    keys.splice(keys.indexOf(k), 0, drag.k)
    setOrder({ ...order, [g.key]: keys })
  }

  // 拖动边缘调宽：窄于 110 自动折叠
  const resizing = useRef(false)
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    const x0 = e.clientX
    const w0 = col ? 68 : w
    resizing.current = true
    const handle = e.currentTarget as HTMLElement
    handle.classList.add('dragging')
    const mv = (ev: MouseEvent) => {
      const raw = Math.min(330, Math.max(64, w0 + ev.clientX - x0))
      if (raw < 110) setCol(true)
      else { setCol(false); setW(Math.max(170, raw)) }
    }
    const up = () => {
      resizing.current = false
      handle.classList.remove('dragging')
      window.removeEventListener('mousemove', mv)
      window.removeEventListener('mouseup', up)
    }
    window.addEventListener('mousemove', mv)
    window.addEventListener('mouseup', up)
  }

  const go = (e: React.MouseEvent, path: string) => {
    if (e.ctrlKey || e.metaKey || e.button === 1) return
    e.preventDefault()
    nav(path)
  }
  const sub = !meta ? '加载中…' : meta.can_manage_public ? '管理员控制台 · 公共库'
    : meta.can_manage_dept ? `${meta.dept?.name || '本部门'} · 本部门资料维护` : '只读查看 · 公共库 + 本部门'
  const top = stack.length - 1
  return (
    <KbCtx.Provider value={ctx}>
      <div className="kbx-app" style={{ ['--sideW' as any]: `${col ? 68 : w}px` }}>
        <aside className={`kbs side${col ? ' collapsed' : ''}`}>
          <div className="logo">
            <span className="mark">✦</span>
            <span className="lt">知识库管理工具<small>{sub}</small></span>
          </div>
          <button className="side-toggle" title={col ? '展开侧栏' : '折叠侧栏'} onClick={() => setCol(!col)}>{col ? '»' : '«'}</button>
          <div className="nav" ref={navRef}>
            <div className="nav-indicator" ref={ind} />
            {groups.map((g) => (
              <div key={g.key} className={`grp${closed.includes(g.key) ? ' closed' : ''}`}>
                <div className="grp-hd" onClick={() => !col && setClosed(closed.includes(g.key) ? closed.filter((x) => x !== g.key) : [...closed, g.key])}>
                  <span className="gt">{g.label}</span><span className="chev">▾</span>
                </div>
                <div className="grp-body" style={{ maxHeight: g.items.length * 48 + 8 }}>
                  {g.items.map((i) => (
                    <a key={i.key} href={i.path} ref={(el) => { links.current[i.key] = el }}
                      className={`nav-link${active === i.key ? ' on' : ''}${i.fly ? ' has-fly' : ''}${over === i.key ? ' drag-over' : ''}${drag?.k === i.key ? ' dragging' : ''}`}
                      onClick={(e) => go(e, i.path)} draggable
                      onDragStart={(e) => { setDrag({ g: g.key, k: i.key }); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', i.key) }}
                      onDragOver={(e) => { if (drag?.g === g.key) { e.preventDefault(); setOver(i.key) } }}
                      onDragLeave={() => setOver('')}
                      onDrop={(e) => { e.preventDefault(); drop(g, i.key); setOver(''); setDrag(null) }}
                      onDragEnd={() => { setOver(''); setDrag(null) }}>
                      <i className="ic">{i.ic}</i>
                      <span className="tx">{i.label}</span>
                      {i.sc && <span className="sc">{i.sc}</span>}
                      <span className="grip" title="拖动排序">⋮⋮</span>
                      <span className="flyout">
                        <b>{i.label}</b>
                        <p>{i.desc}</p>
                        {i.fly?.map((f) => <span key={f.path} className="fi" onClick={(e) => { e.preventDefault(); e.stopPropagation(); nav(f.path) }}>{f.label}</span>)}
                      </span>
                    </a>
                  ))}
                </div>
              </div>
            ))}
          </div>
          <div className="side-foot">公共库 + 本部门资料 · 数据按部门隔离<br />拖动边缘调宽 · 拖动菜单排序</div>
          <div className="resize-handle" onMouseDown={startResize} title="拖动调整宽度" />
        </aside>
        <main className={embed ? 'main embed' : 'main kbs'}>{children}</main>
      </div>
      {stack.length > 0 && createPortal(
        <div className="kbs mask" onMouseDown={(e) => { if (e.target === e.currentTarget) back() }}>
          {stack.map((f, i) => <div key={f.id} style={{ display: i === top ? 'contents' : 'none' }}><ViewHost v={f.v} /></div>)}
        </div>, document.body)}
      {createPortal(<div className="kbs"><div className={`toast ${tst.type}${tst.show ? ' show' : ''}`}>{tst.msg}</div></div>, document.body)}
    </KbCtx.Provider>
  )
}
