// 平台工作流数据：供「系统介绍」弹窗消费。
// 内容原则（诚实性红线）：
//   1. 只收录已真实实现的功能，步骤链与后端端点一一对应，不写规划中的能力；
//   2. 每个步骤标注执行者 —— AI（智能体 / 识别引擎完成）、自动（系统规则）、人工（工作人员操作或决策）；
//   3. 平台是工具：只做「提效 + 留痕 + 提醒」，不办理、不审批、不流转任何信访件或案件。

export type StepBy = 'ai' | 'auto' | 'human'

export interface FlowStep {
  label: string
  by: StepBy
  note?: string
}

export interface MainStage {
  no: string
  name: string
  module: string
  route: string
  actions: string[]
  handoff: string
}

export interface ModuleFlow {
  name: string
  route: string
  goal: string
  steps: FlowStep[]
}

/** 平台总介绍（挂在「系统介绍」弹窗顶部） */
export const SYSTEM_INTRO = {
  lead:
    '纪检监察业务辅助平台是一套工具平台：材料识别、录音转写、文书起草与校验、资金流水分析、数据碰撞、法规问答、历史报告检索与智能体，'
    + '再加上审理辅助系统（原 CTAS 审理辅助专项系统）。平台不办理、不流转任何信访件或案件。'
    + '第一、第二、第三监督检查室和审查调查室之间数据完全隔离：每个部门只看得到本部门上传的材料，以及由这些材料产生的识别、分析、生成结果和操作轨迹；'
    + '法规库与平台模板为平台共享内容，各部门只读。所有 AI 输出只是辅助参考，业务决定由工作人员按程序作出。',
  facts: [
    '工具类平台 · 不办理业务',
    '审理辅助（原 CTAS）全流程',
    '四个部门 · 数据完全隔离',
    '过程与结果数据同样隔离',
    '智能体只取本部门数据',
    '全程操作留痕 · 审计可溯',
  ],
}

/** 部门隔离：给使用者看的规则（与后端 app/tenancy.py 一致） */
export const ISOLATION_POINTS: string[] = [
  '每个部门只看得到本部门上传的数据，以及由它产生的过程与结果：识别文本、转写稿、抽取字段、分析结论、碰撞命中、文书草稿与版本、智能体会话、流程轨迹。',
  '没有跨部门的数据范围，也没有移交授权；按编号或地址直接访问其他部门的数据一律「不存在」。',
  '编号（档号、申诉编号、导入批次）在部门内各自递增，不会从号段推知其他部门的数量；同一文件在不同部门上传互不提示「已存在」。',
  '法规库、平台文书模板、平台校验规则与报告语料由平台管理员维护，各部门只读；部门可复制平台模板后改成本部门模板。',
  '审理辅助（统计面板、台账、送审材料、申诉复查、数据管理）只归案件审理室；委领导与平台管理员只读查看，其他部门没有入口。',
  '平台管理员做平台管理（账号、部门、共享内容、接入配置）；除审理数据只读外，看不到各部门的数据内容，只看到数据量统计与审计记录。',
  '智能体经平台工具取数时，平台为每轮对话附带本部门的数据凭证（4 小时有效），工具只返回该部门的数据；附件只能在上传部门的会话里引用。',
]

/** 审理辅助主线（原 CTAS 审理辅助系统）：从建档到执行 */
export const MAIN_STAGES: MainStage[] = [
  {
    no: '1', name: '建档立项', module: '审理台账', route: '/trials',
    actions: ['导入审查调查报告 / 移送材料，自动识别字段回填', '或直接录入被审查调查人 / 单位 / 问题性质建档'],
    handoff: '建项后进入送审材料汇聚',
  },
  {
    no: '2', name: '送审材料汇聚', module: '送审材料', route: '/ctas-materials',
    actions: ['材料逐项登记 · 卷宗页码 · 原件 / 复印件标注', '批量上传扫描件，OCR 识别落库', '对照必备清单检查完整度'],
    handoff: '材料齐全方可受理（不齐先退回补送）',
  },
  {
    no: '3', name: '受理与阅卷', module: '审理台账', route: '/trials',
    actions: ['受理决定与理由留痕', '阅卷摘要：被审查人 / 案由 / 主要问题归纳', '证据链闭环校验：事实-证据对应、缺口提示'],
    handoff: '证据存疑的退回复核，无异议进入程序校验',
  },
  {
    no: '4', name: '程序合规与量纪参考', module: '审理台账', route: '/trials',
    actions: ['审批手续、办案期限、涉案财物等程序节点逐项列示', '处分依据条款级检索', '历史报告类案参考（本部门上传 + 平台语料）'],
    handoff: '合规结论与量纪意见须人工确认',
  },
  {
    no: '5', name: '报告·定稿·谈话·执行', module: '审理台账', route: '/trials',
    actions: ['套用文书模板生成报告，缺字段标〔待补充〕不编造', '定稿留痕、见面谈话、申辩记录', '处分决定书、执行回证、申诉复查'],
    handoff: '审理结论提交集体审议',
  },
]

