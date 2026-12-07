import { createContext, useContext } from 'react'
import { api, errMsg } from '../../api/client'

/** 弹窗栈里的一层：阅读原文 / 标签下钻 / 实体下钻 / 标签编辑 / 详情 / 删除核对 / 批量标签 / 标签规范 / 补录 / 重复确认 */
export type View =
  | { k: 'reader'; id: number; kw?: string; origin?: { type: string; name: string }; list?: number[] }
  | { k: 'tag'; tag: string }
  | { k: 'entity'; key: string }
  | { k: 'tags'; id: number }
  | { k: 'detail'; id: number }
  | { k: 'del'; ids: number[]; done?: () => void }
  | { k: 'batchTag'; action: 'add_tags' | 'remove_tags'; ids: number[]; done?: () => void }
  | { k: 'rename'; from: string }
  | { k: 'fix'; doc: any }
  | { k: 'dups'; items: any[]; opts: { doc_type: string; line: string; source: string }; done?: (r: any) => void }

export interface KbCtxT {
  meta: any
  /** 数据变动计数：页面据此重新拉取 */
  tick: number
  bump: () => void
  toast: (msg: string, type?: 'ok' | 'err' | '') => void
  push: (v: View) => void
  replace: (v: View) => void
  back: () => void
  closeAll: () => void
  depth: number
  /** 能维护：平台管理员维护公共库，部门业务账号维护本部门资料 */
  canWrite: boolean
}

export const KbCtx = createContext<KbCtxT>(null as unknown as KbCtxT)
export const useKb = () => useContext(KbCtx)

export const TYPES_PUBLIC = ['法规', '理论文章', '知识参考']
export const SORTS = [
  { value: 'date_desc', label: '形成日期（新→旧）' }, { value: 'date_asc', label: '形成日期（旧→新）' },
  { value: 'created_desc', label: '最近入库' }, { value: 'code_desc', label: '编号倒序' },
]
export const ACTION_NAME: Record<string, string> = {
  kb_import: '导入', kb_import_confirm: '确认导入（重复项）', kb_update: '编辑', kb_retag: '重新打标', kb_delete: '删除',
  kb_add_tags: '批量加标签', kb_remove_tags: '批量去标签', kb_pass: '标记通过', kb_dedup: '去重', kb_link_versions: '建立版本链',
  kb_retag_all: '全库重打标', kb_tag_rename: '标签规范化', kb_tag_remove: '标签移除', kb_alias_delete: '删除标签规范',
  kb_export: '数据导出', kb_reindex: '重建索引',
}

export const terms = (q: string) => (q || '').split(/[\s,，、;；]+/).filter(Boolean).slice(0, 8)
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
export const wordRe = (ws: string[]) => {
  const u = Array.from(new Set(ws.filter(Boolean))).sort((a, b) => b.length - a.length)
  return u.length ? new RegExp(`(${u.map(esc).join('|')})`, 'g') : null
}

export const err = (e: any) => errMsg(e)

/** 下载接口返回的文件（原件 / 纯文本 / 导出），失败时把后端的说明读出来 */
export async function download(url: string, fallback: string, params?: Record<string, string>) {
  try {
    const r = await api.get(url, { params, responseType: 'blob' })
    const m = /filename\*=UTF-8''([^;]+)/.exec(r.headers['content-disposition'] || '')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(r.data)
    a.download = m ? decodeURIComponent(m[1]) : fallback
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 2000)
    return ''
  } catch (e: any) {
    let msg = errMsg(e)
    try { msg = JSON.parse(await e.response.data.text()).detail || msg } catch { /* 不是 JSON */ }
    return msg
  }
}

export const scopeBadge = (scope: string) => (scope === '公共' ? 'badge pub' : 'badge own')
