/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 记录为只读原文时，工作台不提供登记入口。 */
  readonly?: boolean
  /** 动作是否需要填写经办人；排班交接的签领/核验/核查要留下接手人。 */
  operatorActions?: string[]
  /** 动作需要补充说明时可填写的提示。 */
  remarkPlaceholder?: string
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type HandoverBriefing = {
  旧班表ID: number
  班表: string
  来源终端: string
  原班值班人员: string
  原班负责区域: string
  原文未改写: boolean
  可签领未完事项: HandoverConclusion[]
  只需核验已完处置: HandoverConclusion[]
  待原班核查: HandoverConclusion[]
  已办结: HandoverConclusion[]
  已核验: HandoverConclusion[]
  交接号: string[]
  结论: string
}

export type HandoverConclusion = {
  交接号: string
  交接事项: string
  当前状态: string
  原文处置状态: string
  实际处置结果: string
  接班结论: string
  接续人: string
  归属状态?: string
  负责区域: string
  原班值班人员: string
}

export type LegacyComparisonLine = {
  序号: number
  原始行: string
  行号: number
  区位: string
  事项: string
  原文处置状态: string
  交接号: string
  移交状态: string
  归属状态: string
}

export type LegacyComparison = {
  ok: boolean
  班表: string
  终端: string
  原始文本: string
  原文摘要: string
  登记时原文摘要: string
  原文未改写: boolean
  逐行对照: LegacyComparisonLine[]
}
