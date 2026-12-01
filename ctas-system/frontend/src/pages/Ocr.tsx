import { useEffect, useState } from 'react'
import { Alert, Card } from 'antd'
import { FileImageOutlined } from '@ant-design/icons'
import { api } from '../api/client'
import PageHeader from '../components/PageHeader'
import OcrPanel from '../components/OcrPanel'
import { AssistantDock } from '../components/nexent/ToolAssistant'

interface Health { ok: boolean; engine: string; message: string; degraded?: boolean; queued?: number }

export default function Ocr() {
  const [text, setText] = useState('')
  const [health, setHealth] = useState<Health | null>(null)
  useEffect(() => { api.get('/ocr/health').then(({ data }) => setHealth(data)).catch(() => setHealth(null)) }, [])

  return (
    <AssistantDock scene="ocr_assist" pageContext={{ label: '当前识别结果', text }}
      prompts={['把识别结果整理成规范文本，恢复段落，标出可疑的识别错误',
        '提取人员、单位、职务、时间、地点、金额，每项注明出自哪句原文',
        '归纳这份材料的要点，并列出需要核实的问题']}>
      <PageHeader
        icon={<FileImageOutlined />}
        title="OCR 图片识别（原文对照）"
        subtitle="拍照 / 扫描材料 · 复用 Nexent 识别服务 · 识别不占大模型资源"
      />

      {health && !health.ok ? (
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message="文字识别服务暂不可用" description={health.message} />
      ) : health?.degraded ? (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={health.message} />
      ) : (
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message={`${health?.queued ? `识别服务正在处理 ${health.queued} 个任务，新任务将排队。` : ''}识别服务：${health?.engine || 'Nexent 识别服务'}（可在「系统管理 → 识别服务」切换）`}
          description="识别由内网专用小模型完成，不调用大模型；支持图片与扫描件 PDF，识别结果可「原文对照」逐行核验。右侧助手使用大模型，只有你提问时才会附带识别结果。" />
      )}

      <Card>
        <OcrPanel accept="all" onResult={setText} />
      </Card>
    </AssistantDock>
  )
}
