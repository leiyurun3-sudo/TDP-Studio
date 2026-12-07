import { useEffect, useMemo, useState } from 'react'
import {
  ArrowRight,
  BookmarkCheck,
  Check,
  Copy,
  Cpu,
  Download,
  Pencil,
  Plus,
  Trash2,
  X,
} from 'lucide-react'
import { Dialog } from './ManagementDialog'
import {
  api,
  datasetDefinitions,
  download,
  patch,
  post,
  put,
  remove,
  response,
  voidedResultIds,
  type Annotator,
  type DeliveryManifest,
  type ManagementProps,
  type Runner,
} from './model'
import './reports.css'

type Coverage = {
  definition_id: string
  spatial_review?: {
    manual_observations: number; algorithm_observations: number; paired_answers: number
    shared: number; manual_only: number; algorithm_only: number; attribute_mismatches: number
    point_pairs: number; mean_point_error_px: number | null; box_pairs: number; mean_box_iou: number | null
  } | null
  samples: number
  human_samples: number
  ai_samples: number
  human_results: number
  ai_results: number
  agreement_rate: number | null
  class_pairs: number
  keyframe_pairs: number
  mae_frames: number | null
  mae_ms: number | null
  segment_pairs: number
  mean_iou: number | null
  first_pending_sample_id: string | null
  label_counts: Record<string, Record<string, number>>
}
type Stats = {
  dataset_id?: string | null
  assets: number
  clips: number
  datasets: number
  samples: number
  results: number
  disposition_counts?: {
    active_completed: number
    skipped: number
    voided_records: number
    voided_targets: number
  }
  disposition_by_definition?: Record<string, { skipped_samples: number; voided_targets: number }>
  agreement_rate: number | null
  class_pairs: number
  segment_pairs: number
  mean_iou: number | null
  annotator_counts: Record<string, number>
  definitions: Coverage[]
}
const percent = (n: number | null) => (n == null ? '—' : (100 * n).toFixed(1) + '%')
type Bar = { name: string; count: number; type?: string }
function Bars({ items }: { items: Bar[] }) {
  const max = items.reduce((n, item) => Math.max(n, item.count), 1)
  return (
    <div className="report-bars">
      {!items.length && <p className="muted">暂无记录</p>}
      {items.map((item, i) => (
        <div key={i} title={item.name}>
          <span>{item.name}</span>
          <svg height="8" aria-hidden="true">
            <rect height="8" width="100%" fill="var(--bg-subtle)" />
            <rect
              height="8"
              width={(item.count / max) * 100 + '%'}
              fill={'var(--' + (item.type ?? 'accent') + ')'}
            />
          </svg>
          <b className="mono">{item.count}</b>
        </div>
      ))}
    </div>
  )
}

