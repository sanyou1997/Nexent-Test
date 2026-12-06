/** 本地内置的 ECharts 完整版（离线环境不从 npm 安装）：只声明页面用到的接口。 */
export interface EChartsInstance {
  setOption(option: unknown, notMerge?: boolean): void
  resize(): void
  dispose(): void
  on(event: string, handler: (params: any) => void): void
  off(event: string): void
  getDataURL(opts?: { type?: string; pixelRatio?: number; backgroundColor?: string }): string
  dispatchAction(action: Record<string, unknown>): void
}
export function init(dom: HTMLElement, theme?: string | object | null, opts?: Record<string, unknown>): EChartsInstance
