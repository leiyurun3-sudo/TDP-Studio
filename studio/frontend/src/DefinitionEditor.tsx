import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { ValueControl } from './Inspector'
import { Dialog } from './ManagementDialog'
import { annotationTemplates, type TemplateKey } from './annotationTemplates'
import {
  datasetSamples,
  post,
  type AnswerValue,
  type Definition,
  type FieldConstraint,
  type ManagementProps,
  type SchemaField,
} from './model'

const atomicWidgets = {
  single_choice: '单选',
  multi_choice: '多选',
  keyframe_timestamp: '关键帧',
  temporal_segment: '时间区间',
  number: '数值',
  text: '文本',
}
const widgets = {
  ...atomicWidgets,
  spatial_observations: '画面几何观测',
  event_group: '重复事件组',
}
const constraintKinds: Record<FieldConstraint['kind'], string> = {
  strictly_increasing: '严格递增 (<)',
  non_decreasing: '非递减 (≤)',
  distinct_frames: '帧号互不相同',
  same_slot: '同一通道槽位',
}
type AtomicKind = keyof typeof atomicWidgets
type Kind = keyof typeof widgets
type Draft = {
  key: string
  title: string
  kind: Kind
  required: boolean
  choices: string
  slots: string
  min: string
  max: string
  subfields: Draft[]
  source?: SchemaField
}
const blank = (kind: Kind = 'single_choice'): Draft => ({
  key: '',
  title: '',
  kind,
  required: true,
  choices: '',
  slots: '',
  min: '',
  max: '',
  subfields: [],
})
function kindOf(field: SchemaField): Kind {
  if (field['x-widget'] && field['x-widget'] in widgets) return field['x-widget'] as Kind
  if (field.enum) return 'single_choice'
  if (field.type === 'array') return 'multi_choice'
  return field.type === 'number' || field.type === 'integer' ? 'number' : 'text'
}
export function widgetName(field: SchemaField) {
  return widgets[kindOf(field)]
}
export function versionLabel(v: string) {
  return /^v/i.test(v) ? v : 'v' + v
}

function nextVersion(source: Definition, definitions: Definition[]) {
  const used = new Set(
    definitions
      .filter((d) => (d.dataset_id ?? '') === (source.dataset_id ?? '') && d.name === source.name)
      .map((d) => d.version),
  )
  const parts = source.version.match(/^(.*?)(\d+)$/)
  const prefix = parts?.[1] ?? source.version + '.'
  let suffix = BigInt(parts?.[2] ?? 1) + 1n
  while (used.has(prefix + suffix)) suffix++
  return prefix + suffix
}

function join(values?: string[]) {
  return values?.join(', ') ?? ''
}
function values(text: string, source?: string[]) {
  if (source && text === join(source)) return source
  return text
    .split(/[，,\n]/)
    .map((v) => v.trim())
    .filter(Boolean)
}
function draftFor(key: string, field: SchemaField, required: boolean): Draft {
  const kind = kindOf(field)
  const subfields =
    kind === 'event_group' && field.items?.properties
      ? Object.entries(field.items.properties).map(([subKey, subField]) =>
          draftFor(subKey, subField, field.items?.required?.includes(subKey) ?? false),
        )
      : []
  return {
    key,
    title: field.title || key,
    kind,
    required,
    choices: join(field.enum ?? field.items?.enum),
    slots: join((field.properties?.slot as SchemaField | undefined)?.enum),
    min: String(field.minimum ?? ''),
    max: String(field.maximum ?? ''),
    subfields,
    source: field,
  }
}

