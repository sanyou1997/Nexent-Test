// 公文规范化工作台：类型与版式计算（与后端 app/gongwen_std.py 的规则保持一致，预览才能和 Word 输出对得上）

export type Role =
  | 'mark' | 'org_mark' | 'doc_no' | 'signer' | 'title' | 'recipient' | 'body'
  | 'h1' | 'h2' | 'h3' | 'h4' | 'attachment' | 'signature' | 'date' | 'note'
  | 'attach_head' | 'attach_title' | 'cc' | 'imprint' | 'table'

export interface AiEdit { before: string; after: string; reason: string; type?: string }

export interface Block {
  id: number
  kind: 'p' | 'table'
  role: Role
  auto_role?: Role
  text: string
  orig: string
  rows?: string[][]
  reasons?: string[]
  locked?: boolean
  edited?: boolean
  ai_edits?: AiEdit[]
  renorm?: boolean
}

export interface CheckItem {
  level: 'error' | 'warn' | 'info'
  category: string
  message: string
  block: number
  start: number
  end: number
  locate?: string
  context?: string
}

export interface CheckResult {
  items: CheckItem[]
  score: number
  stats: { chars: number; segments: number; errors: number; warns: number; infos: number }
}

export interface FixSummary { type: string; desc: string; count: number }

export interface ImportResult {
  source: { name: string; type: string; sha256: string; chars: number }
  warnings: string[]
  blocks: Block[]
  fix_summary: FixSummary[]
  header: { org_mark: string; doc_no: string; signer: string; marks: string[] }
  check: CheckResult
  score_before: number
  stats_before: CheckResult['stats']
  style_issues: { level: string; message: string; locate?: string }[]
  roles: Record<string, string>
}

export interface Suggestion { id: number; block: number; before: string; after: string; reason: string; type: string }

export interface OutputOptions {
  layout: 'body' | 'redhead'
  org_mark: string
  doc_no: string
  signer: string
  seal: boolean
  fonts: 'gb2312' | 'system'
  page_number: boolean
}

export const ROLE_LABEL: Record<Role, string> = {
  mark: '份号 / 密级 / 紧急程度', org_mark: '发文机关标志', doc_no: '发文字号', signer: '签发人',
  title: '标题', recipient: '主送机关', body: '正文', h1: '一级标题（一、）', h2: '二级标题（（一））',
  h3: '三级标题（1.）', h4: '四级标题（（1））', attachment: '附件说明', signature: '发文机关署名',
  date: '成文日期', note: '附注', attach_head: '附件标识', attach_title: '附件标题', cc: '抄送机关',
  imprint: '印发机关和日期', table: '表格',
}

export const ROLE_SHORT: Record<Role, string> = {
  mark: '密级等', org_mark: '机关标志', doc_no: '发文字号', signer: '签发人', title: '标题', recipient: '主送',
  body: '正文', h1: '一级标题', h2: '二级标题', h3: '三级标题', h4: '四级标题', attachment: '附件说明',
  signature: '署名', date: '成文日期', note: '附注', attach_head: '附件标识', attach_title: '附件标题',
  cc: '抄送', imprint: '印发', table: '表格',
}

export const ROLE_GROUPS: { label: string; roles: Role[] }[] = [
  { label: '版头', roles: ['mark', 'org_mark', 'doc_no', 'signer'] },
  { label: '主体', roles: ['title', 'recipient', 'body', 'h1', 'h2', 'h3', 'h4', 'attachment'] },
  { label: '落款', roles: ['signature', 'date', 'note'] },
  { label: '附件与版记', roles: ['attach_head', 'attach_title', 'cc', 'imprint'] },
]

/** 角色色板（克制的低饱和色，只用于左侧要素标签） */
export const ROLE_TONE: Record<Role, string> = {
  mark: 'red', org_mark: 'red', doc_no: 'red', signer: 'red', title: 'purple', recipient: 'cyan',
  body: 'default', h1: 'blue', h2: 'geekblue', h3: 'geekblue', h4: 'geekblue', attachment: 'gold',
  signature: 'green', date: 'green', note: 'green', attach_head: 'orange', attach_title: 'orange',
  cc: 'default', imprint: 'default', table: 'magenta',
}

export const HEAD_ROLES: Role[] = ['mark', 'org_mark', 'doc_no', 'signer']
export const BODY_ROLES: Role[] = ['body', 'h1', 'h2', 'h3', 'h4']

// ---------------------------------------------------------------- 版式常数（GB/T 9704—2012）
export const PAGE = { w: 210, h: 297, top: 37, bottom: 35, left: 28, right: 26 }
export const CONTENT_W = 156
export const CONTENT_H = 225
export const LINES = 22
export const CHARS = 28
export const PITCH = CONTENT_H / LINES // 每行 10.23mm
export const CH = CONTENT_W / CHARS // 每字 5.57mm
export const PT = 25.4 / 72 // 1pt = 0.3528mm

/** 按字计宽：汉字与全角符号 1 字，半角 0.5 字 */
export function charW(c: string): number {
  const code = c.charCodeAt(0)
  return code < 0x2e80 && !'—…“”‘’'.includes(c) ? 0.5 : 1
}
export function textW(s: string): number {
  let w = 0
  for (const c of s) w += charW(c)
  return w
}

