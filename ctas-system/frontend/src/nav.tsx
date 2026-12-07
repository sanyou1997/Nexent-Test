import type { ReactNode } from 'react'
import {
  DashboardOutlined, FileDoneOutlined, ApartmentOutlined, FileTextOutlined, RedoOutlined, BarChartOutlined,
  QuestionCircleOutlined, FileSearchOutlined, FileImageOutlined, AudioOutlined, AuditOutlined, TeamOutlined,
  ApiOutlined, RobotOutlined, ScanOutlined, ExperimentOutlined, BankOutlined, HistoryOutlined, ClusterOutlined,
  DatabaseOutlined, ControlOutlined, DeploymentUnitOutlined, FileWordOutlined, ToolOutlined,
  HomeOutlined, SafetyCertificateOutlined, SolutionOutlined, ProjectOutlined, SettingOutlined,
  FileImageFilled, BulbOutlined, IdcardOutlined, AlertOutlined, FundOutlined, MailOutlined, ProfileOutlined,
  BranchesOutlined, CheckSquareOutlined, FolderOpenOutlined, ReconciliationOutlined, FieldTimeOutlined, ReadOutlined,
  FlagOutlined, EditOutlined, CompassOutlined, RadarChartOutlined, TableOutlined, BookOutlined, FolderOutlined,
  CloudUploadOutlined, SafetyOutlined,
} from '@ant-design/icons'

/**
 * 导航：平台原有分组（审理辅助 / 材料处理 / 文书工具 / 数据分析 / 知识与智能 / 系统管理），
 * 首页是「清风智鉴」对话框（办公和业务小工具都收在里面），各部门自己的业务工具收在一个「本部门业务」入口里。
 * 模块键 = 路由首段（后端 tenancy.MODULES），按部门开通的模块显示。
 */
export interface SectionEntry { path: string; label: string; mod: string }
export interface NavItem {
  key: string; path: string; label: string; icon: ReactNode; desc?: string; badge?: string
  /** 一个菜单项对应多个页面：只要开通了其中一个就显示，点击进入第一个可用的；页面顶部显示切换条 */
  section?: SectionEntry[]
  /** 页面自带二级导航，不显示顶部切换条 */
  noBar?: boolean
  /** 维护类入口：只对能维护资料的账号显示（平台管理员、有部门的业务人员） */
  maint?: boolean
}
export interface NavGroup { key: string; label: string; icon: ReactNode; desc: string; items: NavItem[] }

const it = (group: string, path: string, label: string, icon: ReactNode, desc = '', badge = ''): NavItem =>
  ({ key: `${group}:${path}`, path, label, icon, desc, badge: badge || undefined })

/** 本部门业务：每个部门只看得到本部门开通的那几项（信访室 = 智慧信访，案管室 = 智慧案管……） */
export const BIZ_SECTION: SectionEntry[] = [
  { path: '/petition', label: '智慧信访', mod: 'petition' },
  { path: '/case-mgmt', label: '智慧案管', mod: 'case-mgmt' },
  { path: '/conduct', label: '智慧党风', mod: 'conduct' },
  { path: '/inspection', label: '智慧巡察', mod: 'inspection' },
  { path: '/clue', label: '线索研判', mod: 'clue' },
  { path: '/integrity', label: '廉政档案画像', mod: 'integrity' },
  { path: '/alerts', label: '监督预警', mod: 'alerts' },
  { path: '/case-ledger', label: '办案台账与统计', mod: 'case-ledger' },
]

/**
 * 业务模块及其功能（二级菜单）：平台管理员每个模块一个一级菜单；业务部门把本部门开通的合成一个「本部门业务」一级菜单。
 * 功能 = 板块页面的子页面（地址第二段），与页面内容一一对应。
 */
