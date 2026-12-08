// 用前端真实的技能定义生成测试用例：node gen.mjs <bundle.mjs> <samples.json> <agents.json> > jobs.json
// agents.json = 本部门可用智能体名列表
import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
const [, , bundle, samplesPath, agentsPath] = process.argv
const m = await import(pathToFileURL(bundle).href)
const samples = JSON.parse(readFileSync(samplesPath, 'utf8'))
const avail = JSON.parse(readFileSync(agentsPath, 'utf8')).map((n) => ({ name: n, display_name: n }))
const jobs = m.AGENTS.map((a) => {
  const text = samples[a.key]
  if (text === undefined) throw new Error('缺少样例：' + a.key)
  const opt = a.option?.values[0] || ''
  const who = m.resolveAgent(avail, a)
  return { key: a.key, name: a.name, view: a.view || 'md', agent: who.name, exact: who.exact, original: text,
    query: a.build(text, opt) + m.INLINE }
})
console.log(JSON.stringify(jobs, null, 1))