/** 标题回行（同后端 split_title）：引号 / 书名号 / 括号之后，「的」「关于」「暨」之前断行 */
export function splitTitle(t: string, cap = 20): string[] {
  if (textW(t) <= cap) return [t]
  let best: string[] | null = null
  let bestScore = Infinity
  const chars = [...t]
  for (let i = 2; i < chars.length - 1; i++) {
    const a = chars.slice(0, i).join('')
    const b = chars.slice(i).join('')
    if (!('”》）、'.includes(a[a.length - 1]) || /^(的|关于|暨|和|及)/.test(b))) continue
    const wa = textW(a)
    const wb = textW(b)
    if (wa > cap) continue
    let cand: string[]
    let score: number
    if (wb > cap) {
      const rest = splitTitle(b, cap)
      if (rest.length === 1) continue
      cand = [a, ...rest]
      score = Math.abs(wa - textW(rest[0])) + 5
    } else {
      cand = [a, b]
      score = Math.abs(wa - wb) + (wa >= wb ? 0 : 1.5)
    }
    if (score < bestScore) { best = cand; bestScore = score }
  }
  return best ?? [t]
}

/** 落款（同后端 _render_sign）：返回署名各行与成文日期的右空字数 */
export function signLayout(sigs: string[], date: string, seal: boolean): { sig: number[]; date: number; blank: number } {
  const wd = date ? textW(date) : 0
  const ws = Math.max(0, ...sigs.map(textW))
  let base: number
  let dateR: number
  if (seal) {
    dateR = 4
    base = Math.max(0, date ? 4 + (wd - ws) / 2 : 2)
  } else if (date && ws - wd >= 2) {
    base = 2; dateR = ws - wd
  } else if (date) {
    base = wd - ws + 4; dateR = 2
  } else {
    base = 2; dateR = 2
  }
  return { sig: sigs.map((s) => base + (ws - textW(s))), date: dateR, blank: seal ? 2 : 1 }
}

export function fitOrgSize(text: string): number {
  const w = Math.max(1, textW(text))
  return Math.max(22, Math.min(48, Math.round(((CONTENT_W / PT) / w) * 0.92 * 2) / 2))
}

// ---------------------------------------------------------------- 文本对比（逐字 LCS）
export type DiffOp = ['=' | '-' | '+', string]

export function diffChars(a: string, b: string): DiffOp[] | null {
  const A = [...a]
  const B = [...b]
  const n = A.length
  const m = B.length
  if (n * m > 1_500_000) return null
  // 去掉公共前后缀，缩小 DP 规模
  let p = 0
  while (p < n && p < m && A[p] === B[p]) p++
  let s = 0
  while (s < n - p && s < m - p && A[n - 1 - s] === B[m - 1 - s]) s++
  const a2 = A.slice(p, n - s)
  const b2 = B.slice(p, m - s)
  const N = a2.length
  const M = b2.length
  const dp: Uint16Array[] = Array.from({ length: N + 1 }, () => new Uint16Array(M + 1))
  for (let i = N - 1; i >= 0; i--) {
    for (let j = M - 1; j >= 0; j--) {
      dp[i][j] = a2[i] === b2[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const ops: DiffOp[] = []
  const push = (op: DiffOp[0], c: string) => {
    const last = ops[ops.length - 1]
    if (last && last[0] === op) last[1] += c
    else ops.push([op, c])
  }
  if (p) push('=', A.slice(0, p).join(''))
  let i = 0
  let j = 0
  while (i < N && j < M) {
    if (a2[i] === b2[j]) { push('=', a2[i]); i++; j++ } else if (dp[i + 1][j] >= dp[i][j + 1]) { push('-', a2[i]); i++ } else { push('+', b2[j]); j++ }
  }
  while (i < N) push('-', a2[i++])
  while (j < M) push('+', b2[j++])
  if (s) push('=', A.slice(n - s).join(''))
  return ops
}

/** 示例素材：故意不规范的通知（演示数据，均为虚构） */
export const SAMPLE_TEXT = `关 于 开 展 2026年度 廉洁文化建设"进机关"活动的通知.
各派驻纪检监察组,委机关各部门:
为深入贯彻落实中央八项规定精神,推动廉洁文化建设走深走实,经研究,现将有关事项通知如下:
一.总体要求
坚持以习近平新时代中国特色社会主义思想为指导,把廉洁文化建设融入日常监督......
二.主要任务
(一)、开展廉洁教育。各单位要组织党员干部集中学习《中国共产党纪律处分条例》,截止2026年12月31日前完成全员轮训。
(二)、建立工作台账。对群众反应的问题线索逐件登记,必需及时处置。
1、逐项登记活动开展情况
2、每月汇总报送进展
三.工作要求
各单位于2026年12月-2027年1月报送《工作总结》、《问题清单》。
附件:1、活动安排表。
2、工作台账样表
中共测试市纪律检查委员会
二〇二六年十一月二十七日
(此件发至县处级)
抄送:市委办公室,市政府办公室
中共测试市纪委办公室        2026年11月27日印发`