/** 工具：分组流程明细（与真实端点对应） */
export const MODULE_GROUPS: { group: string; flows: ModuleFlow[] }[] = [
  {
    group: '材料处理',
    flows: [
      {
        name: '材料识别', route: '/ocr', goal: '扫描件、手写件转可编辑文字',
        steps: [
          { label: '上传图片 / 扫描件', by: 'human' },
          { label: '识别增强', by: 'ai', note: '预处理 + 手写增强，返回文字与坐标' },
          { label: '校对与导出', by: 'human' },
          { label: '材料识别助手', by: 'ai', note: '整理文本、提取要素、归纳要点' },
        ],
      },
      {
        name: '录音转写', route: '/transcripts', goal: '谈话录音转写、音文对照与纪要',
        steps: [
          { label: '上传录音', by: 'human' },
          { label: '智能转写', by: 'ai', note: '标点恢复、说话人分离' },
          { label: '音文对照校对', by: 'human' },
          { label: '谈话纪要', by: 'ai', note: '结构化纪要，人工复核后使用' },
          { label: '录音转写助手', by: 'ai', note: '要点、时间线、前后矛盾与待核实点' },
        ],
      },
    ],
  },
  {
    group: '文书工具',
    flows: [
      {
        name: '文书起草', route: '/documents', goal: '各部门按模板生成通用公文与纪检监察文书',
        steps: [
          { label: '选择模板', by: 'human', note: '平台模板或本部门模板' },
          { label: '要素填充', by: 'human', note: '直接填写；有审理业务的部门可从审理事项带入' },
          { label: '模板生成与润色', by: 'ai', note: '不改事实，缺项标〔待补充〕' },
          { label: '定稿留痕', by: 'human', note: '版本管理' },
        ],
      },
      {
        name: '文书校验', route: '/verify', goal: '错别字、标点、规范表述与法规引用核对',
        steps: [
          { label: '上传 / 粘贴文书', by: 'human' },
          { label: '校对检查', by: 'ai', note: '平台规则 + 本部门规则' },
          { label: '修正与导出', by: 'human' },
        ],
      },
    ],
  },
  {
    group: '数据分析',
    flows: [
      {
        name: '资金流水分析', route: '/bank', goal: '流水清洗、完整性质检与异常发现',
        steps: [
          { label: '导入流水', by: 'human', note: '常见银行模板自动识别' },
          { label: '列映射与清洗', by: 'auto' },
          { label: '完整性质检', by: 'auto', note: '借贷平衡、断号、缺列' },
          { label: '异常分析', by: 'ai', note: '大额 / 夜间 / 高频对手方' },
        ],
      },
      {
        name: '数据碰撞', route: '/supervise', goal: '用本部门上传的数据集做比对碰撞',
        steps: [
          { label: '上传数据集', by: 'human' },
          { label: '搭建模型', by: 'human', note: '交集 / 重复 / 阈值 / 包含，或拖拽管线' },
          { label: '运行碰撞', by: 'auto', note: '命中只归本部门' },
          { label: '误报反馈', by: 'human', note: '判误报的对象不再重复命中' },
        ],
      },
    ],
  },
  {
    group: '知识库与智能体中心',
    flows: [
      {
        name: '法规问答', route: '/qa', goal: '党纪法规条款级检索问答',
        steps: [
          { label: '提问', by: 'human' },
          { label: '法规检索作答', by: 'ai', note: '答案逐条注明出处' },
          { label: '答案复核', by: 'human' },
        ],
      },
      {
        name: '历史报告库', route: '/historical-reports', goal: '历史报告导入、结构化与类案检索',
        steps: [
          { label: '批量导入', by: 'ai', note: '本部门上传的只对本部门可见' },
          { label: '问题片段结构化', by: 'auto' },
          { label: '类案检索', by: 'auto', note: '本部门报告 + 平台语料' },
        ],
      },
      {
        name: '清风智鉴', route: '/home', goal: '一个对话框完成公文写作、材料处理、数据表格、纪检业务等小任务',
        steps: [
          { label: '选技能或直接提问，粘贴 / 导入材料', by: 'human' },
          { label: '智能体作答', by: 'ai', note: '经数据凭证只取本部门数据' },
          { label: '存为文书草稿', by: 'human' },
        ],
      },
      {
        name: '办公类智能体', route: '/agents/chat?cat=office', goal: 'Word / Excel / PPT 生成、下载与预览（智能体对话的「办公」分类）',
        steps: [
          { label: '在智能体对话里选办公智能体', by: 'human' },
          { label: '描述需求或粘贴数据', by: 'human' },
          { label: '生成文档并下载', by: 'ai', note: '产物按部门隔离，链接 7 天有效' },
        ],
      },
    ],
  },
]