function fieldSchema(draft: Draft): SchemaField {
  const { kind, title } = draft
  const source = draft.source && kindOf(draft.source) === kind ? draft.source : undefined
  const common = { ...source, title: title.trim(), 'x-widget': kind }
  const options = values(draft.choices, source?.enum ?? source?.items?.enum)
  switch (kind) {
    case 'single_choice':
      return { ...common, type: 'string', enum: options }
    case 'multi_choice':
      return {
        ...common,
        type: 'array',
        uniqueItems: true,
        minItems: source?.minItems ?? (draft.required ? 1 : 0),
        items: { ...source?.items, type: 'string', enum: options },
      }
    case 'number':
      return {
        ...common,
        type: source?.type ?? 'number',
        minimum: draft.min === '' ? undefined : Number(draft.min),
        maximum: draft.max === '' ? undefined : Number(draft.max),
      }
    case 'text':
      return { ...common, type: 'string', maxLength: source?.maxLength ?? 2000 }
    case 'spatial_observations':
      return {
        ...common,
        type: 'array',
        minItems: draft.required ? Math.max(1, source?.minItems ?? 1) : 0,
        maxItems: source?.maxItems ?? 512,
      }
    case 'event_group': {
      const included = draft.subfields.filter((s) => s.key.trim())
      return {
        ...common,
        type: 'array',
        minItems: source?.minItems ?? (draft.required ? 1 : 0),
        maxItems: source?.maxItems ?? 200,
        items: {
          type: 'object',
          additionalProperties: false,
          properties: Object.fromEntries(included.map((s) => [s.key.trim(), fieldSchema(s)])),
          required: included.filter((s) => s.required).map((s) => s.key.trim()),
        },
      }
    }
    default: {
      const frames = kind === 'keyframe_timestamp' ? ['frame'] : ['start_frame', 'end_frame']
      const slot = source?.properties?.slot as SchemaField | undefined
      const allowed = [...new Set(values(draft.slots, slot?.enum))]
      return {
        ...common,
        type: 'object',
        properties: {
          slot: { ...slot, type: 'string', enum: allowed.length ? allowed : undefined },
          ...Object.fromEntries(
            frames.map((key) => [key, source?.properties?.[key] ?? { type: 'integer', minimum: 0 }]),
          ),
        },
        required: ['slot', ...frames],
        additionalProperties: false,
      }
    }
  }
}

function problem(draft: Draft, spec: SchemaField): string | undefined {
  if (!draft.key.trim() || !draft.title.trim()) return '请填写字段键名和显示名称'
  if (draft.kind === 'event_group') {
    if (!draft.subfields.length) return '重复事件组至少需要 1 个子字段'
    const keys = draft.subfields.map((s) => s.key.trim()).filter(Boolean)
    if (keys.length !== draft.subfields.length || new Set(keys).size !== keys.length)
      return '重复事件组内子字段键名须唯一且非空'
    for (const sub of draft.subfields) {
      const subSpec = fieldSchema(sub)
      const subErr = problem(sub, subSpec)
      if (subErr) return subErr
    }
    return undefined
  }
  const options = spec.enum ?? spec.items?.enum
  if (options && (!options.length || new Set(options).size !== options.length)) return '请填写不重复的选项'
  if (spec.minimum !== undefined && spec.maximum !== undefined && spec.minimum > spec.maximum)
    return '下限不能大于上限'
  return undefined
}

function Preview({ field, name, slots }: { field: SchemaField; name: string; slots: string[] }) {
  const [value, setValue] = useState<AnswerValue>()
  if (field['x-widget'] === 'spatial_observations') {
    return <small className="muted">在样本画面上标点、框、折线或多边形。每条观测包含通道、原片帧号、对象 ID 和可见性。</small>
  }
  if (field['x-widget'] === 'event_group') {
    const subProps = field.items?.properties ?? {}
    return (
      <div className="wb-group-card">
        <small className="muted">事件组 #1（可按需增删多条）</small>
        {Object.entries(subProps).map(([k, sub]) => (
          <div key={k} className="preview-control">
            <small>{sub.title || k}</small>
            <Preview name={k} field={sub} slots={slots} />
          </div>
        ))}
      </div>
    )
  }
  if (field.type !== 'object') {
    return <ValueControl name={name} field={field} value={value} change={setValue} />
  }
  const allowed = (field.properties?.slot as SchemaField)?.enum ?? slots
  return (
    <div className="manage-tools">
      <select aria-label="预览通道">
        {(allowed.length ? allowed : ['样本通道']).map((s) => (
          <option key={s}>{s}</option>
        ))}
      </select>
      {field['x-widget'] === 'keyframe_timestamp' ? (
        <button disabled>记录当前帧</button>
      ) : (
        <>
          <button disabled>设起点</button>
          <button disabled>设终点</button>
        </>
      )}
    </div>
  )
}

