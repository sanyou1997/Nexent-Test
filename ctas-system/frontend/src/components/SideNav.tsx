import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Tooltip } from 'antd'
import { CaretRightOutlined, HolderOutlined } from '@ant-design/icons'
import type { NavGroup, NavItem } from '../nav'
import './SideNav.css'

/** 侧边栏：选中指示器（滑动）、手风琴分组、收起后悬停浮出菜单、拖拽调宽度、拖拽排序（组内条目 / 分组）。
 *  排序、宽度、展开状态按账号存在本机（localStorage），「恢复默认」可清除。 */
interface Props {
  groups: NavGroup[]
  activeKey: string
  collapsed: boolean
  storeKey: string                 // 按账号区分的本机存储键
  onNavigate: (item: NavItem, group: NavGroup) => void
}

interface Order { groups: string[]; items: Record<string, string[]> }

function load<T>(k: string, d: T): T {
  try { const v = localStorage.getItem(k); return v ? JSON.parse(v) as T : d } catch { return d }
}
function save(k: string, v: unknown) {
  try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* ignore */ }
}

function applyOrder(groups: NavGroup[], order: Order): NavGroup[] {
  const gi = (k: string) => { const i = order.groups.indexOf(k); return i < 0 ? 999 + groups.findIndex((g) => g.key === k) : i }
  return [...groups].sort((a, b) => gi(a.key) - gi(b.key)).map((g) => {
    const o = order.items[g.key]
    if (!o) return g
    const ii = (k: string) => { const i = o.indexOf(k); return i < 0 ? 999 + g.items.findIndex((x) => x.key === k) : i }
    return { ...g, items: [...g.items].sort((a, b) => ii(a.key) - ii(b.key)) }
  })
}

export function resetNavPrefs(storeKey: string) {
  try { localStorage.removeItem(`${storeKey}.order`); localStorage.removeItem(`${storeKey}.open`) } catch { /* ignore */ }
}

