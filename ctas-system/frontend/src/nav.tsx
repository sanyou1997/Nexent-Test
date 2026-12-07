import type { ReactNode } from 'react'
import {
  DashboardOutlined, FileDoneOutlined, ApartmentOutlined, FileTextOutlined, RedoOutlined, BarChartOutlined,
  QuestionCircleOutlined, FileSearchOutlined, FileImageOutlined, AudioOutlined, AuditOutlined, TeamOutlined,
  ApiOutlined, RobotOutlined, ScanOutlined, ExperimentOutlined, BankOutlined, HistoryOutlined, ClusterOutlined,
  DatabaseOutlined, ControlOutlined, DeploymentUnitOutlined, FileWordOutlined, ToolOutlined,
  HomeOutlined, SafetyCertificateOutlined, SolutionOutlined, ProjectOutlined, SettingOutlined,
  FileImageFilled, BulbOutlined,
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
  /** 页面自带二级导航（知识库管理工具的侧栏），不显示顶部切换条 */
  noBar?: boolean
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

/** 知识库：知识总览 / 检索 / 导入 / 治理 + 法规库 + 本部门资料库，一个入口（切换在知识库工具自己的侧栏里） */
export const KB_SECTION: SectionEntry[] = [
  { path: '/kb', label: '知识库', mod: 'kb' },
  { path: '/regulations', label: '法规库', mod: 'regulations' },
  { path: '/dept-kb', label: '本部门资料库', mod: 'dept-kb' },
]

export const NAV: NavGroup[] = [
  {
    key: 'home', label: '首页', icon: <HomeOutlined />, desc: '清风智鉴对话框、工作台、本部门业务',
    items: [
      it('home', '/home', '清风智鉴', <SafetyCertificateOutlined />, '一个对话框：公文写作、材料处理、数据表格、纪检业务等 41 个小工具', 'AI'),
      it('home', '/workbench', '我的工作台', <DashboardOutlined />, '本部门的待办、台账与常用工具'),
      { ...it('home', '/biz', '本部门业务', <SolutionOutlined />, '本部门的业务工具（信访、案管、党风、巡察、监督审查）'), section: BIZ_SECTION },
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
    key: 'kb', label: '知识与智能', icon: <BulbOutlined />, desc: '知识库、法规问答、智能体对话、办公专区',
    items: [
      { ...it('kb', '/kb', '知识库', <DeploymentUnitOutlined />, '法规、理论文章、知识参考、本部门资料：检索、导入、治理'), section: KB_SECTION, noBar: true },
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