export function Reports({ ws, openSample }: Pick<ManagementProps, 'ws' | 'openSample'>) {
  const [datasetFilter, setDatasetFilter] = useState('')
  const [stats, setStats] = useState<Stats>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [selected, setSelected] = useState('')
  const activeDataset = ws.datasets.some((d) => d.id === datasetFilter) ? datasetFilter : ''
  useEffect(() => {
    const ctl = new AbortController()
    setError('')
    const query = activeDataset ? 'stats?' + new URLSearchParams({ dataset_id: activeDataset }) : 'stats'
    api<Stats>(query, { signal: ctl.signal })
      .then(setStats)
      .catch((e) => {
        if (!ctl.signal.aborted) setError(e.message)
      })
    return () => ctl.abort()
  }, [ws, activeDataset, attempt])
  if (error) return <section className="shell-empty" role="alert"><p>{error}</p><button onClick={() => setAttempt(n => n + 1)}>重新加载统计</button></section>
  if (!stats) return <p className="shell-empty">正在计算覆盖率…</p>
  const distributions = stats.definitions.filter((d) => Object.keys(d.label_counts).length)
  const dist = distributions.find((d) => d.definition_id === selected) ?? distributions[0]
  const task = ws.definitions.find((d) => d.id === dist?.definition_id)
  const dsName = (id?: string | null) => (id ? ws.datasets.find((d) => d.id === id)?.name : '全局跨数据集')
  const disp = stats.disposition_counts
  return (
    <div className="report-page">
      <div className="report-line">
        <h1>评估与统计</h1>
        <div className="spacer" />
        <label className="report-line">
          <span className="muted">数据集范围</span>
          <select
            aria-label="按数据集筛选统计"
            data-testid="stats-dataset-filter"
            value={activeDataset}
            onChange={(e) => setDatasetFilter(e.target.value)}
          >
            <option value="">全部数据集</option>
            {ws.datasets.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="report-counts">
        {[
          ['原始素材', stats.assets],
          ['素材视图 / 切片', stats.clips],
          ['数据集 / 样本', stats.datasets + ' / ' + stats.samples],
          [
            '有效标注记录',
            disp && (disp.skipped > 0 || disp.voided_targets > 0)
              ? `${stats.results}（跳过 ${disp.skipped} · 作废 ${disp.voided_targets}）`
              : stats.results,
          ],
          ['人机分类一致率', percent(stats.agreement_rate)],
        ].map(([label, n]) => (
          <div key={label}>
            <span>{label}</span>
            <strong className="mono">{n}</strong>
          </div>
        ))}
      </div>
      <section className="report-panel">
        <h2>任务覆盖率与人机对比</h2>
        <p className="muted">
          覆盖率按样本去重。每个样本、每项任务取最近的人工和算法答案，逐字段比较。帧误差与区间 tIoU 仅统计同机位配对。横线表示暂无可比较答案。
        </p>
        <div className="report-table">
          <table>
            <thead>
              <tr>
                {[
                  '任务 / 数据集',
                  '人工覆盖',
                  '算法覆盖',
                  '记录',
                  '分类一致率',
                  '关键帧 MAE',
                  '区间 tIoU',
                  '待人工标注',
                ].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {stats.definitions.map((d) => {
                const def = ws.definitions.find((f) => f.id === d.definition_id)
                return (
                  <tr key={d.definition_id}>
                    <td>
                      <b>
                        {def?.name} · {def?.version}
                      </b>
                      <small>{dsName(def?.dataset_id)}</small>
                    </td>
                    {[d.human_samples, d.ai_samples].map((n, i) => (
                      <td key={i}>
                        <span className="mono">
                          {n}/{d.samples} · {percent(d.samples ? n / d.samples : null)}
                        </span>
                        <progress
                          max={d.samples || 1}
                          value={n}
                          style={{ accentColor: i ? 'var(--ai)' : 'var(--human)' }}
                        />
                      </td>
                    ))}
                    <td className="mono">{d.ai_results + d.human_results}</td>
                    <td className="mono">
                      {percent(d.agreement_rate)}
                      {d.class_pairs > 0 && <small>{d.class_pairs} 对</small>}
                    </td>
                    <td className="mono">
                      {d.mae_frames == null
                        ? '—'
                        : d.mae_frames.toFixed(2) + ' 帧 / ' + d.mae_ms?.toFixed(2) + ' ms'}
                    </td>
                    <td className="mono">
                      {percent(d.mean_iou)}
                      {d.segment_pairs > 0 && <small>{d.segment_pairs} 对</small>}
                    </td>
                    <td>
                      <button
                        data-testid={'pending-' + d.definition_id}
                        disabled={!d.first_pending_sample_id}
                        onClick={() => {
                          if (!def || !d.first_pending_sample_id) return
                          const pendingSample = ws.samples.find((s) => s.id === d.first_pending_sample_id)
                          const targetDs =
                            activeDataset ||
                            def.dataset_id ||
                            pendingSample?.dataset_id ||
                            ws.datasets.find((ds) => (ds.sample_ids ?? []).includes(d.first_pending_sample_id!))
                              ?.id ||
                            ''
                          openSample(d.first_pending_sample_id, targetDs, def.id)
                        }}
                      >
                        {d.first_pending_sample_id ? (
                          <>
                            <b className="mono">{d.samples - d.human_samples}</b> 去标注{' '}
                            <ArrowRight size={14} />
                          </>
                        ) : d.samples ? (
                          '已完成'
                        ) : (
                          '无样本'
                        )}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </section>
      {stats.definitions.some(d => d.spatial_review) && (
        <section className="report-panel" aria-label="空间标注质检">
          <h2>空间标注质检</h2>
          <p className="muted">按同一样本、字段、机位、原片帧和对象编号配对。位置误差按原片像素计算，框重叠率按面积计算。两项均只计入类别与可见性一致的可见对象。</p>
          <div className="report-table"><table><thead><tr>
            {['任务','人工 / 算法观测','配对答案','同帧同对象','仅人工 / 仅算法¹','属性分歧','点平均距离','框平均 IoU'].map(h => <th key={h}>{h}</th>)}
          </tr></thead><tbody>{stats.definitions.map(d => {
            const r = d.spatial_review
            if (!r) return null
            return <tr key={d.definition_id}>
              <td>{ws.definitions.find(v => v.id === d.definition_id)?.name}</td>
              <td>{r.manual_observations} / {r.algorithm_observations}</td>
              <td>{r.paired_answers}</td><td>{r.shared}</td><td>{r.manual_only} / {r.algorithm_only}</td>
              <td>{r.attribute_mismatches}</td>
              <td>{r.mean_point_error_px == null ? '—' : r.mean_point_error_px.toFixed(2) + ' px'} <small>{r.point_pairs} 对</small></td>
              <td>{percent(r.mean_box_iou)} <small>{r.box_pairs} 对</small></td>
            </tr>
          })}</tbody></table></div>
          <small className="muted">¹ 仅统计双方均填写了该字段的答案。相同对象编号须由标注规范约定。</small>
        </section>
      )}
      <div className="report-grid">
        <section className="report-panel">
          <div className="report-line">
            <h2>标注员产出</h2>
            <div className="spacer" />
            <span className="report-legend">
              <i style={{ background: 'var(--human)' }} />
              人工
            </span>
            <span className="report-legend">
              <i style={{ background: 'var(--ai)' }} />
              算法
            </span>
          </div>
          <Bars
            items={ws.annotators.map((a) => ({
              name: a.name,
              type: a.type,
              count: stats.annotator_counts[a.id] ?? 0,
            }))}
          />
        </section>
        <section className="report-panel">
          <div className="report-line">
            <h2>标签分布</h2>
            {dist && (
              <select
                aria-label="标签分布任务"
                value={dist.definition_id}
                onChange={(e) => setSelected(e.target.value)}
              >
                {distributions.map(({ definition_id: id }) => {
                  const def = ws.definitions.find((d) => d.id === id)
                  return (
                    <option key={id} value={id}>
                      {dsName(def?.dataset_id)} / {def?.name} · {def?.version}
                    </option>
                  )
                })}
              </select>
            )}
          </div>
          <Bars
            items={Object.entries(dist?.label_counts ?? {}).flatMap(([key, counts]) =>
              Object.entries(counts).map(([label, count]) => ({
                name: (task?.schema.properties[key]?.title ?? key) + ' · ' + label,
                count,
              })),
            )}
          />
          <p className="muted">包含历史提交。多选题中，每个已选标签各计一次。</p>
        </section>
      </div>
    </div>
  )
}

type ExportProps = ManagementProps & { runners: Runner[] }

function Producers({ ws, runners, busy, run }: ExportProps) {
  const [name, setName] = useState('')
  const [kind, setKind] = useState('human')
  const [editing, setEditing] = useState('')
  const [rename, setRename] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<Annotator>()
  const savedURL = runners.find((r) => r.id === 'http_webhook')?.url ?? ''
  const [url, setUrl] = useState(savedURL)
  const [urlError, setUrlError] = useState('')
  useEffect(() => {
    setUrl(savedURL)
    setUrlError('')
  }, [savedURL])
  async function saveRename(id: string) {
    if (busy || !rename.trim()) return
    if (await run(() => patch('annotators/' + id, { name: rename.trim() }), '已修改名称')) setEditing('')
  }
  function validateUrl(raw: string) {
    const clean = raw.trim()
    if (!clean) return ''
    try {
      const parsed = new URL(clean)
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return '仅支持 http:// 或 https:// 协议地址'
      }
      if (parsed.search || parsed.hash || parsed.username || parsed.password) {
        return '请使用不含凭据、查询参数或锚点的地址'
      }
      return ''
    } catch {
      return '请输入合法的 HTTP(S) 地址，例如 http://127.0.0.1:8765/predict'
    }
  }
  return (
    <div className="report-grid">
      <section className="report-panel">
        <h2>标注员</h2>
        <p className="muted">人工与算法分别以标注员身份提交答案。平台登录账号独立管理。</p>
        <form
          className="report-line"
          onSubmit={async (e) => {
            e.preventDefault()
            if (await run(() => post('annotators', { name: name.trim(), type: kind }), '已创建标注员'))
              setName('')
          }}
        >
          <input
            aria-label="标注员名称"
            placeholder="标注员名称"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={200}
          />
          <select aria-label="新标注员类型" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="human">人工</option>
            <option value="ai">算法</option>
          </select>
          <button disabled={busy || !name.trim()}>
            <Plus size={15} />
            添加
          </button>
        </form>
        {ws.annotators.map((a) => (
          <div key={a.id} className="report-line producer">
            <span className={'author-kind ' + a.type}>{a.type === 'human' ? '人工' : '算法'}</span>
            {editing === a.id ? (
              <>
                <input
                  autoFocus
                  aria-label="修改标注员名称"
                  maxLength={200}
                  value={rename}
                  onChange={(e) => setRename(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      void saveRename(a.id)
                    } else if (e.key === 'Escape') {
                      setEditing('')
                    }
                  }}
                />
                <button
                  aria-label="保存名称"
                  disabled={busy || !rename.trim()}
                  onClick={() => void saveRename(a.id)}
                >
                  <Check size={15} />
                </button>
                <button aria-label="取消" onClick={() => setEditing('')}>
                  <X size={15} />
                </button>
              </>
            ) : (
              <>
                <span>{a.name}</span>
                <div className="spacer" />
                <button
                  className="bare"
                  aria-label="改名"
                  disabled={busy}
                  onClick={() => {
                    setEditing(a.id)
                    setRename(a.name)
                  }}
                >
                  <Pencil size={14} />
                </button>
                <button
                  className="bare danger"
                  aria-label="删除标注员"
                  disabled={busy}
                  onClick={() => setConfirmDelete(a)}
                >
                  <Trash2 size={15} />
                </button>
              </>
            )}
          </div>
        ))}
      </section>
      <section className="report-panel">
        <h2>算法执行器</h2>
        {runners.map((r) => (
          <div key={r.id} className="runner">
            <div className="report-line">
              <Cpu size={15} />
              <b>{r.name}</b>
              <code>{r.id}</code>
              <span className="spacer" />
              <span className="muted">{r.configured ? '可用' : '待配置'}</span>
            </div>
            {r.id === 'mock' && <p className="muted">按题目约束生成固定答案，用于检查标注和导出流程。</p>}
            {r.id === 'http_webhook' && (
              <>
                <p className="muted">
                  运行时发送当前样本、任务定义和媒体引用。默认可用本机地址，外部 HTTPS
                  域名需由启动者配置。留空保存可停用。
                </p>
                <form
                  className="report-line"
                  noValidate
                  onSubmit={(e) => {
                    e.preventDefault()
                    const msg = validateUrl(url)
                    setUrlError(msg)
                    if (msg) return
                    void run(() => put('runners/' + r.id, { url: url.trim() }), '执行器配置已保存')
                  }}
                >
                  <input
                    type="text"
                    inputMode="url"
                    aria-label="HTTP 执行器 URL"
                    value={url}
                    placeholder="http://127.0.0.1:8765/predict"
                    onChange={(e) => {
                      setUrl(e.target.value)
                      if (urlError) setUrlError(validateUrl(e.target.value))
                    }}
                  />
                  <button disabled={busy}>保存地址</button>
                </form>
                {urlError && (
                  <small className="runner-error" role="alert">
                    {urlError}
                  </small>
                )}
              </>
            )}
          </div>
        ))}
      </section>
      {confirmDelete && (
        <Dialog title="删除标注员" close={() => setConfirmDelete(undefined)}>
          <div className="manage-dialog-body">
            <p>
              确认删除标注员「{confirmDelete.name}」？如已有标注记录引用，工作台会列出引用并保留该标注员。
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
                await run(() => remove('annotators/' + id), '已删除标注员')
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

// React escapes field names and text values, including strings from imported data.
function Highlight({ text }: { text: string }) {
  const pieces = text.split(/("(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|\btrue\b|\bfalse\b|\bnull\b)/gi)
  return (
    <>
      {pieces.map((part, i) => {
        if (i % 2 === 0) return part
        const color =
          part[0] !== '"' ? 'literal' : pieces[i + 1]?.trimStart().startsWith(':') ? 'key' : 'string'
        return (
          <span key={i} className={'syntax-' + color}>
            {part}
          </span>
        )
      })}
    </>
  )
}
type Preview = { query: string; format: string; content: string; counts: string[]; file: Blob }

function parseCsv(text: string, maxRows = 31): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false
  for (let i = 0; i < text.length && rows.length < maxRows; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"'
        i++
      } else if (ch === '"') quoted = false
      else cell += ch
    } else if (ch === '"') quoted = true
    else if (ch === ',') {
      row.push(cell)
      cell = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      row.push(cell)
      if (row.some((c) => c !== '')) rows.push(row)
      row = []
      cell = ''
    } else cell += ch
  }
  if ((cell !== '' || row.length > 0) && rows.length < maxRows) {
    row.push(cell)
    if (row.some((c) => c !== '')) rows.push(row)
  }
  return rows
}

const selectionLabels: Record<string, string> = {
  all: '全部有效结果',
  latest_per_sample: '每样本最新有效',
  latest_per_annotator: '每样本每标注员最新',
}

function ExportForm({ ws, dataset, notify, selectDataset, run, busy }: ExportProps) {
  const [def, setDef] = useState('')
  const [producer, setProducer] = useState('')
  const [selection, setSelection] = useState<'all' | 'latest_per_sample' | 'latest_per_annotator'>('all')
  const [splitGroupBy, setSplitGroupBy] = useState<'none' | 'source_asset'>('none')
  const [includeSkipped, setIncludeSkipped] = useState(false)
  const [includeVoided, setIncludeVoided] = useState(false)
  const [format, setFormat] = useState('json')
  const [clocks, setClocks] = useState(false)
  const [csvTable, setCsvTable] = useState(true)
  const [result, setResult] = useState<Preview>()
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [deliveryModal, setDeliveryModal] = useState(false)
  const [deliveryName, setDeliveryName] = useState('')
  const [deliveryNote, setDeliveryNote] = useState('')
  const params = new URLSearchParams({
    format,
    include_clock: String(clocks),
    selection,
    include_skipped: String(includeSkipped),
    include_voided: String(includeVoided),
    split_group_by: splitGroupBy,
  })
  if (dataset) params.set('dataset_id', dataset.id)
  if (def) params.set('definition_id', def)
  if (producer === 'ai' || producer === 'human') params.set('annotator_type', producer)
  else if (producer) params.set('annotator_id', producer)
  const query = params.toString()
  useEffect(() => {
    const ctl = new AbortController()
    setError('')
    if (dataset)
      response('export?' + query, { signal: ctl.signal })
        .then(async (res) => {
          const content = format === 'json' ? JSON.stringify(await res.json(), null, 2) : await res.text()
          const counts = ['Sample', 'Clip', 'Asset', 'Result'].map(
            (k) => res.headers.get('X-' + k + '-Count') ?? '—',
          )
          const file = new Blob([format === 'csv' ? '\ufeff' : '', content], {
            type: res.headers.get('Content-Type') ?? 'text/plain',
          })
          if (!ctl.signal.aborted) setResult({ query, format, content, counts, file })
        })
        .catch((err) => {
          if (!ctl.signal.aborted) setError(err.message)
        })
    else setResult(undefined)
    return () => ctl.abort()
  }, [query, ws, format, dataset, attempt])
  const stale = result?.query !== query
  const data = !error && result?.query === query ? result : undefined
  const shown = data ?? result
  const limit = 14000
  const preview = useMemo(() => {
    const text = shown?.content.slice(0, limit) ?? ''
    return shown?.format === 'csv' ? text : <Highlight text={text} />
  }, [shown])
  const csvRows = useMemo(
    () => (shown?.format === 'csv' && csvTable ? parseCsv(shown.content, 31) : []),
    [shown, csvTable],
  )
  const scopedDefs = datasetDefinitions(ws, dataset?.id)

  async function saveDelivery() {
    if (!dataset || !deliveryName.trim() || busy) return
    const payload: Record<string, unknown> = {
      name: deliveryName.trim(),
      note: deliveryNote.trim(),
      dataset_id: dataset.id,
      selection,
      include_skipped: includeSkipped,
      include_voided: includeVoided,
      split_group_by: splitGroupBy,
    }
    if (def) payload.definition_id = def
    if (producer === 'ai' || producer === 'human') payload.annotator_type = producer
    else if (producer) payload.annotator_id = producer
    if (await run(() => post('deliveries', payload), '交付清单已固化保存')) {
      setDeliveryModal(false)
      setDeliveryName('')
      setDeliveryNote('')
    }
  }

  return (
    <div className="export-grid">
      <section className="report-panel export-controls">
        <h2>筛选范围与导出策略</h2>
        <label>
          数据集
          <select
            value={dataset?.id ?? ''}
            data-testid="dataset-select"
            onChange={(e) => {
              setDef('')
              selectDataset(e.target.value)
            }}
          >
            {ws.datasets.map((d) => (
              <option value={d.id} key={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          标注定义
          <select data-testid="export-definition" value={def} onChange={(e) => setDef(e.target.value)}>
            <option value="">全部定义</option>
            {scopedDefs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} · {d.version}
                {!d.dataset_id ? '（全局）' : ''}
              </option>
            ))}
          </select>
        </label>
        <label>
          标注员
          <select data-testid="export-author" value={producer} onChange={(e) => setProducer(e.target.value)}>
            <option value="">全部标注员</option>
            <option value="human">仅人工</option>
            <option value="ai">仅算法</option>
            {ws.annotators.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          结果选取策略
          <select
            aria-label="结果选取策略"
            value={selection}
            onChange={(e) => setSelection(e.target.value as typeof selection)}
          >
            {Object.entries(selectionLabels).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          训练划分防泄漏分组
          <select
            aria-label="防泄漏分组"
            value={splitGroupBy}
            onChange={(e) => setSplitGroupBy(e.target.value as typeof splitGroupBy)}
          >
            <option value="none">不分组</option>
            <option value="source_asset">按源素材分组（同原片不跨集合泄漏）</option>
          </select>
        </label>
        <label>
          导出格式
          <select data-testid="export-format" value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="json">JSON · 完整清单</option>
            <option value="jsonl">JSONL · 每样本一行</option>
            <option value="csv">CSV · 扁平汇总</option>
          </select>
        </label>
        <label className="report-line">
          <input type="checkbox" checked={clocks} onChange={(e) => setClocks(e.target.checked)} />
          包含逐帧 PTS 时钟表
        </label>
        <label className="report-line">
          <input
            type="checkbox"
            checked={includeSkipped}
            onChange={(e) => setIncludeSkipped(e.target.checked)}
          />
          包含已跳过处置记录
        </label>
        <label className="report-line">
          <input
            type="checkbox"
            checked={includeVoided}
            onChange={(e) => setIncludeVoided(e.target.checked)}
          />
          包含已作废记录（审计用）
        </label>
        <p className="muted">导出文件通过摘要引用原始视频。跨设备使用时请另附对应媒体。</p>
        <button
          className="primary"
          disabled={!data}
          data-testid="export-json"
          onClick={() => {
            if (data) download((dataset?.name ?? 'dataset') + '.' + format, data.file)
          }}
        >
          <Download size={16} />
          下载 {format.toUpperCase()}
        </button>
        <button
          type="button"
          disabled={!data || busy}
          data-testid="save-delivery"
          onClick={() => {
            setDeliveryName((dataset?.name ?? '交付') + ' · 基线清单')
            setDeliveryNote('')
            setDeliveryModal(true)
          }}
        >
          <BookmarkCheck size={15} />
          固化记录为交付清单
        </button>
      </section>
      <section className={'report-panel export-preview' + (stale && shown ? ' is-loading' : '')}>
        <div className="report-line">
          <h2>内容预览</h2>
          <div className="spacer" />
          {format === 'csv' && (
            <button type="button" onClick={() => setCsvTable(!csvTable)}>
              {csvTable ? '原始 CSV' : '表格预览'}
            </button>
          )}
          <button
            disabled={!data}
            onClick={async () => {
              if (!data) return
              try {
                await navigator.clipboard.writeText(data.content)
                notify('已复制完整内容')
              } catch {
                notify('无法写入剪贴板，请下载文件。', true)
              }
            }}
          >
            <Copy size={14} />
            复制内容
          </button>
        </div>
        {error ? (
          <p className="runner-error" role="alert">
            {error} <button onClick={() => setAttempt(n => n + 1)}>重试导出预览</button>
          </p>
        ) : shown ? (
          <>
            <div className="export-counts">
              {['样本', '视图', '素材', '结果'].map((name, i) => (
                <span key={name}>
                  {name} <b className="mono">{shown.counts[i]}</b>
                </span>
              ))}
              <span className="mono">{shown.file.size.toLocaleString()} B</span>
            </div>
            {shown.format === 'csv' && csvTable && csvRows.length > 0 ? (
              <div className="report-table csv-preview">
                <table>
                  <thead>
                    <tr>
                      {csvRows[0].map((col, idx) => (
                        <th key={idx} className="mono">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {csvRows.slice(1).map((row, rIdx) => (
                      <tr key={rIdx}>
                        {row.map((val, cIdx) => (
                          <td key={cIdx} className="mono" title={val}>
                            {val.length > 48 ? val.slice(0, 48) + '…' : val}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <pre className="json">{shown.content ? preview : '没有符合筛选条件的样本。'}</pre>
            )}
            {(!csvTable || shown.format !== 'csv') && shown.content.length > limit && (
              <small className="muted">预览前 14,000 个字符，下载包含完整内容。</small>
            )}
            {shown.format === 'csv' && csvTable && csvRows.length > 30 && (
              <small className="muted">表格仅预览前 30 行，下载包含完整 CSV。</small>
            )}
          </>
        ) : (
          <p>{dataset ? '正在生成预览…' : '请先建立数据集。'}</p>
        )}
      </section>
      {deliveryModal && (
        <Dialog title="记录可追溯交付清单" close={() => setDeliveryModal(false)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void saveDelivery()
            }}
          >
            <div className="manage-dialog-body">
              <p className="muted">
                将固化当前精确选中的样本 ID、结果 ID 与素材 SHA-256 列表。即使后续新增标注或作废旧记录，仍可按本清单完整复现本次实验所用的输入。
              </p>
              <label>
                交付清单名称
                <input
                  required
                  maxLength={200}
                  value={deliveryName}
                  onChange={(e) => setDeliveryName(e.target.value)}
                />
              </label>
              <label>
                交付用途说明（可选）
                <textarea
                  rows={2}
                  maxLength={2000}
                  placeholder="例如：供动作定位模型 v2 训练与离线评估复现"
                  value={deliveryNote}
                  onChange={(e) => setDeliveryNote(e.target.value)}
                />
              </label>
            </div>
            <div className="manage-dialog-foot">
              <button type="button" onClick={() => setDeliveryModal(false)}>
                取消
              </button>
              <button className="primary" disabled={busy || !deliveryName.trim()}>
                固化保存清单
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}

function Deliveries({ ws, busy, run, notify }: ExportProps) {
  const deliveries = [...(ws.deliveries ?? [])].reverse()
  const voided = useMemo(() => voidedResultIds(ws), [ws])
  const [confirmDelete, setConfirmDelete] = useState<DeliveryManifest>()
  const dsName = (id: string) => ws.datasets.find((d) => d.id === id)?.name ?? id

  async function replay(d: DeliveryManifest, fmt: 'json' | 'jsonl' | 'csv') {
    try {
      const res = await response(`deliveries/${d.id}/export?format=${fmt}`)
      const content = fmt === 'json' ? JSON.stringify(await res.json(), null, 2) : await res.text()
      const file = new Blob([fmt === 'csv' ? '\ufeff' : '', content], {
        type: res.headers.get('Content-Type') ?? 'text/plain',
      })
      download(`${d.name}.${fmt}`, file)
      notify(`已按交付清单「${d.name}」复现导出 ${fmt.toUpperCase()}`)
    } catch (e) {
      notify(e instanceof Error ? e.message : String(e), true)
    }
  }

  return (
    <section className="report-panel">
      <h2>已固化交付清单</h2>
      <p className="muted">
        交付清单记录某次训练、评估或算法验证实际消费的精确样本、标注结果与素材摘要。若其中某条结果事后被作废，此处会显式标出提示，避免静默漂移。
      </p>
      {!deliveries.length && <p className="muted">暂无交付清单，可在“导出视图”中点击“固化记录为交付清单”。</p>}
      <div className="delivery-list">
        {deliveries.map((d) => {
          const voidedAfter = d.result_ids.filter((id) => voided.has(id))
          return (
            <article key={d.id} className="delivery-card" data-testid="delivery-card">
              <div className="report-line">
                <strong>{d.name}</strong>
                <span className="badge-tag">{dsName(d.dataset_id)}</span>
                <span className="badge-tag">{selectionLabels[d.selection] ?? d.selection}</span>
                {d.split_group_by === 'source_asset' && (
                  <span className="badge-tag accent">按源素材防泄漏分组</span>
                )}
                <div className="spacer" />
                <small className="mono">
                  {new Date(d.created_at).toLocaleString('zh-CN', { hour12: false })}
                </small>
              </div>
              {d.note && <p className="muted">{d.note}</p>}
              <div className="delivery-meta mono">
                <span>样本 {d.sample_ids.length}</span>
                <span>标注结果 {d.result_ids.length}</span>
                <span>定义 {d.definition_ids.length}</span>
                <span>素材摘要 {d.asset_sha256s.length}</span>
              </div>
              {voidedAfter.length > 0 && (
                <div className="delivery-warn">
                  审计提示：该清单固化后有 {voidedAfter.length} 条结果被追加作废。按原清单重导出仍可完整还原当时输入，并附带 voided_since_delivery 审计信息。
                </div>
              )}
              <div className="report-line">
                <button type="button" onClick={() => void replay(d, 'json')}>
                  <Download size={14} />
                  复现 JSON
                </button>
                <button type="button" onClick={() => void replay(d, 'jsonl')}>
                  复现 JSONL
                </button>
                <button type="button" onClick={() => void replay(d, 'csv')}>
                  复现 CSV
                </button>
                <div className="spacer" />
                <button
                  type="button"
                  className="bare danger"
                  disabled={busy}
                  title="删除交付清单"
                  onClick={() => setConfirmDelete(d)}
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </article>
          )
        })}
      </div>
      {confirmDelete && (
        <Dialog title="删除交付清单" close={() => setConfirmDelete(undefined)}>
          <div className="manage-dialog-body">
            <p>确认删除交付清单「{confirmDelete.name}」？不会删除底层样本与标注记录。</p>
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
                await run(() => remove('deliveries/' + id), '交付清单已删除')
              }}
            >
              确认删除
            </button>
          </div>
        </Dialog>
      )}
    </section>
  )
}

export function Exporter(props: ExportProps) {
  const [tab, setTab] = useState<'export' | 'deliveries' | 'producers'>('export')
  return (
    <div className="report-page">
      <div className="report-tabs">
        <button aria-pressed={tab === 'export'} onClick={() => setTab('export')}>
          导出视图
        </button>
        <button
          aria-pressed={tab === 'deliveries'}
          data-testid="deliveries-tab"
          onClick={() => setTab('deliveries')}
        >
          交付清单 <span className="mono">{props.ws.deliveries?.length ?? 0}</span>
        </button>
        <button
          aria-pressed={tab === 'producers'}
          data-testid="manage-runners"
          onClick={() => setTab('producers')}
        >
          标注员与执行器
        </button>
      </div>
      {tab === 'export' && <ExportForm {...props} />}
      {tab === 'deliveries' && <Deliveries {...props} />}
      {tab === 'producers' && <Producers {...props} />}
    </div>
  )
}
