import { ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../../api/client'
import { KbCtx, KbCtxT, View } from './ctx'
import { ViewHost } from './views'
import './kb.css'

/**
 * 知识库页面外壳：菜单（总览、工作台、法规库、本部门资料库、导入整理、数据治理、设置）在平台侧边栏「知识库」下，
 * 这里只提供知识库的公共上下文 + 弹窗栈（返回上一层 / 关闭全部，Esc 返回）+ 提示条。
 * embed：法规库、本部门资料库原页面，不套知识库样式。
 */
export function KbShell({ children, embed }: { children: ReactNode; embed?: boolean }) {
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

  const top = stack.length - 1
  return (
    <KbCtx.Provider value={ctx}>
      {embed ? children : <div className="kbs kbx-page">{children}</div>}
      {stack.length > 0 && createPortal(
        <div className="kbs mask" onMouseDown={(e) => { if (e.target === e.currentTarget) back() }}>
          {stack.map((f, i) => <div key={f.id} style={{ display: i === top ? 'contents' : 'none' }}><ViewHost v={f.v} /></div>)}
        </div>, document.body)}
      {createPortal(<div className="kbs"><div className={`toast ${tst.type}${tst.show ? ' show' : ''}`}>{tst.msg}</div></div>, document.body)}
    </KbCtx.Provider>
  )
}