const bz = (group: string, path: string, label: string, icon: ReactNode): NavItem => it(group, path, label, icon)
export const BIZ_MODULES: NavGroup[] = [
  { key: 'm-sup', label: '智慧监督', icon: <SafetyCertificateOutlined />, desc: '线索研判、廉政档案、监督预警', items: [
    bz('m-sup', '/clue', '线索研判', <BulbOutlined />),
    bz('m-sup', '/integrity', '廉政档案画像', <IdcardOutlined />),
    bz('m-sup', '/alerts', '监督预警', <AlertOutlined />),
  ] },
  { key: 'm-case', label: '智慧办案', icon: <FundOutlined />, desc: '办案台账与统计', items: [
    bz('m-case', '/case-ledger', '办案台账与统计', <FundOutlined />),
  ] },
  { key: 'm-pet', label: '智慧信访', icon: <MailOutlined />, desc: '要素抽取、重复比对、受理质检', items: [
    bz('m-pet', '/petition', '要素抽取', <ProfileOutlined />),
    bz('m-pet', '/petition/dup', '重复关联比对', <BranchesOutlined />),
    bz('m-pet', '/petition/qc', '受理质检', <CheckSquareOutlined />),
    bz('m-pet', '/petition/library', '信访材料库', <FolderOpenOutlined />),
  ] },
  { key: 'm-mgmt', label: '智慧案管', icon: <ReconciliationOutlined />, desc: '台账校验、时限提示、质量评查', items: [
    bz('m-mgmt', '/case-mgmt', '线索台账校验', <CheckSquareOutlined />),
    bz('m-mgmt', '/case-mgmt/deadline', '程序时限提示', <FieldTimeOutlined />),
    bz('m-mgmt', '/case-mgmt/review', '质量评查清单', <FileDoneOutlined />),
    bz('m-mgmt', '/case-mgmt/board', '统计看板', <BarChartOutlined />),
    bz('m-mgmt', '/case-mgmt/law', '纪法条款对照', <ReadOutlined />),
  ] },
  { key: 'm-cond', label: '智慧党风', icon: <FlagOutlined />, desc: '报表勾稽、监督清单、四风台账', items: [
    bz('m-cond', '/conduct', '报表勾稽校验', <CheckSquareOutlined />),
    bz('m-cond', '/conduct/writer', '清单·提纲·通报', <EditOutlined />),
    bz('m-cond', '/conduct/ledger', '四风问题台账', <DatabaseOutlined />),
  ] },
  { key: 'm-insp', label: '智慧巡察', icon: <CompassOutlined />, desc: '资料检索、谈话要点、问题底稿与报告', items: [
    bz('m-insp', '/inspection', '调阅资料检索', <FileSearchOutlined />),
    bz('m-insp', '/inspection/talk', '谈话要点', <AudioOutlined />),
    bz('m-insp', '/inspection/draft', '问题底稿', <EditOutlined />),
    bz('m-insp', '/inspection/match', '问题—条款—定性', <ReadOutlined />),
    bz('m-insp', '/inspection/report', '四个聚焦报告', <FileTextOutlined />),
    bz('m-insp', '/inspection/history', '历史问题比对', <HistoryOutlined />),
    bz('m-insp', '/inspection/ledger', '巡察台账', <DatabaseOutlined />),
  ] },
]

/** 业务部门的一级菜单「本部门业务」：本部门开通的模块的功能，按模块顺序排列 */
export const BIZ_GROUP: Omit<NavGroup, 'items'> = { key: 'biz', label: '本部门业务', icon: <SolutionOutlined />, desc: '本部门开通的业务功能' }