export default function SideNav({ groups: raw, activeKey, collapsed, storeKey, onNavigate }: Props) {
  const [order, setOrder] = useState<Order>(() => load(`${storeKey}.order`, { groups: [], items: {} }))
  const [open, setOpen] = useState<string[]>(() => load(`${storeKey}.open`, [] as string[]))
  const [accordion, setAccordion] = useState<boolean>(() => load(`${storeKey}.accordion`, true))
  const groups = useMemo(() => applyOrder(raw, order), [raw, order])
  const activeGroup = useMemo(() => groups.find((g) => g.items.some((i) => i.key === activeKey))?.key || '', [groups, activeKey])

  useEffect(() => { setOrder(load(`${storeKey}.order`, { groups: [], items: {} })); setOpen(load(`${storeKey}.open`, [])) }, [storeKey])
  useEffect(() => save(`${storeKey}.open`, open), [storeKey, open])
  useEffect(() => save(`${storeKey}.accordion`, accordion), [storeKey, accordion])
  // 进入某页面时自动展开它所在的分组（手风琴模式下收起其他分组）
  useEffect(() => {
    if (!activeGroup) return
    setOpen((o) => (o.includes(activeGroup) ? o : accordion ? [activeGroup] : [...o, activeGroup]))
  }, [activeGroup, accordion])

  const toggle = (k: string) => setOpen((o) => (o.includes(k) ? o.filter((x) => x !== k) : accordion ? [k] : [...o, k]))
  // 点一级菜单：不是当前所在板块时，直接进入它的第一个二级页面并展开（同一帧里收起旧板块，避免旧页面残留、菜单上下跳）；
  // 点当前所在板块只做展开 / 收起
  const clickGroup = (g: NavGroup) => {
    if (g.key === activeGroup || !g.items.length) { toggle(g.key); return }
    setOpen((o) => (accordion ? [g.key] : o.includes(g.key) ? o : [...o, g.key]))
    onNavigate(g.items[0], g)
  }

  // ---------------- 选中指示器：滑动到当前条目（所在分组收起时停在分组标题上） ----------------
  const scrollRef = useRef<HTMLDivElement>(null)
  const [ind, setInd] = useState<{ top: number; height: number; show: boolean }>({ top: 0, height: 0, show: false })
  const measure = useCallback(() => {
    const box = scrollRef.current
    if (!box) return
    const el = box.querySelector<HTMLElement>(`[data-nav-key="${CSS.escape(activeKey)}"]`)
      || (activeGroup ? box.querySelector<HTMLElement>(`[data-nav-group="${CSS.escape(activeGroup)}"]`) : null)
    // 只在位置真的变了才更新：每次渲染后都会量一次，若总是给新对象会无限重渲染
    if (!el) { setInd((s) => (s.show ? { ...s, show: false } : s)); return }
    const b = box.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    const top = Math.round(r.top - b.top + box.scrollTop)
    const height = Math.round(r.height)
    setInd((s) => (s.show && s.top === top && s.height === height ? s : { top, height, show: true }))
  }, [activeKey, activeGroup])
  // 只在当前项、分组展开、排序或收起状态变化时量（不带依赖会每次渲染都量，路由切换时可能触发无限重渲染）
  useLayoutEffect(() => { measure() }, [measure, open, groups, collapsed])
  // 分组展开 / 收起动画期间逐帧跟随（只在动画开始、结束各量一次会让指示器先停在半路再跳一下）
  useEffect(() => {
    let raf = 0
    const end = performance.now() + 320
    const step = () => { measure(); if (performance.now() < end) raf = requestAnimationFrame(step) }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [open, collapsed, measure])

  // ---------------- 拖拽排序 ----------------
  const drag = useRef<{ kind: 'item' | 'group'; group: string; key: string } | null>(null)
  const [over, setOver] = useState<{ key: string; after: boolean } | null>(null)
  const commit = (next: Order) => { setOrder(next); save(`${storeKey}.order`, next) }
  const dropOn = (kind: 'item' | 'group', group: string, key: string, after: boolean) => {
    const d = drag.current
    setOver(null)
    if (!d || d.kind !== kind || d.key === key) return
    if (kind === 'group') {
      const keys = groups.map((g) => g.key).filter((k) => k !== d.key)
      keys.splice(keys.indexOf(key) + (after ? 1 : 0), 0, d.key)
      commit({ ...order, groups: keys })
    } else {
      if (d.group !== group) return                    // 只在同一分组内排序
      const g = groups.find((x) => x.key === group)
      if (!g) return
      const keys = g.items.map((i) => i.key).filter((k) => k !== d.key)
      keys.splice(keys.indexOf(key) + (after ? 1 : 0), 0, d.key)
      commit({ ...order, items: { ...order.items, [group]: keys } })
    }
  }
  const dragProps = (kind: 'item' | 'group', group: string, key: string) => ({
    draggable: !collapsed,
    onDragStart: (e: React.DragEvent) => {
      e.stopPropagation()
      drag.current = { kind, group, key }
      e.dataTransfer.effectAllowed = 'move'
      try { e.dataTransfer.setData('text/plain', key) } catch { /* ignore */ }
    },
    onDragOver: (e: React.DragEvent) => {
      const d = drag.current
      if (!d || d.kind !== kind || (kind === 'item' && d.group !== group)) return
      e.preventDefault()
      e.stopPropagation()
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
      const after = e.clientY > r.top + r.height / 2
      if (over?.key !== key || over.after !== after) setOver({ key, after })
    },
    onDragLeave: () => setOver((o) => (o?.key === key ? null : o)),
    onDrop: (e: React.DragEvent) => {
      e.preventDefault()
      e.stopPropagation()
      const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
      dropOn(kind, group, key, e.clientY > r.top + r.height / 2)
    },
    onDragEnd: () => { drag.current = null; setOver(null) },
  })
  const dropCls = (key: string) => (over?.key === key ? (over.after ? ' sn-drop-after' : ' sn-drop-before') : '')

  // ---------------- 收起状态：悬停浮出菜单 ----------------
  const [fly, setFly] = useState<{ group: string; top: number } | null>(null)
  const flyTimer = useRef(0)
  const showFly = (g: string, el: HTMLElement) => {
    window.clearTimeout(flyTimer.current)
    const r = el.getBoundingClientRect()
    setFly({ group: g, top: Math.min(r.top, window.innerHeight - 80) })
  }
  const hideFly = () => { window.clearTimeout(flyTimer.current); flyTimer.current = window.setTimeout(() => setFly(null), 180) }
  const keepFly = () => window.clearTimeout(flyTimer.current)
  useEffect(() => { if (!collapsed) setFly(null) }, [collapsed])
  const flyGroup = fly ? groups.find((g) => g.key === fly.group) : null

  if (collapsed) {
    return (
      <div className="sn sn-collapsed" ref={scrollRef}>
        <div className={`sn-indicator${ind.show ? ' show' : ''}`} style={{ transform: `translateY(${ind.top}px)`, height: ind.height }} />
        {groups.map((g) => (
          <div key={g.key} data-nav-group={g.key}
            className={`sn-rail${g.key === activeGroup ? ' active' : ''}${fly?.group === g.key ? ' hover' : ''}`}
            onMouseEnter={(e) => showFly(g.key, e.currentTarget)} onMouseLeave={hideFly}
            onClick={() => { if (g.items.length && g.key !== activeGroup) { setFly(null); onNavigate(g.items[0], g) } }}>
            <span className="sn-rail-icon">{g.icon}</span>
          </div>
        ))}
        {flyGroup && fly && (
          <div className="sn-flyout" style={{ top: fly.top }} onMouseEnter={keepFly} onMouseLeave={hideFly}>
            <div className="sn-fly-head">
              <span className="sn-fly-icon">{flyGroup.icon}</span>
              <div>
                <div className="sn-fly-title">{flyGroup.label}</div>
                <div className="sn-fly-desc">{flyGroup.desc}</div>
              </div>
            </div>
            {flyGroup.items.map((i) => (
              <div key={i.key} className={`sn-fly-item${i.key === activeKey ? ' active' : ''}`}
                onClick={() => { setFly(null); onNavigate(i, flyGroup) }}>
                <span className="sn-item-icon">{i.icon}</span>
                <div className="sn-fly-text">
                  <div>{i.label}{i.badge && <span className="sn-badge">{i.badge}</span>}</div>
                  {i.desc && <div className="sn-fly-sub">{i.desc}</div>}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="sn" ref={scrollRef}>
      <div className={`sn-indicator${ind.show ? ' show' : ''}`} style={{ transform: `translateY(${ind.top}px)`, height: ind.height }} />
      <div className="sn-tools">
        <Tooltip title={accordion ? '手风琴：一次只展开一个板块（点击改为可同时展开多个）' : '可同时展开多个板块（点击改为手风琴）'}>
          <button className={`sn-tool${accordion ? ' on' : ''}`} onClick={() => {
            setAccordion(!accordion)
            if (!accordion) setOpen(activeGroup ? [activeGroup] : [])
          }}>手风琴</button>
        </Tooltip>
        <Tooltip title="展开全部板块"><button className="sn-tool" onClick={() => { setAccordion(false); setOpen(groups.map((g) => g.key)) }}>全部展开</button></Tooltip>
        <Tooltip title="收起全部板块"><button className="sn-tool" onClick={() => setOpen([])}>全部收起</button></Tooltip>
      </div>
      {groups.map((g) => {
        const isOpen = open.includes(g.key)
        const single = g.items.length === 1 && g.key === 'home'
        if (single) {
          const i = g.items[0]
          return (
            <div key={g.key} {...dragProps('group', '', g.key)} className={`sn-group-wrap${dropCls(g.key)}`}>
              <div data-nav-key={i.key} className={`sn-item sn-top${i.key === activeKey ? ' active' : ''}`} onClick={() => onNavigate(i, g)}>
                <span className="sn-item-icon">{i.icon}</span><span className="sn-item-label">{i.label}</span>
              </div>
            </div>
          )
        }
        return (
          <div key={g.key} className={`sn-group-wrap${dropCls(g.key)}`} {...dragProps('group', '', g.key)}>
            <div data-nav-group={g.key} className={`sn-group${isOpen ? ' open' : ''}${g.key === activeGroup ? ' has-active' : ''}`}
              onClick={() => clickGroup(g)} title={g.desc}>
              <span className="sn-group-icon">{g.icon}</span>
              <span className="sn-group-label">{g.label}</span>
              <span className="sn-group-count">{g.items.length}</span>
              <CaretRightOutlined className="sn-caret" />
            </div>
            <div className={`sn-items${isOpen ? ' open' : ''}`} style={{ gridTemplateRows: isOpen ? '1fr' : '0fr' }}>
              <div className="sn-items-inner">
                {g.items.map((i) => (
                  <div key={i.key} data-nav-key={isOpen ? i.key : undefined}
                    className={`sn-item${i.key === activeKey ? ' active' : ''}${dropCls(i.key)}`}
                    onClick={() => onNavigate(i, g)} title={i.desc || i.label} {...dragProps('item', g.key, i.key)}>
                    <span className="sn-item-icon">{i.icon}</span>
                    <span className="sn-item-label">{i.label}</span>
                    {i.badge && <span className="sn-badge">{i.badge}</span>}
                    <HolderOutlined className="sn-grip" />
                  </div>
                ))}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}
