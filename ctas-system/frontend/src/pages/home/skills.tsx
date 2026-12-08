import { ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { Button, Space, Tooltip, message } from 'antd'
import {
  ApartmentOutlined, AudioOutlined, AuditOutlined, BankOutlined, BarChartOutlined, BookOutlined, BulbOutlined,
  CalculatorOutlined, CheckSquareOutlined, CodeOutlined, CommentOutlined, ContainerOutlined, CopyOutlined, DiffOutlined, EditOutlined,
  ExperimentOutlined, FileSearchOutlined, FileTextOutlined, FilePptOutlined, FileExcelOutlined, FlagOutlined, FormOutlined,
  FunctionOutlined, GlobalOutlined, HighlightOutlined, LayoutOutlined, MessageOutlined, NotificationOutlined,
  ProfileOutlined, QuestionCircleOutlined, ReadOutlined, RocketOutlined, SafetyCertificateOutlined, ScanOutlined,
  ScheduleOutlined, SmileOutlined, SolutionOutlined, SoundOutlined, TeamOutlined,
  TranslationOutlined, TrophyOutlined, AlertOutlined, DownloadOutlined,
} from '@ant-design/icons'
import type { EChartsInstance } from '../../vendor/echarts.esm.js'
import type { NexentAgent } from '../../api/nexent'
import Markdown from '../../components/nexent/Markdown'
import '../boards/boards.css'

/**
 * 首页对话框的「技能」：原智能体广场的 41 个办公与纪检业务小工具。
 * 每个技能 = 一段提示词模板 + 优先使用的本部门智能体 + 结果视图（导图 / 逐页预览 / 修订 / 普通文本）。
 */

export type View = 'md' | 'mindmap' | 'slides' | 'revise'

export interface PlazaAgent {
  key: string
  name: string
  cat: string
  icon: ReactNode
  desc: string
  /** 优先使用的智能体（按顺序取本部门租户里第一个可用的） */
  prefer: string[]
  /** 按名称片段匹配运维另装的智能体（如 office_slides 直接生成 PPT 文件）：装了就优先用它，没装再按 prefer */
  match?: string[]
  view?: View
  placeholder: string
  option?: { label: string; values: string[] }
  build: (text: string, opt: string) => string
  /** 有现成专页的能力：卡片上给出入口（按模块权限显示） */
  link?: { path: string; label: string; mod: string }
  sample?: string
}

const NO_FAKE = '只依据给出的材料，不得编造人名、数字、文号和事实，缺少的信息用【待补充】标出。'
const ONLY_TEXT = '只输出结果正文，不要解释过程，不要用代码块包裹。'
/** 今天的日期（模型不知道今天是哪天，排期类任务要告诉它） */
const today = () => { const d = new Date(); return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日（星期${'日一二三四五六'[d.getDay()]}）` }

const W = ['ctas_writer', 'ctas_doc_assistant']
const D = ['ctas_doc_assistant', 'ctas_writer']
const A = ['ctas_analyst', 'ctas_data_assistant', 'ctas_doc_assistant']
const L = ['ctas_law_qa', 'ctas_analyst']
/** 通用办公（翻译、公式、表格、待办、小工具……）：不带工具的办公助手，响应快 */
const O = ['ctas_office', 'ctas_writer']
/** 宣教文稿：带法规库、引用条款逐条核对原文的宣教写作助手 */
const E = ['ctas_edu_writer', 'ctas_doc_assistant', 'ctas_writer']

export const AGENTS: PlazaAgent[] = [
  // ---------------- 公文写作 ----------------
  { key: 'gw_draft', name: '公文起草', cat: '公文写作', icon: <FormOutlined />, prefer: W, desc: '按文种和要点起草通知、请示、报告、函、通报等公文初稿',
    option: { label: '文种', values: ['通知', '请示', '报告', '函', '通报', '意见', '方案'] }, placeholder: '写明发文事由、主送单位、主要内容和要求……',
    link: { path: '/documents', label: '公文起草专页', mod: 'documents' },
    build: (t, o) => `请按党政机关公文格式起草一份「${o || '通知'}」：标题、主送机关、正文（层次序数用 一、（一）1.（1））、落款和成文日期。${NO_FAKE}\n\n要点：\n${t}` },
  { key: 'gw_polish', name: '公文润色', cat: '公文写作', icon: <HighlightOutlined />, prefer: W, desc: '把口语化、松散的文字改成规范的机关公文表述',
    placeholder: '粘贴需要润色的段落或全文……', option: { label: '力度', values: ['轻度润色', '规范改写', '压缩精简'] },
    build: (t, o) => `请对下面的文字做「${o || '规范改写'}」：用词准确规范、句式简洁有力，符合纪检监察机关公文风格，保持原意和事实不变。${NO_FAKE}${ONLY_TEXT}\n\n${t}` },
  { key: 'gw_layout', name: '公文排版', cat: '公文写作', icon: <LayoutOutlined />, prefer: W, desc: '按 GB/T 9704 梳理公文结构：标题、主送、层次序数、附件说明、落款',
    placeholder: '粘贴格式混乱的公文全文……', link: { path: '/verify', label: 'Word 版式校验', mod: 'verify' },
    build: (t) => `请按 GB/T 9704《党政机关公文格式》整理下面公文的结构：标题居中、主送机关顶格、正文层次序数依次用「一、」「（一）」「1.」「（1）」，附件说明、发文机关署名、成文日期位置规范。只调整结构和序号，不改实质内容，最后列出你调整了哪些地方。\n\n${t}` },
  { key: 'de_ai', name: '去AI味', cat: '公文写作', icon: <SmileOutlined />, prefer: W, desc: '去掉套话、排比堆砌和「首先其次最后」式的机器腔，读起来像人写的',
    placeholder: '粘贴大模型生成、读起来很「AI」的文字……',
    build: (t) => `下面这段文字是大模型生成的，读起来有明显的「AI味」（空泛套话、过度排比、机械的首先/其次/最后、总结式结尾、过多的形容词）。请改写成经验丰富的机关干部亲手写的风格：具体、平实、有信息量，删掉空话。保持事实不变。${ONLY_TEXT}\n\n${t}` },
  { key: 'minutes', name: '会议纪要', cat: '公文写作', icon: <TeamOutlined />, prefer: ['ctas_writer', 'ctas_asr_assistant', 'ctas_doc_assistant'], desc: '把会议记录、录音转写整理成规范的会议纪要',
    placeholder: '粘贴会议记录或录音转写文字……', link: { path: '/transcripts', label: '录音转写', mod: 'transcripts' },
    build: (t) => `请把下面的会议记录整理成会议纪要：会议基本情况（时间、地点、主持、参会，材料没有的标【待补充】）、会议议定事项（逐条，写明责任单位和时限）、有关要求。区分「会议认为」「会议指出」「会议要求」。${NO_FAKE}\n\n${t}` },
  { key: 'speech', name: '讲话稿', cat: '公文写作', icon: <SoundOutlined />, prefer: W, desc: '根据会议主题和要点起草领导讲话稿',
    option: { label: '场合', values: ['工作部署会', '警示教育大会', '专题民主生活会', '集体廉政谈话', '座谈会'] }, placeholder: '会议主题、讲话要点、需要强调的工作……',
    build: (t, o) => `请为「${o || '工作部署会'}」起草一篇领导讲话稿，结构清晰（一般为三部分），语言庄重有力、有针对性，避免空话套话。${NO_FAKE}\n\n要点：\n${t}` },
  { key: 'work_summary', name: '工作总结', cat: '公文写作', icon: <ProfileOutlined />, prefer: W, desc: '把零散的工作记录整理成总结 / 汇报：成效、问题、下步打算',
    option: { label: '类型', values: ['年度总结', '季度汇报', '专项工作总结', '述职述廉报告'] }, placeholder: '粘贴工作记录、数据、亮点……',
    build: (t, o) => `请根据下面的材料写一份「${o || '专项工作总结'}」：主要做法和成效（用材料里的数据）、存在的问题和不足、下一步工作打算。${NO_FAKE}\n\n${t}` },
  { key: 'research', name: '调研报告', cat: '公文写作', icon: <FileSearchOutlined />, prefer: W, desc: '依据调研记录形成调研报告：基本情况、问题、原因、对策',
    placeholder: '粘贴调研记录、座谈情况、数据……',
    build: (t) => `请依据下面的调研材料写一篇调研报告：基本情况、发现的主要问题（逐条，带事例）、原因分析、对策建议。${NO_FAKE}\n\n${t}` },
  { key: 'notice', name: '情况通报', cat: '公文写作', icon: <NotificationOutlined />, prefer: W, desc: '典型问题通报、违纪问题通报的初稿',
    placeholder: '写明问题事实、处理结果、通报范围……', link: { path: '/conduct/writer', label: '党风通报生成', mod: 'conduct' },
    build: (t) => `请起草一份典型问题通报：通报事实（人员身份、问题经过、处理结果）、性质分析、工作要求（举一反三、以案促改）。人名按「某某」处理。${NO_FAKE}\n\n${t}` },

  // ---------------- 文档处理 ----------------
  { key: 'doc_summary', name: '文件摘要', cat: '文档处理', icon: <FileTextOutlined />, prefer: D, desc: '长文件一键摘要：核心内容、关键数据、要求与时限',
    option: { label: '长度', values: ['一句话', '300 字', '要点清单', '分章节摘要'] }, placeholder: '粘贴或导入 Word / PDF 全文……',
    build: (t, o) => `请为下面的文件写「${o || '300 字'}」摘要：核心内容、关键数据、对我们的工作要求和时限。只依据原文。\n\n${t}` },
  { key: 'doc_assistant', name: '文档助理', cat: '文档处理', icon: <ReadOutlined />, prefer: D, desc: '针对导入的文件提问：找条款、找数据、解释含义',
    option: { label: '问题', values: ['这份文件对纪检监察工作有哪些要求？', '列出文件中所有的时间节点和责任单位', '文件中有哪些数字指标？', '这份文件和以前相比有什么新变化？'] },
    placeholder: '导入文件，在上方选一个问题或在材料末尾写出你的问题……',
    build: (t, o) => `请阅读下面的文件并回答问题，引用原文句子作依据，原文没有的就说没有。\n问题：${o}\n\n文件：\n${t}` },
  { key: 'revise', name: 'Word 修订模式', cat: '文档处理', icon: <DiffOutlined />, prefer: W, view: 'revise', desc: '智能体修改后以修订模式呈现：删除划线、新增标色，逐处接受或拒绝',
    option: { label: '修改要求', values: ['修改错别字和病句', '规范公文表述', '压缩到原来的一半', '统一术语和数字写法'] }, placeholder: '粘贴需要修改的全文……',
    build: (t, o) => `请按要求修改下面的文字：${o || '修改错别字和病句'}。尽量保留原有段落和句子，只改需要改的地方。只输出修改后的全文，不要任何解释、标题或代码块。\n\n${t}` },
  { key: 'mindmap', name: '思维导图', cat: '文档处理', icon: <ApartmentOutlined />, prefer: D, view: 'mindmap', desc: '把文件或主题梳理成层级大纲，自动画成思维导图',
    placeholder: '粘贴文件，或只写一个主题（如：新修订纪律处分条例的主要变化）……',
    build: (t) => `请把下面的内容梳理成思维导图大纲：用 Markdown，第一行「# 中心主题」，下面用「## 」表示一级分支、「- 」列表（缩进两个空格表示下级）表示更细的要点，层级不超过 4 层，一级分支 4–7 个，每个分支下不超过 6 个要点，每个节点不超过 20 字，不要加引用标注。只输出大纲。\n\n${t}` },
  { key: 'ppt', name: 'PPT 生成', cat: '文档处理', icon: <FilePptOutlined />, prefer: O, match: ['ppt', 'slide'], view: 'slides', desc: '按材料生成汇报 PPT 的逐页大纲，预览后可导出',
    option: { label: '页数', values: ['8 页左右', '12 页左右', '5 页以内'] }, placeholder: '汇报主题和材料……',
    build: (t, o) => `请把下面的材料做成汇报 PPT，${o || '8 页左右'}。用 Markdown 输出：每页以「## 第N页 标题」开头，下面 3-5 条「- 」要点（每条不超过 30 字），可在页末用「> 」写一句讲稿提示。第一页是封面，最后一页是总结。${NO_FAKE}\n\n${t}` },
  { key: 'keypoints', name: '要点与待办提取', cat: '文档处理', icon: <CheckSquareOutlined />, prefer: D, desc: '从文件中提取工作要点、任务分工和时间节点，生成待办清单',
    placeholder: '粘贴文件或会议纪要……',
    build: (t) => `请从下面的文件中提取：1. 工作要点；2. 待办任务表（任务 | 责任单位/人 | 完成时限 | 原文依据）用 Markdown 表格。只依据原文。\n\n${t}` },
  { key: 'translate', name: '翻译', cat: '文档处理', icon: <TranslationOutlined />, prefer: O, desc: '中英互译，保留专有名词的规范译法',
    option: { label: '方向', values: ['自动（中文译英文，外文译中文）', '译成英文', '译成中文'] }, placeholder: '粘贴需要翻译的文字……',
    build: (t, o) => `请把下面的文字${!o || o.startsWith('自动') ? '翻译：原文是中文就译成英文，是外文就译成中文' : o}，党和国家机构、法规名称使用规范译法。${ONLY_TEXT}\n\n${t}` },
  { key: 'proofread', name: '错别字校对', cat: '文档处理', icon: <AuditOutlined />, prefer: W, desc: '找出错别字、标点、数字和政治性表述问题',
    placeholder: '粘贴需要校对的文字……', link: { path: '/verify', label: '公文校对专页', mod: 'verify' },
    build: (t) => `请校对下面的文字，用 Markdown 表格列出问题：原文 | 建议改为 | 问题类型（错别字 / 标点 / 数字 / 表述不规范 / 政治性表述）。没有问题就说明。\n\n${t}` },

  // ---------------- 数据表格 ----------------
  { key: 'excel', name: 'Excel 表格处理', cat: '数据表格', icon: <FileExcelOutlined />, prefer: O,
    desc: '导入 Excel / CSV：汇总统计、清洗、查重、分组透视，结果以表格给出',
    option: { label: '操作', values: ['汇总统计', '数据清洗（空值、格式不一致）', '查找重复记录', '按类别分组透视', '找出异常值'] }, placeholder: '导入 Excel / CSV，或粘贴表格数据（制表符分隔）……',
    build: (t, o) => `下面是一张表格（制表符分隔，第一行为表头）。请完成「${o || '汇总统计'}」，结果用 Markdown 表格给出，并说明你的处理规则。不要编造表里没有的数据。\n\n${t}` },
  { key: 'formula', name: 'Excel 公式助手', cat: '数据表格', icon: <FunctionOutlined />, prefer: O, desc: '用大白话描述需求，生成 Excel / WPS 公式并解释',
    placeholder: '例如：A 列是身份证号，B 列要算出年龄；C 列金额大于 5 万的标红……',
    build: (t) => `请根据需求给出 Excel / WPS 表格公式（如需条件格式、数据透视也说明操作步骤），逐个解释公式含义，并给出一个示例。\n\n需求：${t}` },
  { key: 'data_report', name: '数据分析报告', cat: '数据表格', icon: <BarChartOutlined />, prefer: O, desc: '根据统计数据写分析报告：趋势、结构、对比、问题和建议',
    placeholder: '粘贴统计数据或表格……', link: { path: '/case-ledger', label: '办案台账统计', mod: 'case-ledger' },
    build: (t) => `请根据下面的统计数据写一份数据分析报告：总体情况、结构分析、同比环比或对比、发现的问题、建议。数字只用材料里的，计算要写出过程。\n\n${t}` },
  { key: 'chart', name: '图表建议', cat: '数据表格', icon: <CalculatorOutlined />, prefer: O, desc: '根据数据和汇报对象推荐图表类型，给出作图数据',
    placeholder: '粘贴要展示的数据，说明给谁看……',
    build: (t) => `请为下面的数据推荐 2-3 种最合适的图表（说明理由），并给出每种图表可直接粘贴进 Excel 作图的数据表（Markdown 表格）。\n\n${t}` },
  { key: 'bank', name: '银行流水分析', cat: '数据表格', icon: <BankOutlined />, prefer: ['casekit_skillpack', 'ctas_data_assistant', 'ctas_analyst'], desc: '资金流水的大额、频繁、整进整出、关联交易分析',
    placeholder: '粘贴流水摘要或说明分析重点……', link: { path: '/bank', label: '银行流水专页', mod: 'bank' },
    build: (t) => `请分析下面的资金流水，找出大额交易、频繁往来、整进整出、与特定关系人的往来，列出需要进一步核查的交易。不要编造流水里没有的交易。\n\n${t}` },

  // ---------------- 纪检业务 ----------------
  { key: 'lianzhi', name: '廉知AI', cat: '纪检业务', icon: <SafetyCertificateOutlined />, prefer: L, desc: '党纪法规知识问答，回答附条款出处',
    placeholder: '例如：收受管理服务对象的购物卡，适用纪律处分条例哪一条？', link: { path: '/qa', label: '智慧问答专页', mod: 'qa' },
    option: { label: '示例', values: ['违规收受礼品礼金怎么处分？', '谈话函询的适用情形有哪些？', '留置期限最长多久？', '什么情况下可以免予处分？'] },
    build: (t, o) => `${(t || o).trim()}\n\n（请依据现行有效的党内法规和国家法律回答，写明法规名称和条款号；不确定的说明需要核实。）` },
  { key: 'law_read', name: '法规解读', cat: '纪检业务', icon: <BookOutlined />, prefer: L, desc: '逐条解读法规条款：适用情形、认定要点、易混淆情形',
    placeholder: '粘贴条款原文或写出条款名称……', link: { path: '/regulations', label: '法规库', mod: 'regulations' },
    build: (t) => `请解读下面的条款：条文含义、适用情形、认定要点、与相近条款的区别、典型例子。只解读，不扩大或缩小条文含义。\n\n${t}` },
  { key: 'clue', name: '线索初筛', cat: '纪检业务', icon: <BulbOutlined />, prefer: A, desc: '问题线索的要素梳理、可查性与处置方式建议',
    placeholder: '粘贴问题线索……', link: { path: '/clue', label: '线索研判专页', mod: 'clue' },
    build: (t) => `请对下面的问题线索做初筛：被反映人和主要问题、可查性、建议处置方式（谈话函询 / 初步核实 / 暂存待查 / 予以了结）及理由。${NO_FAKE}\n\n${t}` },
  { key: 'extract', name: '案件要素抽取', cat: '纪检业务', icon: <ContainerOutlined />, prefer: ['ctas_extract', 'ctas_analyst'], desc: '从案件材料中抽取当事人、时间、金额、行为、证据等要素',
    placeholder: '粘贴案件材料……',
    build: (t) => `请从下面的案件材料中抽取要素，用 Markdown 表格输出：要素 | 内容 | 原文出处。要素包括：当事人及身份、时间、地点、行为、金额、证据、情节（从重/从轻）。\n\n${t}` },
  { key: 'talk', name: '谈话提纲', cat: '纪检业务', icon: <CommentOutlined />, prefer: A, desc: '根据问题线索生成谈话提纲：问题清单、追问方向、注意事项',
    option: { label: '谈话类型', values: ['谈话函询', '初核谈话', '审查调查谈话', '提醒谈话', '巡察个别谈话'] }, placeholder: '粘贴问题线索或谈话对象情况……',
    link: { path: '/inspection/talk', label: '巡察谈话辅助', mod: 'inspection' },
    build: (t, o) => `请为「${o || '谈话函询'}」拟写谈话提纲：开场说明、按问题列出的提问清单（每个问题附追问方向）、需要核实的证据、谈话纪律和安全注意事项。${NO_FAKE}\n\n${t}` },
  { key: 'basis', name: '处分依据查找', cat: '纪检业务', icon: <SolutionOutlined />, prefer: L, desc: '描述违纪违法行为，查找对应的党纪处分、政务处分条款',
    placeholder: '描述违纪违法事实……', link: { path: '/case-mgmt/law', label: '法规比对专页', mod: 'case-mgmt' },
    build: (t) => `请根据下面的事实，列出可能适用的条款：《中国共产党纪律处分条例》《公职人员政务处分法》及其他相关规定，写明条款号、原文要点、适用理由和需要进一步查明的情节。定性须由审理部门把关。\n\n${t}` },
  { key: 'four_winds', name: '四风问题识别', cat: '纪检业务', icon: <FlagOutlined />, prefer: A, desc: '识别材料中的享乐主义、奢靡之风、形式主义、官僚主义问题',
    placeholder: '粘贴检查记录、举报材料、报账单据说明……', link: { path: '/conduct', label: '智慧党风', mod: 'conduct' },
    build: (t) => `请识别下面材料中可能存在的「四风」问题，逐条列出：问题表现 | 问题类别 | 原文依据 | 建议核查方向。${NO_FAKE}\n\n${t}` },
  { key: 'petition_reply', name: '信访答复意见', cat: '纪检业务', icon: <MessageOutlined />, prefer: W, desc: '实名举报的受理告知、办理结果反馈、答复意见书初稿',
    option: { label: '类型', values: ['受理告知', '办理结果反馈', '不予受理告知'] }, placeholder: '写明举报事项、办理情况、结论……',
    link: { path: '/petition', label: '智慧信访', mod: 'petition' },
    build: (t, o) => `请起草一份「${o || '办理结果反馈'}」，用语规范、客观中立，不泄露举报人信息和核查过程中的秘密。${NO_FAKE}\n\n${t}` },
  { key: 'disposal', name: '处置建议书', cat: '纪检业务', icon: <AlertOutlined />, prefer: W, desc: '初核情况报告、处置意见的初稿',
    placeholder: '粘贴初核查明的事实……',
    build: (t) => `请根据下面的初核情况起草处置建议：反映的问题、核查查明的事实（逐项，写明证据）、被核查人态度、处置意见及依据。定性和处分意见只作建议。${NO_FAKE}\n\n${t}` },

  // ---------------- 学习宣教 ----------------
  { key: 'lesson', name: '廉政党课稿', cat: '学习宣教', icon: <TrophyOutlined />, prefer: E, desc: '围绕主题生成廉政党课讲稿，结合法规和案例',
    placeholder: '党课主题、对象、时长、想用的案例……',
    build: (t) => `请撰写一篇廉政党课讲稿：主题鲜明，结合党纪法规条文和典型案例（案例用材料里的，没有的写【待补充案例】），有针对性和感染力。\n\n${t}` },
  { key: 'warning', name: '警示教育材料', cat: '学习宣教', icon: <ExperimentOutlined />, prefer: E, desc: '典型案例剖析：基本案情、违纪违法事实、原因分析、警示启示',
    placeholder: '粘贴案例材料……',
    build: (t) => `请把下面的案例写成警示教育材料：基本情况、主要违纪违法事实、蜕变原因剖析、警示与启示。人名按「某某」处理。${NO_FAKE}\n\n${t}` },
  { key: 'quiz', name: '党规知识测验', cat: '学习宣教', icon: <QuestionCircleOutlined />, prefer: L, desc: '按法规出单选、多选、判断题，附答案和条款出处',
    option: { label: '题量', values: ['10 题', '20 题', '5 题'] }, placeholder: '写出法规名称或粘贴条文……',
    build: (t, o) => `请依据下面的法规出 ${o || '10 题'} 测验题（单选、多选、判断搭配），每题附正确答案和条款出处。只依据给出的条文或你确定现行有效的条款。\n\n${t}` },
  { key: 'policy', name: '政策解读', cat: '学习宣教', icon: <GlobalOutlined />, prefer: E, desc: '新政策、新规定的通俗解读：变化点、对工作的影响',
    placeholder: '粘贴政策文件……',
    build: (t) => `请解读下面的政策文件：出台背景、主要内容、与以往相比的变化、对纪检监察工作的影响和落实建议。只依据原文。\n\n${t}` },

  // ---------------- 效率工具 ----------------
  { key: 'prompt', name: 'AI 提示词优化', cat: '效率工具', icon: <RocketOutlined />, prefer: O, desc: '把一句话需求改写成结构清晰、效果更好的提示词',
    placeholder: '例如：帮我写个总结……',
    build: (t) => `请把下面的需求改写成一个高质量的大模型提示词：角色、任务、背景材料、输出格式、约束（不编造、标注出处等），并说明你为什么这样写。\n\n需求：${t}` },
  { key: 'tool_dev', name: '小工具开发', cat: '效率工具', icon: <CodeOutlined />, prefer: O, desc: '描述想要的小工具，生成可直接运行的单文件网页或 Python 脚本',
    option: { label: '形式', values: ['单文件网页（HTML）', 'Python 脚本', 'Excel VBA 宏', 'WPS JS 宏'] }, placeholder: '例如：批量把一个文件夹里的 Word 转成 PDF；身份证号批量校验……',
    build: (t, o) => `请开发一个小工具，形式：${o || '单文件网页（HTML）'}。要求：离线可用、不连接外网、不上传数据，代码完整可直接运行；完整代码放在回答里的一个代码块中（网页写成单个 HTML 文件，样式和脚本内联），代码力求精简（不超过 300 行），网页里不要使用 <code> 标签；代码块后附使用说明。\n\n需求：${t}` },
  { key: 'regex', name: '批量文本处理', cat: '效率工具', icon: <EditOutlined />, prefer: O, desc: '批量替换、格式统一、提取手机号身份证号、去空行等',
    option: { label: '操作', values: ['统一日期和数字写法', '提取所有人名和单位', '去掉多余空格空行', '全角半角统一'] }, placeholder: '粘贴需要处理的文字……',
    build: (t, o) => `请对下面的文字做「${o || '统一日期和数字写法'}」，${ONLY_TEXT}\n\n${t}` },
  { key: 'todo', name: '日程与待办整理', cat: '效率工具', icon: <ScheduleOutlined />, prefer: O, desc: '把零散的事项整理成按优先级、时间排列的待办清单',
    placeholder: '把这周要办的事一股脑写下来……',
    build: (t) => `今天是${today()}。请把下面的事项整理成待办清单：按紧急重要程度分组，每项写明截止日期（「周五」「月底」等按今天换算成具体日期，没有的标【待定】）和下一步动作，用 Markdown 复选框格式。\n\n${t}` },
  { key: 'ocr', name: '图片文字识别', cat: '效率工具', icon: <ScanOutlined />, prefer: ['ctas_ocr_assistant', 'ctas_doc_assistant'], desc: '导入图片或扫描件识别文字，再整理成规范文本',
    placeholder: '导入图片（会先在本机识别文字）……', link: { path: '/ocr', label: '图文识别专页', mod: 'ocr' },
    build: (t) => `下面是图片识别出的文字，可能有识别错误和断行。请整理成通顺规范的文本，明显的识别错误直接改正，不确定的用【？】标出。\n\n${t}` },
  { key: 'asr', name: '录音整理', cat: '效率工具', icon: <AudioOutlined />, prefer: ['ctas_asr_assistant', 'ctas_writer'], desc: '把录音转写稿整理成书面文字：去口头语、分段、标发言人',
    placeholder: '粘贴录音转写文字……', link: { path: '/transcripts', label: '语音识别专页', mod: 'transcripts' },
    build: (t) => `请把下面的录音转写稿整理成书面文字：去掉口头语和重复，按发言人分段，保留原意，听不清的地方用【听不清】标出。\n\n${t}` },
]

export const CATS = ['常用', '全部', '公文写作', '文档处理', '数据表格', '纪检业务', '学习宣教', '效率工具']
export const CAT_COLOR: Record<string, string> = {
  公文写作: '#1d4ed8', 文档处理: '#0f766e', 数据表格: '#15803d', 纪检业务: '#b91c1c', 学习宣教: '#a16207', 效率工具: '#7c3aed',
}
export const FALLBACK = ['ctas_office', 'ctas_doc_assistant', 'ctas_writer', 'ctas_analyst']
// 带执行环境的智能体（数据分析、文档助手等）会把成果写成 Nexent 工作区文件、只回一个 s3:// 链接，平台取不到：要求结果写在回答里
export const INLINE = '\n\n（请把完整结果直接写在回答正文里，不要只生成文件或只给出文件链接。）'

/** 回答里最长的代码块，供「保存为文件」：返回扩展名和内容 */
const CODE_EXT: Record<string, string> = { html: 'html', htm: 'html', python: 'py', py: 'py', javascript: 'js', js: 'js',
  vba: 'bas', vb: 'bas', vbnet: 'bas', bas: 'bas', bash: 'sh', sh: 'sh', powershell: 'ps1', ps1: 'ps1', sql: 'sql', css: 'css', json: 'json' }
export function longestCode(md: string): { ext: string; code: string } | null {
  let best: { ext: string; code: string } | null = null
  for (const m of md.matchAll(/```([\w+-]*)[^\n]*\n([\s\S]*?)```/g)) {
    const code = m[2].replace(/\n$/, '')
    if (code.split('\n').length < 3 || (best && best.code.length >= code.length)) continue
    const lang = m[1].toLowerCase()
    best = { ext: CODE_EXT[lang] || (/^\s*<(!doctype|html)/i.test(code) ? 'html' : 'txt'), code }
  }
  return best
}

// ---------------- 结果视图：思维导图 ----------------

interface TNode { name: string; children: TNode[] }

/** 12px 字号下的大致文字宽度：汉字约 12.5px，半角约 7px */
const textW = (s: string) => [...s].reduce((w, ch) => w + (ch.charCodeAt(0) < 0x100 ? 7 : 12.5), 0)

function parseOutline(md: string): TNode {
  const root: TNode = { name: '', children: [] }
  const stack: { level: number; node: TNode }[] = [{ level: -1, node: root }]
  for (const raw of md.replace(/```[a-z]*\n?/g, '').split('\n')) {
    let level = -1
    let name = ''
    const h = /^(#{1,6})\s+(.+)$/.exec(raw.trim())
    const li = /^(\s*)(?:[-*+]|\d+[.)、])\s+(.+)$/.exec(raw)
    if (h) { level = h[1].length - 1; name = h[2] } else if (li) { level = 6 + Math.floor(li[1].replace(/\t/g, '  ').length / 2); name = li[2] }
    if (level < 0) continue
    name = name.replace(/\*\*|__|`/g, '').trim()
    if (!name) continue
    while (stack.length > 1 && stack[stack.length - 1].level >= level) stack.pop()
    const node = { name, children: [] }
    stack[stack.length - 1].node.children.push(node)
    stack.push({ level, node })
  }
  if (root.children.length === 1) return root.children[0]
  root.name = '思维导图'
  return root
}

export function MindMap({ md }: { md: string }) {
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<EChartsInstance | null>(null)
  const tree = useMemo(() => parseOutline(md), [md])
  // 叶子多时按叶子数加高画布（外框滚动），否则标签挤在一起；此时滚轮留给外框滚动，只允许拖动平移
  const leaves = useMemo(() => {
    const walk = (n: TNode, d: number): number => (!n.children.length || d >= 4 ? 1 : n.children.reduce((s, c) => s + walk(c, d + 1), 0))
    return walk(tree, 1)
  }, [tree])
  const tall = leaves > 20
  const height = Math.min(2400, Math.max(520, leaves * 24 + 40))
  // 左右留白按根节点、末级要点的文字宽度算（各有上限），放不下的截断加省略号，悬停看全文
  const maxLeafW = useMemo(() => {
    let m = 0
    const walk = (n: TNode, d: number) => { if (!n.children.length || d >= 4) m = Math.max(m, textW(n.name)); else n.children.forEach((c) => walk(c, d + 1)) }
    walk(tree, 1)
    return m
  }, [tree])
  const draw = () => {
    const w = box.current?.clientWidth || 900
    const left = Math.round(Math.max(110, Math.min(textW(tree.name) + 24, w * 0.26)))
    const right = Math.round(Math.max(140, Math.min(maxLeafW + 24, w * 0.4)))
    chart.current?.setOption({
      tooltip: { trigger: 'item', triggerOn: 'mousemove' },
      series: [{
        type: 'tree', data: [{ ...tree, label: { width: left - 16 } }], top: 20, left, bottom: 20, right, symbolSize: 9, roam: tall ? 'move' : true,
        initialTreeDepth: 3, expandAndCollapse: true, animationDuration: 300,
        itemStyle: { color: '#3b6fe0', borderColor: '#3b6fe0' }, lineStyle: { color: '#cbd5e1', width: 1.4, curveness: 0.5 },
        label: { position: 'left', verticalAlign: 'middle', align: 'right', fontSize: 12, color: '#0f172a', width: 180, overflow: 'truncate' },
        leaves: { label: { position: 'right', verticalAlign: 'middle', align: 'left', width: right - 16, overflow: 'truncate' } },
      }],
    }, true)
  }
  useEffect(() => {
    let off = false
    let ro: ResizeObserver | null = null
    import('../../vendor/echarts.esm.js').then((ec) => {
      if (off || !box.current) return
      chart.current = ec.init(box.current, null, { renderer: 'canvas' })
      ro = new ResizeObserver(() => chart.current?.resize())
      ro.observe(box.current)
      draw()
    })
    return () => { off = true; ro?.disconnect(); chart.current?.dispose(); chart.current = null }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(draw, [tree]) // eslint-disable-line react-hooks/exhaustive-deps
  const png = () => {
    const url = chart.current?.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#fff' })
    if (!url) return
    const a = document.createElement('a')
    a.href = url
    a.download = `${tree.name || '思维导图'}.png`
    a.click()
  }
  return (
    <div>
      <div className="pz-view-bar"><span className="cx-muted">{tall ? `共 ${leaves} 个末级要点，上下滚动查看；拖动平移` : '滚轮缩放、拖动平移'}，点击节点展开 / 收起</span>
        <Button size="small" icon={<DownloadOutlined />} onClick={png}>导出图片</Button></div>
      <div ref={box} className="pz-mindmap" style={{ height }} />
    </div>
  )
}

// ---------------- 结果视图：PPT 逐页预览 ----------------

function parseSlides(md: string) {
  const slides: { title: string; points: string[]; note: string }[] = []
  for (const line of md.replace(/```[a-z]*\n?/g, '').split('\n')) {
    const t = line.trim()
    const h = /^#{1,3}\s+(.+)$/.exec(t)
    if (h) { slides.push({ title: h[1].replace(/^第\s*\d+\s*页[:：\s]*/, '').replace(/\*\*/g, ''), points: [], note: '' }); continue }
    const cur = slides[slides.length - 1]
    if (!cur) continue
    const li = /^(?:[-*+]|\d+[.)、])\s+(.+)$/.exec(t)
    if (li) cur.points.push(li[1].replace(/\*\*/g, ''))
    else if (t.startsWith('>')) cur.note += t.replace(/^>\s*/, '')
  }
  return slides
}

export function Slides({ md }: { md: string }) {
  const slides = useMemo(() => parseSlides(md), [md])
  if (!slides.length) return <Markdown text={md} />
  const save = () => {
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `${slides[0].title || 'PPT大纲'}.md`
    a.click()
    URL.revokeObjectURL(a.href)
  }
  return (
    <div>
      <div className="pz-view-bar"><span className="cx-muted">共 {slides.length} 页（大纲预览；本部门装有 PPT 智能体时由它直接生成文件）</span>
        <Button size="small" icon={<DownloadOutlined />} onClick={save}>导出大纲</Button></div>
      <div className="pz-slides">
        {slides.map((s, i) => (
          <div key={i} className={`pz-slide ${i === 0 ? 'cover' : ''}`}>
            <div className="pz-slide-no">{i + 1}</div>
            <div className="pz-slide-t">{s.title}</div>
            <ul>{s.points.map((p, j) => <li key={j}>{p}</li>)}</ul>
            {s.note && <div className="pz-slide-n">讲稿：{s.note}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}

// ---------------- 结果视图：修订模式 ----------------

type Op = 0 | 1 | -1
/** LCS 对齐：返回编辑脚本（0 相同，-1 删除 a 的元素，1 插入 b 的元素） */
function lcsOps<T>(a: T[], b: T[]): Op[] | null {
  const n = a.length
  const m = b.length
  if ((n + 1) * (m + 1) > 4_000_000) return null
  const w = m + 1
  const dp = new Uint16Array((n + 1) * w)
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
    dp[i * w + j] = a[i] === b[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1])
  }
  const ops: Op[] = []
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) { ops.push(0); i++; j++ } else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) { ops.push(-1); i++ } else { ops.push(1); j++ }
  }
  while (i++ < n) ops.push(-1)
  while (j++ < m) ops.push(1)
  return ops
}

interface Piece { same?: string; del?: string; ins?: string }

function charDiff(a: string, b: string): Piece[] {
  const ops = lcsOps([...a], [...b])
  if (!ops) return [{ del: a, ins: b }]
  const ca = [...a]
  const cb = [...b]
  const out: Piece[] = []
  let i = 0
  let j = 0
  for (const op of ops) {
    const last = out[out.length - 1]
    if (op === 0) {
      if (last && last.same !== undefined) last.same += ca[i]; else out.push({ same: ca[i] })
      i++; j++
    } else {
      const cur = last && last.same === undefined ? last : (out.push({}), out[out.length - 1])
      if (op === -1) { cur.del = (cur.del || '') + ca[i]; i++ } else { cur.ins = (cur.ins || '') + cb[j]; j++ }
    }
  }
  return out
}

/** 先按段落对齐，变化的段落再逐字比对，长文也不卡。 */
function diffText(a: string, b: string): Piece[] {
  const pa = a.split('\n')
  const pb = b.split('\n')
  const ops = lcsOps(pa, pb) || [...pa.map(() => -1 as Op), ...pb.map(() => 1 as Op)]
  const out: Piece[] = []
  let i = 0
  let j = 0
  let da: string[] = []
  let db: string[] = []
  const flush = () => {
    if (da.length || db.length) out.push(...charDiff(da.join('\n'), db.join('\n')), { same: '\n' })
    da = []; db = []
  }
  for (const op of ops) {
    if (op === 0) { flush(); out.push({ same: pa[i] + '\n' }); i++; j++ } else if (op === -1) da.push(pa[i++]); else db.push(pb[j++])
  }
  flush()
  return out
}

export function Revise({ original, revised }: { original: string; revised: string }) {
  const pieces = useMemo(() => diffText(original.trim(), revised.replace(/^```[a-z]*\n?|```$/g, '').trim()), [original, revised])
  const [rejected, setRejected] = useState<Set<number>>(new Set())
  useEffect(() => setRejected(new Set()), [pieces])
  const changes = pieces.filter((p) => p.same === undefined).length
  const result = pieces.map((p, k) => (p.same !== undefined ? p.same : rejected.has(k) ? (p.del || '') : (p.ins || ''))).join('').trim()
  const toggle = (k: number) => setRejected((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n })
  return (
    <div>
      <div className="pz-view-bar">
        <span className="cx-muted">{changes} 处修订，已拒绝 {rejected.size} 处。点一处修订可在接受 / 拒绝之间切换。</span>
        <Space size={6}>
          <Button size="small" onClick={() => setRejected(new Set())}>全部接受</Button>
          <Button size="small" onClick={() => setRejected(new Set(pieces.map((p, k) => (p.same === undefined ? k : -1)).filter((k) => k >= 0)))}>全部拒绝</Button>
          <Button size="small" type="primary" icon={<CopyOutlined />} onClick={() => { navigator.clipboard?.writeText(result); message.success('已复制修订后的文字') }}>复制结果</Button>
        </Space>
      </div>
      <div className="pz-revise">
        {pieces.map((p, k) => (p.same !== undefined ? <span key={k}>{p.same}</span> : (
          <Tooltip key={k} title={rejected.has(k) ? '已拒绝（点击改为接受）' : '已接受（点击改为拒绝）'}>
            <span className={`pz-chg ${rejected.has(k) ? 'rej' : ''}`} onClick={() => toggle(k)}>
              {p.del && <del>{p.del}</del>}{p.ins && <ins>{p.ins}</ins>}
            </span>
          </Tooltip>
        )))}
      </div>
    </div>
  )
}


/** 选执行的智能体：先找运维另装的专门智能体（按名称片段），再按技能指定的顺序，最后用通用智能体 */
export function resolveAgent(avail: NexentAgent[], a: PlazaAgent | null): { name: string; label: string; exact: boolean } {
  const label = (n: string) => avail.find((x) => x.name === n)?.display_name || n
  if (a) {
    for (const k of a.match || []) {
      const f = avail.find((x) => `${x.name} ${x.display_name}`.toLowerCase().includes(k))
      if (f) return { name: f.name, label: f.display_name || f.name, exact: true }
    }
    for (const n of a.prefer) if (avail.some((x) => x.name === n)) return { name: n, label: label(n), exact: true }
  }
  const fb = FALLBACK.find((n) => avail.some((x) => x.name === n)) || avail[0]?.name || ''
  return { name: fb, label: label(fb), exact: !a }
}

export function saveFile(name: string, text: string, bom = false) {
  const blob = new Blob([bom ? '\ufeff' + text : text], { type: 'text/plain;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  URL.revokeObjectURL(a.href)
}

/** 一次回答的结果：按技能的视图呈现，附「查看原文 / 复制 / 保存代码」 */
export function SkillResult({ text, view, original, name, extra }: {
  text: string; view: View; original: string; name: string; extra?: ReactNode
}) {
  const [raw, setRaw] = useState(false)
  const code = useMemo(() => longestCode(text), [text])
  const v: View = raw ? 'md' : view
  return (
    <div className="hm-result">
      {v === 'mindmap' ? <MindMap md={text} />
        : v === 'slides' ? <Slides md={text} />
          : v === 'revise' ? <Revise original={original} revised={text} />
            : <Markdown text={text} />}
      <div className="hm-result-foot">
        {view !== 'md' && <Button size="small" type="link" onClick={() => setRaw((x) => !x)}>{raw ? '图形视图' : '查看原文'}</Button>}
        <Button size="small" icon={<CopyOutlined />} onClick={() => { navigator.clipboard?.writeText(text); message.success('已复制') }}>复制</Button>
        {code && <Tooltip title="把回答里的代码保存成文件，下载后可直接打开或运行（先人工检查）">
          <Button size="small" icon={<DownloadOutlined />} onClick={() => saveFile(`${name}.${code.ext}`, code.code, code.ext === 'bas' || code.ext === 'txt')}>保存代码为 .{code.ext} 文件</Button></Tooltip>}
        {extra}
      </div>
    </div>
  )
}
