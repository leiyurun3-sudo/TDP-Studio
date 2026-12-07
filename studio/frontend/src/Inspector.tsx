import { useMemo, useState } from 'react'
import { Ban, Cpu, Crosshair, Plus, Save, SkipForward, Sparkles, Trash2, X } from 'lucide-react'
import { Dialog } from './ManagementDialog'
import { SpatialControl } from './SpatialControl'
import {
  displayFrame,
  equalAnswers,
  isActiveCompleted,
  post,
  remove,
  voidedResultIds,
  type Answer,
  type AnswerValue,
  type AtomicAnswerValue,
  type Definition,
  type GroupItem,
  type Keyframe,
  type Result,
  type Runner,
  type Sample,
  type SchemaField,
  type Segment,
  type StateAction,
  type Workspace,
} from './model'
import { frameTime, frameLabel, lastInstant, type Playback, useShortcuts } from './usePlayback'

export function temporal(v?: unknown): v is Keyframe | Segment {
  return !!v && typeof v === 'object' && !Array.isArray(v) && 'slot' in v
}

function isGroupArray(v?: AnswerValue): v is GroupItem[] {
  return Array.isArray(v) && (v.length === 0 || (typeof v[0] === 'object' && v[0] !== null))
}

type ValueProps = {
  name: string
  field: SchemaField
  value?: AnswerValue
  change: (value: AnswerValue | undefined) => void
}
export function ValueControl({ name, field, value, change }: ValueProps) {
  const [query, setQuery] = useState('')
  const label = field.title || name
  const common = { 'aria-label': label, 'data-testid': 'answer-' + name }
  if (field.enum && field.enum.length > 8) {
    const filtered = field.enum.filter((v) => v.toLowerCase().includes(query.toLowerCase()) || v === value)
    return (
      <div className="wb-list">
        <input
          type="search"
          placeholder="搜索选项"
          aria-label={'搜索' + label}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select {...common} value={String(value ?? '')} onChange={(e) => change(e.target.value || undefined)}>
          <option value="">请选择</option>
          {filtered.map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </div>
    )
  }
  const options = field.enum ?? field.items?.enum
  if (options) {
    const multi = field.type === 'array'
    const selected: string[] = Array.isArray(value) ? (value as string[]) : []
    return (
      <div className="wb-choices" {...common}>
        {options.map((option, i) => {
          const active = multi ? selected.includes(option) : value === option
          return (
            <button
              type="button"
              key={option}
              aria-pressed={active}
              data-testid={'answer-' + name + '-' + i}
              title={multi ? option : option + ' [' + (i + 1) + ']'}
              onClick={() => {
                if (!multi) change(option)
                else change(active ? selected.filter((v) => v !== option) : [...selected, option])
              }}
            >
              {!multi && <kbd>{i + 1}</kbd>}
              {option}
            </button>
          )
        })}
      </div>
    )
  }
  if (field.type === 'number' || field.type === 'integer')
    return (
      <input
        {...common}
        type="number"
        step={field.type === 'integer' ? 1 : 'any'}
        min={field.minimum}
        max={field.maximum}
        value={typeof value === 'number' ? value : ''}
        onChange={(e) => change(Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : undefined)}
      />
    )
  return (
    <textarea
      {...common}
      rows={2}
      minLength={field.minLength}
      maxLength={field.maxLength}
      value={String(value ?? '')}
      onChange={(e) => change(e.target.value || undefined)}
    />
  )
}

export function jump(p: Playback, value: Keyframe | Segment) {
  const track = p.tracks.find((t) => t.channel.slot === value.slot)
  if (!track) return
  if ('frame' in value) p.seek(frameTime(track, value.frame))
  else p.playSegment(track, value.start_frame, value.end_frame)
}

function AnswerItem({ value, p, field }: { value?: AnswerValue; p: Playback; field?: SchemaField }) {
  if (field?.['x-widget'] === 'spatial_observations') return <SpatialControl name="history" value={value} p={p} />
  if (field?.['x-widget'] === 'event_group' && isGroupArray(value)) {
    const subProps = field.items?.properties ?? {}
    if (!value.length) return <span className="muted">0 组</span>
    return (
      <div className="wb-list">
        {value.map((item, idx) => (
          <div key={idx} className="wb-group-card">
            <small className="mono">#{idx + 1}</small>
            {Object.entries(item).map(([sk, sv]) => (
              <div key={sk} className="wb-pair">
                <small>{subProps[sk]?.title || sk}</small>
                <AnswerItem value={sv} p={p} field={subProps[sk]} />
              </div>
            ))}
          </div>
        ))}
      </div>
    )
  }
  if (!temporal(value)) {
    if (Array.isArray(value)) return <span>{(value as string[]).join('、')}</span>
    return <span>{value === undefined ? '—' : String(value)}</span>
  }
  const text =
    'frame' in value
      ? frameLabel(value.frame)
      : frameLabel(value.start_frame) + ' – ' + frameLabel(value.end_frame)
  return (
    <button
      type="button"
      className="wb-chip mono"
      onClick={() => jump(p, value)}
      title={value.slot + ('frame' in value ? ' · 定位' : ' · 循环预览')}
    >
      {p.tracks.length > 1 && <small>{value.slot}</small>}
      {text}
    </button>
  )
}

function GroupControl({
  name,
  field,
  value,
  change,
  p,
}: ValueProps & { p: Playback }) {
  const items: GroupItem[] = isGroupArray(value) ? value : []
  const subEntries = Object.entries(field.items?.properties ?? {})
  function updateItem(idx: number, subKey: string, subVal?: AnswerValue) {
    const next = items.map((item, i) => {
      if (i !== idx) return item
      const copy = { ...item }
      if (subVal === undefined) delete copy[subKey]
      else copy[subKey] = subVal as AtomicAnswerValue
      return copy
    })
    change(next)
  }
  function addItem() {
    change([...items, {}])
  }
  function removeItem(idx: number) {
    const next = items.filter((_, i) => i !== idx)
    change(next.length ? next : undefined)
  }
  return (
    <div className="wb-list">
      {items.map((item, idx) => (
        <div key={idx} className="wb-group-card">
          <div className="wb-row">
            <strong className="mono">
              {field.title || name} #{idx + 1}
            </strong>
            <div className="spacer" />
            <button
              type="button"
              className="bare danger"
              title="移除此组"
              onClick={() => removeItem(idx)}
            >
              <Trash2 size={14} />
            </button>
          </div>
          {subEntries.map(([subKey, subSpec]) => {
            const subProps = {
              name: `${name}-${idx}-${subKey}`,
              field: subSpec,
              value: item[subKey],
              change: (v?: AnswerValue) => updateItem(idx, subKey, v),
            }
            return (
              <div key={subKey} className="wb-list">
                <small>
                  {subSpec.title || subKey}
                  {field.items?.required?.includes(subKey) && ' *'}
                </small>
                {subSpec.type === 'object' ? (
                  <TemporalControl {...subProps} p={p} active={false} />
                ) : (
                  <ValueControl {...subProps} />
                )}
              </div>
            )
          })}
        </div>
      ))}
      <button type="button" onClick={addItem}>
        <Plus size={14} />
        添加一组{field.title || name}
      </button>
    </div>
  )
}

function TemporalControl({
  name,
  field,
  value,
  change,
  p,
  active,
}: ValueProps & { p: Playback; active: boolean }) {
  const [slot, setSlot] = useState('')
  const allowed = (field.properties?.slot as SchemaField | undefined)?.enum
  const available = p.tracks.filter((t) => !allowed || allowed.includes(t.channel.slot))
  const saved = temporal(value) ? value : undefined
  const track = available.find((t) => t.channel.slot === (saved?.slot ?? slot)) ?? available[0]
  function capture(which: 'frame' | 'start' | 'end') {
    if (!track) return
    p.seek(p.time)
    const n = displayFrame(track, p.time)
    const key = track.channel.slot
    if (which === 'frame') change({ slot: key, frame: n })
    else {
      const previous = saved && 'start_frame' in saved ? saved : undefined
      change({
        slot: key,
        start_frame: which === 'start' ? n : Math.min(n, previous?.start_frame ?? n),
        end_frame: which === 'end' ? n : Math.max(n, previous?.end_frame ?? n),
      })
    }
  }
  useShortcuts((e) => {
    if (e.key.toLowerCase() !== 'm' || !active || field['x-widget'] !== 'keyframe_timestamp') return false
    capture('frame')
    return true
  })
  if (!track) return <span className="muted">样本缺少此题允许的通道</span>
  function step(n: number) {
    const point = { slot: track.channel.slot, frame: n }
    change(point)
    jump(p, point)
  }
  return (
    <>
      <div className="wb-row">
        <select
          aria-label="参考通道"
          data-testid={'channel-' + name}
          value={track.channel.slot}
          onChange={(e) => {
            setSlot(e.target.value)
            change(undefined)
          }}
        >
          {available.map((t) => (
            <option key={t.channel.slot}>{t.channel.slot}</option>
          ))}
        </select>
        {field['x-widget'] === 'keyframe_timestamp' ? (
          <button
            type="button"
            title="记录当前帧 [M]"
            data-testid={'capture-' + name}
            onClick={() => capture('frame')}
          >
            <Crosshair size={14} />
            记录当前帧 {active && <kbd>M</kbd>}
          </button>
        ) : (
          <>
            <button type="button" data-testid={'start-' + name} onClick={() => capture('start')}>
              设起点
            </button>
            <button type="button" data-testid={'end-' + name} onClick={() => capture('end')}>
              设终点
            </button>
          </>
        )}
      </div>
      {saved && (
        <div className="wb-row">
          <AnswerItem value={saved} p={p} />
          {'frame' in saved && (
            <>
              <button
                type="button"
                disabled={saved.frame <= displayFrame(track, 0)}
                title="前移一帧"
                onClick={() => step(saved.frame - 1)}
              >
                −1
              </button>
              <button
                type="button"
                disabled={saved.frame >= displayFrame(track, lastInstant(p.duration))}
                title="后移一帧"
                onClick={() => step(saved.frame + 1)}
              >
                +1
              </button>
            </>
          )}
        </div>
      )}
    </>
  )
}

type Props = {
  history: boolean
  setHistory: (show: boolean) => void
  p: Playback
  ws: Workspace
  sample: Sample
  definition: Definition
  results: Result[]
  run: StateAction
  busy: boolean
  runners: Runner[]
  draft: Answer
  setDraft: (draft: Answer) => void
  next?: () => void
}

function Diff({ a, b, p }: { a?: AnswerValue; b?: AnswerValue; p: Playback }) {
  if (a === undefined || b === undefined) return <small>有未填项</small>
  const same = equalAnswers({ v: a }, { v: b })
  let detail = same ? '一致' : '存在分歧'
  if (temporal(a) && temporal(b) && 'frame' in a && 'frame' in b) {
    if (a.slot !== b.slot) detail = '通道不同'
    else {
      const pts = p.tracks.find((t) => t.channel.slot === a.slot)!.asset.frame_times_s
      const sign = b.frame > a.frame ? '+' : ''
      detail =
        'Δ ' +
        sign +
        (b.frame - a.frame) +
        ' 帧 · ' +
        sign +
        ((pts[b.frame] - pts[a.frame]) * 1000).toFixed(1) +
        ' ms'
    }
  } else if (temporal(a) && temporal(b) && 'start_frame' in a && 'start_frame' in b) {
    if (a.slot !== b.slot) detail = '通道不同'
    else {
      const asset = p.tracks.find((t) => t.channel.slot === a.slot)!.asset
      const pts = asset.frame_times_s
      const endA = pts[a.end_frame + 1] ?? asset.media_end_s
      const endB = pts[b.end_frame + 1] ?? asset.media_end_s
      const inter = Math.max(0, Math.min(endA, endB) - Math.max(pts[a.start_frame], pts[b.start_frame]))
      const union = (endA - pts[a.start_frame]) + (endB - pts[b.start_frame]) - inter
      const iou = union > 0 ? (inter / union) * 100 : 0
      const ds = b.start_frame - a.start_frame
      const de = b.end_frame - a.end_frame
      detail =
        'tIoU ' +
        iou.toFixed(1) +
        '% · Δ起 ' +
        (ds > 0 ? '+' : '') +
        ds +
        ' · Δ终 ' +
        (de > 0 ? '+' : '') +
        de +
        ' 帧'
    }
  }
  return <strong className={'wb-verdict mono ' + (same ? 'agree' : 'disagree')}>{detail}</strong>
}

function History({ ws, results, definition, p, busy, run, load }: Props & { load: (draft: Answer) => void }) {
  const [filter, setFilter] = useState('')
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<Result>()
  const [voidTarget, setVoidTarget] = useState<Result>()
  const [voidReason, setVoidReason] = useState('')
  const humans = ws.annotators.filter((a) => a.type === 'human')
  const [voidAuthor, setVoidAuthor] = useState(humans[0]?.id ?? '')
  const authors = new Map(ws.annotators.map((a) => [a.id, a]))
  const voided = useMemo(() => voidedResultIds(ws), [ws])
  const author = (r: Result) => authors.get(r.annotator_id)!
  const when = (r: Result) => new Date(r.created_at).toLocaleString('zh-CN', { hour12: false })
  const shortWhen = (r: Result) =>
    new Date(r.created_at).toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  const comparable = results.filter((r) => isActiveCompleted(r, voided))
  const a =
    comparable.find((r) => r.id === left) ??
    comparable.find((r) => author(r).type === 'human') ??
    comparable[0]
  const b =
    comparable.find((r) => r.id === right) ??
    comparable.find((r) => author(r).type === 'ai' && r !== a) ??
    comparable.find((r) => r !== a)
  const list = results.filter((r) => !filter || filter === r.annotator_id || filter === author(r).type)

  function statusTag(r: Result) {
    const st = r.status ?? 'completed'
    if (st === 'voided') return <span className="wb-status voided">作废处置记录</span>
    if (voided.has(r.id)) return <span className="wb-status voided">已作废</span>
    if (st === 'skipped') return <span className="wb-status skipped">已跳过</span>
    return null
  }

  return (
    <div className="wb-scroll">
      {a && b && (
        <div className="wb-diff">
          <h3>
            答案对比 <small>仅比对有效提交 · 右侧减左侧</small>
          </h3>
          <div className="wb-diff-selects">
            {[a, b].map((record, i) => (
              <label key={i} className="wb-diff-picker">
                <span>{i ? '右' : '左'}</span>
                <select
                  aria-label={i ? '右侧记录' : '左侧记录'}
                  value={record.id}
                  onChange={(e) => (i ? setRight : setLeft)(e.target.value)}
                >
                  {comparable.map((r) => (
                    <option key={r.id} value={r.id}>
                      {author(r).name} · {shortWhen(r)}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          {Object.entries(definition.schema.properties).map(
            ([key, field]) =>
              (Object.hasOwn(a.answer, key) || Object.hasOwn(b.answer, key)) && (
                <div key={key} className="wb-diff-field">
                  <h4>{field.title ?? key}</h4>
                  <div className="wb-pair">
                    <AnswerItem value={a.answer[key]} p={p} field={field} />
                    <AnswerItem value={b.answer[key]} p={p} field={field} />
                  </div>
                  <Diff a={a.answer[key]} b={b.answer[key]} p={p} />
                </div>
              ),
          )}
        </div>
      )}
      <div className="wb-row">
        <h3>历史记录</h3>
        <select aria-label="筛选记录" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">全部</option>
          <option value="human">仅人工</option>
          <option value="ai">仅算法</option>
          {ws.annotators.map((a) => (
            <option value={a.id} key={a.id}>
              {a.name}
            </option>
          ))}
        </select>
      </div>
      <div className="history">
        {list.map((r) => {
          const isVoided = voided.has(r.id)
          const st = r.status ?? 'completed'
          return (
            <article key={r.id} className={isVoided || st === 'voided' ? 'wb-history-voided' : ''}>
              <div className="wb-row">
                <strong className={'wb-kind ' + author(r).type}>{author(r).name}</strong>
                {statusTag(r)}
                <small className="mono">{when(r)}</small>
              </div>
              {r.reason && (
                <div className="wb-reason">
                  {st === 'skipped' ? '跳过原因：' : st === 'voided' ? '作废说明：' : '备注：'}
                  {r.reason}
                </div>
              )}
              {(r.reference_result_ids?.length ?? 0) > 0 && (
                <small className="muted">参考标注输入：{r.reference_result_ids!.length} 条</small>
              )}
              {Object.entries(r.answer).map(([key, v]) => (
                <div key={key} className="wb-pair">
                  <small>{definition.schema.properties[key]?.title || key}</small>
                  <AnswerItem value={v} p={p} field={definition.schema.properties[key]} />
                </div>
              ))}
              <div className="wb-row">
                {r.runner && <small>{r.runner}</small>}
                <div className="spacer" />
                {st === 'completed' && (
                  <button type="button" onClick={() => load(r.answer)}>
                    载入草稿
                  </button>
                )}
                {st !== 'voided' && !isVoided && humans.length > 0 && (
                  <button
                    type="button"
                    disabled={busy}
                    title="作废此条记录（追加留痕，不物理删除）"
                    onClick={() => {
                      setVoidTarget(r)
                      setVoidReason('')
                      setVoidAuthor(humans[0]?.id ?? '')
                    }}
                  >
                    <Ban size={13} />
                    作废
                  </button>
                )}
                <button
                  type="button"
                  className="bare danger"
                  disabled={busy || st === 'voided' || isVoided}
                  title={st === 'voided' || isVoided ? '作废留痕须保留' : '删除记录'}
                  aria-label="删除记录"
                  onClick={() => setConfirmDelete(r)}
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </article>
          )
        })}
        {!list.length && <p className="muted">没有对应记录</p>}
      </div>
      {voidTarget && (
        <Dialog title="作废标注记录（不可变留痕）" close={() => setVoidTarget(undefined)}>
          <form
            onSubmit={async (e) => {
              e.preventDefault()
              if (!voidReason.trim() || !voidAuthor || busy) return
              const id = voidTarget.id
              const ok = await run(
                () => post('results/' + id + '/void', { annotator_id: voidAuthor, reason: voidReason.trim() }),
                '已追加作废处置记录',
              )
              if (ok) setVoidTarget(undefined)
            }}
          >
            <div className="manage-dialog-body">
              <p>
                作废后原记录将永久保留以供已有交付清单追溯，后续默认导出与统计将不再选中它。
              </p>
              <label>
                执行作废的人工标注员
                <select value={voidAuthor} onChange={(e) => setVoidAuthor(e.target.value)}>
                  {humans.map((h) => (
                    <option key={h.id} value={h.id}>
                      {h.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                作废原因（必填）
                <textarea
                  rows={2}
                  required
                  placeholder="例如：帧号偏移或口径理解有误，需重新标注"
                  value={voidReason}
                  onChange={(e) => setVoidReason(e.target.value)}
                />
              </label>
            </div>
            <div className="manage-dialog-foot">
              <button type="button" onClick={() => setVoidTarget(undefined)}>
                取消
              </button>
              <button className="danger" disabled={busy || !voidReason.trim()}>
                确认作废
              </button>
            </div>
          </form>
        </Dialog>
      )}
      {confirmDelete && (
        <Dialog title="删除标注记录" close={() => setConfirmDelete(undefined)}>
          <div className="manage-dialog-body">
            <p>
              确认删除「{author(confirmDelete).name}」在{' '}
              <span className="mono">{when(confirmDelete)}</span> 提交的标注记录？如已被作废记录或交付清单引用，将拒绝删除以保证可追溯性。
            </p>
          </div>
          <div className="manage-dialog-foot">
            <button type="button" onClick={() => setConfirmDelete(undefined)}>
              取消
            </button>
            <button
              type="button"
              className="danger"
              disabled={busy}
              onClick={async () => {
                const id = confirmDelete.id
                setConfirmDelete(undefined)
                await run(() => remove('results/' + id), '记录已删除')
              }}
            >
              确认删除
            </button>
          </div>
        </Dialog>
      )}
    </div>
  )
}

function preference(key: string) {
  const [value, setValue] = useState(() => sessionStorage.getItem(key) ?? '')
  function change(id: string) {
    sessionStorage.setItem(key, id)
    setValue(id)
  }
  return [value, change] as const
}

export function Inspector(props: Props) {
  const { sample, definition, ws, busy, results, run, draft, setDraft, runners, p, next } = props
  const { history, setHistory } = props
  const [human, setHuman] = preference('tdp-human')
  const [ai, setAi] = preference('tdp-ai')
  const [algorithm, setAlgorithm] = preference('tdp-runner')
  const [advance, setAdvance] = preference('tdp-next')
  const [draftFromRunner, setDraftFromRunner] = useState('')
  const [refIds, setRefIds] = useState<string[]>([])
  const [skipModal, setSkipModal] = useState(false)
  const [skipReason, setSkipReason] = useState('')
  const humans = ws.annotators.filter((a) => a.type === 'human')
  const bots = ws.annotators.filter((a) => a.type === 'ai')
  const humanId = humans.find((a) => a.id === human)?.id ?? humans[0]?.id
  const aiId = bots.find((a) => a.id === ai)?.id ?? bots[0]?.id
  const runner = runners.find((r) => r.id === algorithm) ?? runners[0]
  const entries = Object.entries(definition.schema.properties)
  const [choice, setChoice] = useState(entries.find(([, f]) => f.enum)?.[0])
  const [capture, setCapture] = useState(entries.find(([, f]) => f['x-widget'] === 'keyframe_timestamp')?.[0])
  const voided = useMemo(() => voidedResultIds(ws), [ws])
  const availableRefs = useMemo(
    () => ws.results.filter((r) => r.sample_id === sample.id && isActiveCompleted(r, voided)).reverse(),
    [ws.results, sample.id, voided],
  )
  const activeRefIds = refIds.filter((id) => availableRefs.some((r) => r.id === id))
  const defNames = useMemo(() => new Map(ws.definitions.map((d) => [d.id, d.name])), [ws.definitions])
  const authorNames = useMemo(() => new Map(ws.annotators.map((a) => [a.id, a.name])), [ws.annotators])

  function field(key: string, value?: AnswerValue) {
    const updated = { ...draft, [key]: value as AnswerValue }
    if (value === undefined) delete updated[key]
    setDraft(updated)
  }
  const base = { sample_id: sample.id, definition_id: definition.id, expected_revision: sample.revision }
  const ready =
    !!humanId && !busy && (definition.schema.required ?? []).every((key) => Object.hasOwn(draft, key)) &&
    entries.every(([key, spec]) => {
      const rows = draft[key]
      return spec['x-widget'] !== 'spatial_observations' || rows === undefined ||
        (Array.isArray(rows) && rows.length >= (spec.minItems ?? 0) && rows.length <= (spec.maxItems ?? 512))
    })
  async function save() {
    if (!ready) return
    if (
      await run(
        () => post('results', { ...base, annotator_id: humanId, status: 'completed', answer: draft }),
        '人工标注已保存',
      )
    ) {
      setDraft({})
      setDraftFromRunner('')
      if (advance && next) next()
    }
  }
  async function submitSkip() {
    if (!humanId || !skipReason.trim() || busy) return
    if (
      await run(
        () =>
          post('results', {
            ...base,
            annotator_id: humanId,
            status: 'skipped',
            answer: {},
            reason: skipReason.trim(),
          }),
        '已记录跳过处置',
      )
    ) {
      setSkipModal(false)
      setSkipReason('')
      setDraft({})
      setDraftFromRunner('')
      if (advance && next) next()
    }
  }
  async function generateDraft() {
    if (!runner || runner.configured === false || busy) return
    let out: { draft: Answer; runner: string } | undefined
    const ok = await run(async () => {
      out = await post<{ draft: Answer; runner: string }>('run/draft', {
        ...base,
        runner: runner.id,
        reference_result_ids: activeRefIds,
        save_as_result: false,
      })
    }, '已载入算法预标注草稿（未保存）')
    if (ok && out) {
      setDraft(out.draft)
      setDraftFromRunner(runner.name)
    }
  }

  useShortcuts((e) => {
    if (history) return false
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      void save()
      return true
    }
    if (!choice || !/^[1-8]$/.test(e.key)) return false
    const option = definition.schema.properties[choice].enum?.[Number(e.key) - 1]
    if (option === undefined) return false
    field(choice, option)
    return true
  })
  return (
    <>
      <div className="wb-tabs">
        <button aria-pressed={!history} onClick={() => setHistory(false)}>
          标注作答
        </button>
        <button aria-pressed={history} data-testid="history-tab" onClick={() => setHistory(true)}>
          人机对比与历史 <span className="mono">{results.length}</span>
        </button>
      </div>
      {history ? (
        <History
          {...props}
          load={(d) => {
            setDraft(d)
            setDraftFromRunner('')
            setHistory(false)
          }}
        />
      ) : (
        <form
          className="wb-form"
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          <div className="wb-scroll">
            {draftFromRunner && (
              <div className="wb-draft-banner" role="status">
                <span>预标注草稿（{draftFromRunner}，未保存）</span>
                <button
                  type="button"
                  className="bare"
                  title="清空草稿标记"
                  onClick={() => setDraftFromRunner('')}
                >
                  <X size={13} />
                </button>
              </div>
            )}
            <details className="wb-guidelines" open>
              <summary>判别规范与定义契约</summary>
              {definition.input_contract && (
                <div className="wb-contract-block">
                  <strong>题目契约</strong>
                  {definition.input_contract}
                </div>
              )}
              <div className={definition.input_contract ? 'wb-contract-block' : ''}>
                {definition.input_contract && <strong>判决规则</strong>}
                {definition.guidelines}
              </div>
              {definition.answer_contract && (
                <div className="wb-contract-block">
                  <strong>答案契约</strong>
                  {definition.answer_contract}
                </div>
              )}
              {(definition.constraints?.length ?? 0) > 0 && (
                <div className="wb-contract-block">
                  <strong>自动合法性校验</strong>
                  {definition.constraints!.map((c, idx) => (
                    <div key={idx} className="mono">
                      • {c.kind}: {c.fields.join(' → ')}
                    </div>
                  ))}
                </div>
              )}
            </details>
            {entries.map(([name, spec]) => {
              const c = { name, field: spec, value: draft[name], change: (v?: AnswerValue) => field(name, v) }
              const activate = () => {
                if (spec.enum) setChoice(name)
                if (spec['x-widget'] === 'keyframe_timestamp') setCapture(name)
              }
              return (
                <section key={name} className="wb-field" onFocus={activate} onClick={activate}>
                  <div className="wb-row">
                    <h3>{spec.title || name}</h3>
                    {!definition.schema.required?.includes(name) && <small>选填</small>}
                    <div className="spacer" />
                    {Object.hasOwn(draft, name) && (
                      <button type="button" className="bare" title="清空此项" onClick={() => field(name)}>
                        <X size={14} />
                      </button>
                    )}
                  </div>
                  {spec.description && <small>{spec.description}</small>}
                  {spec['x-widget'] === 'spatial_observations' ? (
                    <SpatialControl {...c} p={p} limit={spec.maxItems} minimum={spec.minItems} />
                  ) : spec['x-widget'] === 'event_group' ? (
                    <GroupControl {...c} p={p} />
                  ) : spec.type === 'object' ? (
                    <TemporalControl {...c} p={p} active={capture === name} />
                  ) : (
                    <ValueControl {...c} />
                  )}
                </section>
              )
            })}
          </div>
          <div className="wb-actions">
            <div className="wb-row">
              <select
                aria-label="人工标注员"
                data-testid="annotator-select"
                value={humanId ?? ''}
                onChange={(e) => setHuman(e.target.value)}
              >
                {humans.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
                {!humans.length && <option value="">先创建人工标注员</option>}
              </select>
              <button
                type="button"
                data-testid="skip-sample"
                title="记录跳过原因（不抹除他人有效结果）"
                disabled={busy || !humanId}
                onClick={() => {
                  setSkipReason('')
                  setSkipModal(true)
                }}
              >
                <SkipForward size={14} />
                跳过
              </button>
              <button
                type="submit"
                className="primary"
                title="保存人工标注 [Ctrl+Enter]"
                data-testid="human-submit"
                disabled={!ready}
              >
                <Save size={14} />
                保存人工标注
              </button>
            </div>
            <label className="wb-row">
              <input
                type="checkbox"
                checked={!!advance}
                onChange={(e) => setAdvance(e.target.checked ? '1' : '')}
              />
              保存后进入下一样本
            </label>
            {availableRefs.length > 0 && (
              <details className="wb-ref-picker">
                <summary>
                  参考标注输入（已选 {activeRefIds.length} / {availableRefs.length}）
                </summary>
                <div className="wb-ref-list">
                  {availableRefs.map((r) => (
                    <label key={r.id}>
                      <input
                        type="checkbox"
                        checked={activeRefIds.includes(r.id)}
                        onChange={(e) =>
                          setRefIds((prev) =>
                            e.target.checked ? [...prev, r.id] : prev.filter((x) => x !== r.id),
                          )
                        }
                      />
                      <span>
                        {defNames.get(r.definition_id) ?? '定义'} · {authorNames.get(r.annotator_id) ?? '标注员'}
                      </span>
                    </label>
                  ))}
                </div>
              </details>
            )}
            <div className="wb-execution">
              <div className="wb-row">
                <Cpu size={15} />
                <select aria-label="算法标注员" value={aiId ?? ''} onChange={(e) => setAi(e.target.value)}>
                  {bots.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                  {!bots.length && <option value="">先创建算法标注员</option>}
                </select>
                <select
                  aria-label="算法执行器"
                  value={runner?.id ?? ''}
                  onChange={(e) => setAlgorithm(e.target.value)}
                >
                  {runners.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="wb-execution-btns">
                <button
                  type="button"
                  data-testid="run-draft"
                  title="调用执行器生成预标注草稿（不直接保存，人工核对后提交）"
                  disabled={busy || !runner || runner.configured === false}
                  onClick={() => void generateDraft()}
                >
                  <Sparkles size={13} />
                  生成草稿
                </button>
                <button
                  type="button"
                  data-testid="mock-run"
                  aria-label="运行算法"
                  title={runner?.configured === false ? '请先在执行器页面配置' : '运行算法并保存为算法结果'}
                  disabled={busy || !aiId || !runner || runner.configured === false}
                  onClick={() =>
                    run(
                      () =>
                        post('run', {
                          ...base,
                          annotator_id: aiId,
                          runner: runner.id,
                          reference_result_ids: activeRefIds,
                        }),
                      '算法结果已保存',
                    )
                  }
                >
                  运行算法
                </button>
              </div>
            </div>
            {runner?.configured === false && <small>请在“导出与执行器”配置算法地址</small>}
          </div>
          {skipModal && (
            <Dialog title="跳过当前样本" close={() => setSkipModal(false)}>
              <div className="manage-dialog-body">
                <p>
                  跳过作为一条正式处置结果写入，不会覆盖或抹除其他标注员已提交的有效结果。
                </p>
                <label>
                  跳过原因（必填）
                  <textarea
                    rows={2}
                    required
                    placeholder="例如：画面模糊 / 遮挡 / 不包含有效动作"
                    value={skipReason}
                    onChange={(e) => setSkipReason(e.target.value)}
                  />
                </label>
              </div>
              <div className="manage-dialog-foot">
                <button type="button" onClick={() => setSkipModal(false)}>
                  取消
                </button>
                <button
                  type="button"
                  className="primary"
                  disabled={busy || !skipReason.trim()}
                  onClick={() => void submitSkip()}
                >
                  确认跳过
                </button>
              </div>
            </Dialog>
          )}
        </form>
      )}
    </>
  )
}
