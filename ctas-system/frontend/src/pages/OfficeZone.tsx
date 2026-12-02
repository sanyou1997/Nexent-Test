import AgentCenter from './AgentCenter'

/** 办公专区：只展示办公类智能体（office_ 前缀）。 */
export default function OfficeZone() {
  return (
    <AgentCenter
      only="office_"
      title="办公专区"
      subtitle="Word / Excel / PPT 写作、表格与演示制作。生成的文件可在对话里直接下载或预览。"
    />
  )
}