export function DefinitionEditor({
  ws,
  dataset,
  source,
  close,
  run,
  busy,
}: ManagementProps & {
  source?: Definition
  close: () => void
}) {
  const [name, setName] = useState(source?.name ?? '')
  const [version, setVersion] = useState(source ? nextVersion(source, ws.definitions) : '1')
  const [globalScope, setGlobalScope] = useState(source ? !source.dataset_id : false)
  const [inputContract, setInputContract] = useState(source?.input_contract ?? '')
  const [guidelines, setGuidelines] = useState(source?.guidelines ?? '')
  const [answerContract, setAnswerContract] = useState(source?.answer_contract ?? '')
  const [constraints, setConstraints] = useState<FieldConstraint[]>(source?.constraints ?? [])
  const [templateKey, setTemplateKey] = useState<TemplateKey>('tennis')
  const [rows, setRows] = useState<Draft[]>(() =>
    source
      ? Object.entries(source.schema.properties).map(([key, field]) =>
          draftFor(key, field, source.schema.required?.includes(key) ?? false),
        )
      : [blank()],
  )
  const canLoadTemplate = !source && !name && !inputContract && !guidelines && !answerContract &&
    rows.length === 1 && !rows[0].key && !rows[0].title && rows[0].kind === 'single_choice' &&
    !rows[0].choices && !constraints.length
  function loadTemplate() {
    const preset = annotationTemplates[templateKey].preset
    setName(preset.name)
    setInputContract(preset.input_contract)
    setGuidelines(preset.guidelines)
    setAnswerContract(preset.answer_contract)
    setRows(Object.entries(preset.schema.properties).map(([key, field]) =>
      draftFor(key, field, preset.schema.required.includes(key)),
    ))
  }
  function edit(index: number, patch: Partial<Draft>) {
    setRows(
      rows.map((row, i) => {
        if (i !== index) return row
        const next = { ...row, ...patch }
        if (patch.kind === 'event_group' && !next.subfields.length) {
          next.subfields = [blank('keyframe_timestamp')]
        }
        return next
      }),
    )
  }
  function editSub(rowIdx: number, subIdx: number, patch: Partial<Draft>) {
    setRows(
      rows.map((row, i) =>
        i === rowIdx
          ? { ...row, subfields: row.subfields.map((s, j) => (j === subIdx ? { ...s, ...patch } : s)) }
          : row,
      ),
    )
  }
  const specs = rows.map(fieldSchema)
  const slots = Array.from(
    new Set(datasetSamples(ws, dataset?.id).flatMap((s) => s.channels.map((ch) => ch.slot))),
  )
  const included = rows.filter((row) => row.key.trim())
  const schema = {
    ...source?.schema,
    type: 'object',
    additionalProperties: false,
    properties: Object.fromEntries(included.map((row) => [row.key.trim(), specs[rows.indexOf(row)]])),
    required: included.filter((row) => row.required).map((row) => row.key.trim()),
  }
  const duplicate = Object.keys(schema.properties).length !== included.length
  const keyframeKeys = included.filter((r) => r.kind === 'keyframe_timestamp').map((r) => r.key.trim())
  const temporalKeys = included
    .filter((r) => r.kind === 'keyframe_timestamp' || r.kind === 'temporal_segment')
    .map((r) => r.key.trim())
  const constraintError = constraints
    .map((c) => {
      if (c.fields.length < 2) return '跨字段规则至少选择 2 个字段'
      const pool =
        c.scope == null
          ? c.kind === 'same_slot'
            ? temporalKeys
            : keyframeKeys
          : (included
              .find((r) => r.key.trim() === c.scope)
              ?.subfields.filter((s) =>
                c.kind === 'same_slot'
                  ? s.kind === 'keyframe_timestamp' || s.kind === 'temporal_segment'
                  : s.kind === 'keyframe_timestamp',
              )
              .map((s) => s.key.trim()) ?? [])
      if (c.fields.some((f) => !pool.includes(f))) return '跨字段规则引用了不存在或非时间轴字段'
      return undefined
    })
    .find(Boolean)
  const error =
    (duplicate ? '字段键名必须唯一' : undefined) ||
    rows.map((row, i) => problem(row, specs[i])).find(Boolean) ||
    constraintError

  const save = async () => {
    if ((!globalScope && !dataset) || busy || error || !name.trim() || !guidelines.trim() || !version.trim())
      return
    const payload: Record<string, unknown> = {
      name: name.trim(),
      version: version.trim(),
      guidelines: guidelines.trim(),
      dataset_id: globalScope ? null : dataset?.id ?? null,
      source_definition_id: source?.id,
      schema,
    }
    if (inputContract.trim()) payload.input_contract = inputContract.trim()
    if (answerContract.trim()) payload.answer_contract = answerContract.trim()
    if (constraints.length) payload.constraints = constraints
    if (await run(() => post('definitions', payload), '标注定义已创建')) close()
  }

  return (
    <Dialog title={source ? '复制为新版本' : '新建标注定义'} wide close={close}>
      <div className="definition-grid">
        <form
          id="definition-builder"
          className="manage-dialog-body"
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          {canLoadTemplate && (
            <div className="manage-tools">
              <select aria-label="任务模板" value={templateKey} onChange={(e) => setTemplateKey(e.target.value as TemplateKey)}>
                {Object.entries(annotationTemplates).map(([key, item]) => <option key={key} value={key}>{item.label}</option>)}
              </select>
              <button type="button" onClick={loadTemplate} data-testid={templateKey + '-annotation-template'}>
                使用{annotationTemplates[templateKey].label}模板
              </button>
            </div>
          )}
          <div className="manage-pair">
            <label>
              定义名称
              <input required value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label>
              规范版本
              <input required value={version} onChange={(e) => setVersion(e.target.value)} />
            </label>
          </div>
          <label className="check-field">
            <input
              type="checkbox"
              checked={globalScope}
              onChange={(e) => setGlobalScope(e.target.checked)}
            />
            全局跨数据集复用（同一样本进入多个数据集时自动共享此定义下的标注结果）
          </label>
          <label>
            题目契约（可选，说明有序输入视图的位置含义）
            <input
              maxLength={4000}
              placeholder="例如：输入 #1 为正面视角，输入 #2 为侧面视角"
              value={inputContract}
              onChange={(e) => setInputContract(e.target.value)}
            />
          </label>
          <label>
            判别规范
            <textarea
              rows={2}
              required
              value={guidelines}
              onChange={(e) => setGuidelines(e.target.value)}
            />
          </label>
          <label>
            答案契约（可选，说明坐标基准与合法性边界）
            <input
              maxLength={4000}
              placeholder="例如：帧号以原视频 0 基帧号为准，关键帧须按动作时序递增"
              value={answerContract}
              onChange={(e) => setAnswerContract(e.target.value)}
            />
          </label>
          {rows.map((row, i) => (
            <fieldset className="definition-row" key={i}>
              <div className="manage-tools">
                <span className="mono">{i + 1}</span>
                <select
                  aria-label="字段控件"
                  value={row.kind}
                  onChange={(e) => edit(i, { kind: e.target.value as Kind })}
                >
                  {Object.entries(widgets).map(([kind, label]) => (
                    <option value={kind} key={kind}>
                      {label}
                    </option>
                  ))}
                </select>
                <label className="check-field">
                  <input
                    type="checkbox"
                    checked={row.required}
                    onChange={(e) => edit(i, { required: e.target.checked })}
                  />
                  必填
                </label>
                <div className="spacer" />
                <button
                  type="button"
                  className="bare danger"
                  title="移除字段"
                  disabled={rows.length === 1}
                  onClick={() => setRows(rows.filter((_, j) => j !== i))}
                >
                  <Trash2 size={14} />
                </button>
              </div>
              <div className="manage-pair">
                <input
                  required
                  maxLength={120}
                  aria-label="字段键名"
                  placeholder="字段键名"
                  value={row.key}
                  onChange={(e) => edit(i, { key: e.target.value })}
                />
                <input
                  required
                  aria-label="显示名称"
                  placeholder="显示名称"
                  value={row.title}
                  onChange={(e) => edit(i, { title: e.target.value })}
                />
              </div>
              {(row.kind === 'multi_choice' || row.kind === 'single_choice') && (
                <label>
                  选项
                  <input
                    required
                    placeholder="逗号分隔"
                    value={row.choices}
                    onChange={(e) => edit(i, { choices: e.target.value })}
                  />
                </label>
              )}
              {(row.kind === 'keyframe_timestamp' || row.kind === 'temporal_segment') && (
                <label>
                  允许的通道槽位
                  <input
                    value={row.slots}
                    placeholder="逗号分隔，留空可选所有通道"
                    onChange={(e) => edit(i, { slots: e.target.value })}
                  />
                </label>
              )}
              {row.kind === 'number' && (
                <div className="manage-pair">
                  <input
                    aria-label="数值下限"
                    type="number"
                    step="any"
                    placeholder="下限"
                    value={row.min}
                    onChange={(e) => edit(i, { min: e.target.value })}
                  />
                  <input
                    aria-label="数值上限"
                    type="number"
                    step="any"
                    placeholder="上限"
                    value={row.max}
                    onChange={(e) => edit(i, { max: e.target.value })}
                  />
                </div>
              )}
              {row.kind === 'event_group' && (
                <div className="subfields-box">
                  <small className="muted">组内子字段（用于整段长视频中成组记录多次事件）：</small>
                  {row.subfields.map((sub, si) => (
                    <div key={si} className="definition-row">
                      <div className="manage-tools">
                        <span className="mono">
                          {i + 1}.{si + 1}
                        </span>
                        <select
                          aria-label="子字段控件"
                          value={sub.kind}
                          onChange={(e) => editSub(i, si, { kind: e.target.value as AtomicKind })}
                        >
                          {Object.entries(atomicWidgets).map(([k, label]) => (
                            <option key={k} value={k}>
                              {label}
                            </option>
                          ))}
                        </select>
                        <label className="check-field">
                          <input
                            type="checkbox"
                            checked={sub.required}
                            onChange={(e) => editSub(i, si, { required: e.target.checked })}
                          />
                          必填
                        </label>
                        <div className="spacer" />
                        <button
                          type="button"
                          className="bare danger"
                          disabled={row.subfields.length === 1}
                          onClick={() =>
                            edit(i, { subfields: row.subfields.filter((_, idx) => idx !== si) })
                          }
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                      <div className="manage-pair">
                        <input
                          required
                          placeholder="子字段键名"
                          value={sub.key}
                          onChange={(e) => editSub(i, si, { key: e.target.value })}
                        />
                        <input
                          required
                          placeholder="子字段名称"
                          value={sub.title}
                          onChange={(e) => editSub(i, si, { title: e.target.value })}
                        />
                      </div>
                      {(sub.kind === 'single_choice' || sub.kind === 'multi_choice') && (
                        <input
                          required
                          placeholder="选项（逗号分隔）"
                          value={sub.choices}
                          onChange={(e) => editSub(i, si, { choices: e.target.value })}
                        />
                      )}
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() => edit(i, { subfields: [...row.subfields, blank('keyframe_timestamp')] })}
                  >
                    <Plus size={13} />
                    添加组内子字段
                  </button>
                </div>
              )}
            </fieldset>
          ))}
          <button type="button" disabled={rows.length >= 64} onClick={() => setRows([...rows, blank()])}>
            <Plus size={14} />
            添加字段
          </button>

          {temporalKeys.length >= 2 && (
            <fieldset className="definition-row">
              <div className="manage-tools">
                <strong>跨字段合法性规则（可选）</strong>
                <div className="spacer" />
                <button
                  type="button"
                  onClick={() =>
                    setConstraints([
                      ...constraints,
                      {
                        kind: keyframeKeys.length >= 2 ? 'strictly_increasing' : 'same_slot',
                        fields: (keyframeKeys.length >= 2 ? keyframeKeys : temporalKeys).slice(0, 2),
                        scope: null,
                      },
                    ])
                  }
                >
                  <Plus size={13} />
                  添加规则
                </button>
              </div>
              {constraints.map((c, ci) => (
                <div key={ci} className="constraint-row">
                  <select
                    aria-label="规则类型"
                    value={c.kind}
                    onChange={(e) =>
                      setConstraints(
                        constraints.map((item, idx) =>
                          idx === ci
                            ? { ...item, kind: e.target.value as FieldConstraint['kind'] }
                            : item,
                        ),
                      )
                    }
                  >
                    {Object.entries(constraintKinds).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                  <input
                    aria-label="受约束字段键名"
                    placeholder="按顺序逗号分隔字段键名，如 f1, f2, f3"
                    value={c.fields.join(', ')}
                    onChange={(e) =>
                      setConstraints(
                        constraints.map((item, idx) =>
                          idx === ci ? { ...item, fields: values(e.target.value) } : item,
                        ),
                      )
                    }
                  />
                  <button
                    type="button"
                    className="bare danger"
                    onClick={() => setConstraints(constraints.filter((_, idx) => idx !== ci))}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              ))}
            </fieldset>
          )}
        </form>
        <div className="definition-preview manage-dialog-body">
          <h3>表单预览</h3>
          {rows.map((row, i) => (
            <div className="preview-control" key={i}>
              <span>
                {row.title || widgets[row.kind]}
                {row.required && ' *'}
              </span>
              {!problem(row, specs[i]) && (
                <Preview key={JSON.stringify(specs[i])} name={row.key} field={specs[i]} slots={slots} />
              )}
            </div>
          ))}
          <h3>JSON Schema</h3>
          <pre data-testid="schema-preview">{JSON.stringify(schema, null, 2)}</pre>
        </div>
      </div>
      <div className="manage-dialog-foot">
        <span className="muted">{error || (source && '原定义和历史答案各自保留。')}</span>
        <div className="spacer" />
        <button type="button" onClick={close}>
          取消
        </button>
        <button className="primary" type="submit" form="definition-builder" disabled={busy || !!error}>
          保存定义
        </button>
      </div>
    </Dialog>
  )
}