export const NAV: NavGroup[] = [
  {
    key: 'home', label: '首页', icon: <HomeOutlined />, desc: '清风智鉴对话框、工作台',
    items: [
      it('home', '/home', '清风智鉴', <SafetyCertificateOutlined />, '一个对话框：公文写作、材料处理、数据表格、纪检业务等 41 个小工具', 'AI'),
      it('home', '/workbench', '我的工作台', <DashboardOutlined />, '平台概况、待办与常用工具'),
    ],
  },
  {
    key: 'ctas', label: '审理辅助（CTAS）', icon: <AuditOutlined />, desc: '审理台账、送审材料、申诉复查',
    items: [
      it('ctas', '/trial-dashboard', '审理统计面板', <BarChartOutlined />),
      it('ctas', '/trials', '审理台账', <FileDoneOutlined />),
      it('ctas', '/ctas-materials', '送审材料', <ApartmentOutlined />),
      it('ctas', '/trials?view=appeal', '申诉复查', <RedoOutlined />),
      it('ctas', '/trial-data', '审理数据管理', <DatabaseOutlined />),
    ],
  },
  {
    key: 'mat', label: '材料处理', icon: <FileImageFilled />, desc: '扫描件、照片、录音转成文字',
    items: [
      it('mat', '/ocr', '材料识别', <FileImageOutlined />, '扫描件、照片、手写材料识别'),
      it('mat', '/transcripts', '录音转写', <AudioOutlined />, '谈话录音转写、说话人区分'),
    ],
  },
  {
    key: 'doc', label: '文书工具', icon: <FileTextOutlined />, desc: '文书起草与校验',
    items: [
      it('doc', '/documents', '文书起草', <FileTextOutlined />, '按模板起草，智能体润色'),
      it('doc', '/verify', '文书校验', <FileSearchOutlined />, 'GB/T 9704 版式、错别字、引用条款'),
    ],
  },
  {
    key: 'ana', label: '数据分析', icon: <ExperimentOutlined />, desc: '资金流水、数据碰撞、办案技能包',
    items: [
      it('ana', '/bank', '资金流水分析', <BankOutlined />, '资金往来、星链云图'),
      it('ana', '/supervise', '数据碰撞', <ExperimentOutlined />, '监督模型与自定义规则'),
      it('ana', '/casekit', '办案技能包', <ToolOutlined />, '流水、话单、微信一键转换'),
    ],
  },
  {
    key: 'kbase', label: '知识库', icon: <DeploymentUnitOutlined />, desc: '法规、理论文章、知识参考、本部门资料：检索、导入、治理',
    items: [
      it('kbase', '/kb', '知识总览', <RadarChartOutlined />, '知识总量、星链云图、快捷操作'),
      it('kbase', '/kb/work', '知识库工作台', <TableOutlined />, '检索即筛选、使用热度榜、批量维护'),
      it('kbase', '/regulations', '法规库', <BookOutlined />, '党内法规与国家法律：条文检索、有效性核对，全部门共用'),
      it('kbase', '/dept-kb', '本部门资料库', <FolderOutlined />, '只有本部门可见，可同步进本部门智能体知识库'),
      { ...it('kbase', '/kb/import', '导入整理', <CloudUploadOutlined />, '批量导入、自动打标、导入前查重'), maint: true },
      { ...it('kbase', '/kb/govern', '数据治理', <SafetyOutlined />, '质检缺口、标签治理、重复检测、操作审计'), maint: true },
      { ...it('kbase', '/kb/settings', '知识库设置', <SettingOutlined />, '识别引擎、检索索引、智能体同步、数据导出'), maint: true },
    ],
  },
  {
    key: 'kb', label: '知识与智能', icon: <BulbOutlined />, desc: '法规问答、智能体对话、办公专区、历史报告',
    items: [
      it('kb', '/qa', '法规问答', <QuestionCircleOutlined />, '依据法规库作答，条款可溯源'),
      it('kb', '/agents/chat', '智能体对话', <RobotOutlined />, '与已发布的智能体多轮对话，历史会话', 'Nexent'),
      it('kb', '/office', '办公专区', <FileWordOutlined />, 'Word / Excel / PPT 生成'),
      it('kb', '/historical-reports', '历史报告库', <HistoryOutlined />, '类案检索、批量整理入库'),
    ],
  },
  {
    key: 'sys', label: '系统管理', icon: <SettingOutlined />, desc: '资源、统计、租户、权限',
    items: [
      it('sys', '/admin-console', '管理控制台', <ControlOutlined />),
      it('sys', '/llm-resources', '大模型资源', <ProjectOutlined />),
      it('sys', '/departments', '部门与权限', <ClusterOutlined />),
      it('sys', '/users', '用户管理', <TeamOutlined />),
      it('sys', '/audit', '审计日志', <AuditOutlined />),
      it('sys', '/nexent-settings', 'Nexent 接入', <ApiOutlined />),
      it('sys', '/recognition-settings', '识别服务', <ScanOutlined />),
    ],
  },
]

/** 路由首段 = 模块键 */
export const moduleOf = (path: string) => path.slice(1).split(/[/?#]/)[0]

/** 路径是否落在某个页面（含其子页面）上 */
export const onPath = (pathname: string, p: string) => pathname === p || pathname.startsWith(p + '/')
