import { useMemo, useState } from 'react'
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Copy,
  Folder,
  GitBranch,
  Grid2X2,
  List,
  Lock,
  Plus,
  Trash2,
} from 'lucide-react'
import {
  commonDuration,
  datasetDefinitions,
  datasetSamples,
  equalAnswers,
  formatS,
  isActiveCompleted,
  post,
  resolveTracks,
  sampleDatasets,
  useClocks,
  voidedResultIds,
  type Channel,
  type Clip,
  type Dataset,
  type Definition,
  type ManagementProps,
  type Result,
  type Sample,
  type Workspace,
} from './model'
import { Dialog, ItemActions } from './ManagementDialog'
import { DefinitionEditor, versionLabel, widgetName } from './DefinitionEditor'
import './management.css'
export { Media } from './Media'

type AssemblySource = { clip?: string; source?: Sample }
type Modal =
  | { kind: 'createDataset'; deriveFrom?: Dataset }
  | ({ kind: 'assembly' } & AssemblySource)
  | { kind: 'definition'; source?: Definition }
  | { kind: 'json'; source: Definition }

export function Datasets(props: ManagementProps) {
  const { ws, dataset, busy, run, selectDataset, presetClip } = props
  const [tab, setTab] = useState<'samples' | 'defs'>('samples')
  const [newName, setNewName] = useState('')
  const [newDesc, setNewDesc] = useState('')
  const [freezeNew, setFreezeNew] = useState(false)
  const [pickedSamples, setPickedSamples] = useState<string[]>([])
  const [modal, setModal] = useState<Modal | undefined>(() =>
    presetClip ? (dataset ? { kind: 'assembly', clip: presetClip } : { kind: 'createDataset' }) : undefined,
  )
  const [pendingClip, setPendingClip] = useState(presetClip)
  const defs = datasetDefinitions(ws, dataset?.id)
  const samples = datasetSamples(ws, dataset?.id)
  const parentDataset = dataset?.source_dataset_id
    ? ws.datasets.find((d) => d.id === dataset.source_dataset_id)
    : undefined

  function openCreateDataset(deriveFrom?: Dataset) {
    if (deriveFrom) {
      setNewName(deriveFrom.name + ' · 静态版')
      setNewDesc(deriveFrom.description ?? '')
      setFreezeNew(true)
      setPickedSamples(datasetSamples(ws, deriveFrom.id).map((s) => s.id))
    } else {
      setNewName('')
      setNewDesc('')
      setFreezeNew(false)
      setPickedSamples([])
    }
    setModal({ kind: 'createDataset', deriveFrom })
  }

  function close() {
    setModal(undefined)
    setNewName('')
    setNewDesc('')
    setFreezeNew(false)
    setPickedSamples([])
    setPendingClip(undefined)
  }

  async function createDataset() {
    let created: Dataset | undefined
    if (!newName.trim() || busy) return
    const deriveFrom = modal?.kind === 'createDataset' ? modal.deriveFrom : undefined
    const payload: Record<string, unknown> = { name: newName.trim() }
    if (newDesc.trim()) payload.description = newDesc.trim()
    if (deriveFrom) payload.source_dataset_id = deriveFrom.id
    if (pickedSamples.length) payload.sample_ids = pickedSamples
    if (freezeNew) payload.frozen = true
    const ok = await run(async () => {
      created = await post<Dataset>('datasets', payload)
    }, freezeNew ? '静态数据集已固化创建' : '数据集已创建')
    if (ok && created) {
      selectDataset(created.id)
      setTab('samples')
      close()
      if (pendingClip && !created.frozen) setModal({ kind: 'assembly', clip: pendingClip })
    }
  }

  function togglePicked(sid: string) {
    setPickedSamples((list) => (list.includes(sid) ? list.filter((id) => id !== sid) : [...list, sid]))
  }

  return (
    <div className="manage">
      <aside className="manage-list">
        <div className="manage-heading">
          <h2>
            数据集 <span className="mono">{ws.datasets.length}</span>
          </h2>
          <button aria-label="新建数据集" onClick={() => openCreateDataset()}>
            <Plus size={15} />
            新建
          </button>
        </div>
        <div className="manage-scroll">
          {ws.datasets.map((d) => (
            <button
              key={d.id}
              className={'manage-row ' + (dataset?.id === d.id ? 'current' : '')}
              onClick={() => selectDataset(d.id)}
            >
              {d.frozen ? <Lock size={16} /> : <Folder size={17} />}
              <span>
                <strong>{d.name}</strong>
                <small className="mono">
                  {datasetSamples(ws, d.id).length} 样本 · {datasetDefinitions(ws, d.id).length} 定义
                  {d.frozen && ' · 静态'}
                </small>
              </span>
            </button>
          ))}
        </div>
      </aside>
      {dataset ? (
        <section className="manage-pane">
          <div className="manage-heading">
            <div className="manage-tools">
              <h2>{dataset.name}</h2>
              {dataset.frozen && (
                <span className="badge-tag accent" title="成员已固化，不可直接增删样本">
                  静态集合
                </span>
              )}
              {parentDataset && <span className="badge-tag">派生自 {parentDataset.name}</span>}
            </div>
            <div className="manage-tools">
              <button
                type="button"
                title="收录现有样本并固化派生一个静态数据集，已有标注结果自动跨数据集共享"
                onClick={() => openCreateDataset(dataset)}
              >
                <GitBranch size={14} />
                派生静态数据集
              </button>
              <ItemActions item={dataset} collection="datasets" run={run} busy={busy} />
            </div>
          </div>
          <div className="manage-tabs">
            <button aria-pressed={tab === 'samples'} onClick={() => setTab('samples')}>
              样本 <span className="mono">{samples.length}</span>
            </button>
            <button
              aria-pressed={tab === 'defs'}
              data-testid="definitions-tab"
              onClick={() => setTab('defs')}
            >
              标注定义 <span className="mono">{defs.length}</span>
            </button>
            <div className="spacer" />
            {tab === 'samples' ? (
              <button
                className="primary"
                disabled={!ws.assets.length || !!dataset.frozen}
                title={
                  dataset.frozen
                    ? '静态数据集成员已固化，请点击“派生静态数据集”生成新集合'
                    : ws.assets.length
                      ? ''
                      : '请先在“素材与切片”中导入视频'
                }
                onClick={() => setModal({ kind: 'assembly' })}
              >
                <Plus size={14} />
                组装多机位样本
              </button>
            ) : (
              <button className="primary" onClick={() => setModal({ kind: 'definition' })}>
                <Plus size={14} />
                新建标注定义
              </button>
            )}
          </div>
          {tab === 'samples' ? (
            <Gallery
              key={dataset.id}
              {...props}
              defs={defs}
              samples={samples}
              clone={(source) => setModal({ kind: 'assembly', source })}
            />
          ) : (
            <div className="manage-cards">
              {!defs.length && (
                <p className="muted">创建一个标注定义，为样本设置题目契约、判别规范、答案契约与结构。</p>
              )}
              {defs.map((d) => (
                <article key={d.id} data-testid="definition-card" className="manage-card">
                  <div className="manage-tools">
                    <h3>
                      {d.name} <span className="mono">{versionLabel(d.version)}</span>
                    </h3>
                    <div className="spacer" />
                    {!d.dataset_id && <span className="badge-tag accent">全局跨数据集复用</span>}
                  </div>
                  {d.input_contract && (
                    <small className="muted" title={d.input_contract}>
                      题目契约：{d.input_contract}
                    </small>
                  )}
                  <p className="definition-rules" title={d.guidelines}>
                    {d.guidelines}
                  </p>
                  {d.answer_contract && (
                    <small className="muted" title={d.answer_contract}>
                      答案契约：{d.answer_contract}
                    </small>
                  )}
                  <div className="manage-chips">
                    {Object.entries(d.schema.properties).map(([key, field]) => (
                      <span key={key}>
                        {field.title || key} · {widgetName(field)}
                      </span>
                    ))}
                    {(d.constraints?.length ?? 0) > 0 && (
                      <span>{d.constraints!.length} 条跨字段规则</span>
                    )}
                  </div>
                  <small className="mono">
                    {ws.results.filter((r) => r.definition_id === d.id && (r.status ?? 'completed') === 'completed').length} 条有效提交
                  </small>
                  <div className="manage-tools">
                    <button onClick={() => setModal({ kind: 'json', source: d })}>查看 Schema</button>
                    <button onClick={() => setModal({ kind: 'definition', source: d })}>
                      <Copy size={14} />
                      复制为新版本
                    </button>
                    <div className="spacer" />
                    <ItemActions run={run} busy={busy} item={d} collection="definitions" />
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : (
        <p className="manage-empty">创建数据集以组织样本和标注定义。</p>
      )}
      {modal?.kind === 'createDataset' && (
        <Dialog title={modal.deriveFrom ? '派生静态数据集' : '新建数据集'} close={close} wide={!!modal.deriveFrom}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void createDataset()
            }}
          >
            <div className="manage-dialog-body">
              <label>
                数据集名称
                <input
                  required
                  maxLength={200}
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                />
              </label>
              <label>
                用途说明（可选）
                <input
                  maxLength={2000}
                  placeholder="例如：双机位动作定位评估子集 v1"
                  value={newDesc}
                  onChange={(e) => setNewDesc(e.target.value)}
                />
              </label>
              {ws.samples.length > 0 && (
                <>
                  <label className="check-field">
                    <input
                      type="checkbox"
                      checked={freezeNew}
                      onChange={(e) => setFreezeNew(e.target.checked)}
                    />
                    固化为静态数据集（创建后成员不可变更，同一样本可被多数据集共享收录）
                  </label>
                  {(freezeNew || modal.deriveFrom) && (
                    <label>
                      收录样本（已选 {pickedSamples.length} / {ws.samples.length}，原样本已有标注自动共享）
                      <div className="sample-pick-list">
                        {ws.samples.map((s) => (
                          <label key={s.id}>
                            <input
                              type="checkbox"
                              checked={pickedSamples.includes(s.id)}
                              onChange={() => togglePicked(s.id)}
                            />
                            <span>
                              <strong>{s.name}</strong>{' '}
                              <small className="mono">({s.channels.map((c) => c.slot).join(', ')})</small>
                            </span>
                          </label>
                        ))}
                      </div>
                    </label>
                  )}
                </>
              )}
            </div>
            <div className="manage-dialog-foot">
              <button type="button" onClick={close}>
                取消
              </button>
              <button className="primary" disabled={busy || !newName.trim()}>
                创建数据集
              </button>
            </div>
          </form>
        </Dialog>
      )}
      {modal?.kind === 'assembly' && <Assembly {...props} {...modal} close={close} />}
      {modal?.kind === 'definition' && <DefinitionEditor {...props} source={modal.source} close={close} />}
      {modal?.kind === 'json' && (
        <Dialog title={modal.source.name + ' · ' + versionLabel(modal.source.version)} close={close}>
          <div className="manage-dialog-body">
            {modal.source.input_contract && (
              <p>
                <strong>题目契约：</strong>
                {modal.source.input_contract}
              </p>
            )}
            <p>{modal.source.guidelines}</p>
            {modal.source.answer_contract && (
              <p>
                <strong>答案契约：</strong>
                {modal.source.answer_contract}
              </p>
            )}
            <pre>{JSON.stringify(modal.source.schema, null, 2)}</pre>
          </div>
        </Dialog>
      )}
    </div>
  )
}

function resultIndex(ws: Workspace) {
  const kinds = new Map(ws.annotators.map((a) => [a.id, a.type]))
  const voided = voidedResultIds(ws)
  const records = new Map<string, { human?: Result; ai?: Result; skipped?: boolean }>()
  for (const record of ws.results) {
    const key = record.sample_id + '/' + record.definition_id
    const pair = records.get(key) ?? {}
    if (record.status === 'skipped' && !voided.has(record.id)) {
      pair.skipped = true
      records.set(key, pair)
      continue
    }
    if (!isActiveCompleted(record, voided)) continue
    const kind = kinds.get(record.annotator_id)
    if (!kind) continue
    if (!pair[kind] || pair[kind].created_at <= record.created_at) pair[kind] = record
    records.set(key, pair)
  }
  return records
}
const statuses = {
  all: '全部状态',
  pending: '未人工标注',
  human: '已人工标注',
  ai: '有算法结果',
  diff: '人机存在分歧',
  skipped: '含跳过处置',
}
function Gallery({
  ws,
  dataset,
  samples,
  defs,
  openSample,
  run,
  busy,
  clone,
}: ManagementProps & {
  samples: Sample[]
  defs: Definition[]
  clone: (source: Sample) => void
}) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<keyof typeof statuses>('all')
  const [task, setTask] = useState('')
  const [table, setTable] = useState(false)
  const results = useMemo(() => resultIndex(ws), [ws])
  const covers = useMemo(() => {
    const assets = new Map(ws.assets.map((a) => [a.id, a.thumbnail_url]))
    return new Map(ws.clips.map((c) => [c.id, assets.get(c.asset_id)]))
  }, [ws])
  const activeDsId = dataset?.id ?? ''
  const cards = samples.flatMap((s) => {
    if (!s.name.toLowerCase().includes(query.trim().toLowerCase())) return []
    const progress = defs.map((d) => {
      const { human, ai, skipped } = results.get(s.id + '/' + d.id) ?? {}
      const diff = human && ai && !equalAnswers(human.answer, ai.answer)
      return { d, pending: !human && !skipped, human, ai, diff, skipped: !!skipped }
    })
    const target = progress.find((p) => (!task || p.d.id === task) && (filter === 'all' || p[filter]))
    if (!target && (progress.length || !['pending', 'all'].includes(filter))) return []
    const open = () => openSample(s.id, activeDsId || s.dataset_id || '', target?.d.id)
    const memberships = sampleDatasets(ws, s)
    return [
      <article className="manage-card sample-card" key={s.id}>
        <button className="sample-preview" title="进入工作台" onClick={open}>
          <img src={covers.get(s.channels[0]?.clip_id)} alt="" loading="lazy" />
          <strong>{s.name}</strong>
          <ArrowRight size={15} />
        </button>
        <div className="manage-chips">
          {s.channels.map((ch, idx) => (
            <span key={ch.slot}>
              #{idx + 1} {ch.slot}{' '}
              {ch.offset_s > 0 && <b className="mono">+{formatS(ch.offset_s)}</b>}
            </span>
          ))}
          {memberships.length > 1 && (
            <span title={'共同收录于：' + memberships.map((m) => m.name).join('、')}>
              共享于 {memberships.length} 个数据集
            </span>
          )}
        </div>
        <div className="task-statuses">
          {progress.map(({ d, human, ai, diff, skipped }) => (
            <button
              key={d.id}
              title="在工作台打开此任务"
              onClick={() => openSample(s.id, activeDsId || s.dataset_id || '', d.id)}
            >
              <span>
                {d.name} <small>{versionLabel(d.version)}</small>
              </span>
              {human ? (
                <small className="human">人工</small>
              ) : skipped ? (
                <small className="different">跳过</small>
              ) : (
                <small>待标</small>
              )}
              {ai && <small className="algorithm">算法</small>}
              {diff && <small className="different">分歧</small>}
            </button>
          ))}
          {!defs.length && <small>暂无定义</small>}
        </div>
        <div className="manage-tools">
          <button onClick={open}>去标注</button>
          <div className="spacer" />
          <button className="bare" title="克隆样本" onClick={() => clone(s)}>
            <Copy size={14} />
          </button>
          <ItemActions item={s} collection="samples" run={run} busy={busy} />
        </div>
      </article>,
    ]
  })
  return (
    <>
      <div className="manage-tools gallery-tools">
        <input
          type="search"
          aria-label="搜索样本"
          placeholder="搜索样本名称"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select aria-label="按任务筛选" value={task} onChange={(e) => setTask(e.target.value)}>
          <option value="">任一任务</option>
          {defs.map((d) => (
            <option value={d.id} key={d.id}>
              {d.name} · {versionLabel(d.version)}
            </option>
          ))}
        </select>
        <select
          aria-label="按状态筛选"
          value={filter}
          onChange={(e) => setFilter(e.target.value as keyof typeof statuses)}
        >
          {Object.entries(statuses).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <small className="mono">{cards.length} 项</small>
        <div className="spacer" />
        <button title="卡片视图" aria-pressed={!table} onClick={() => setTable(false)}>
          <Grid2X2 size={16} />
        </button>
        <button title="表格视图" aria-pressed={table} onClick={() => setTable(true)}>
          <List size={16} />
        </button>
      </div>
      <div className={table ? 'sample-table' : 'manage-cards'}>
        {table && (
          <div className="sample-header">
            <span>样本</span>
            <span>有序输入视图与偏移</span>
            <span>任务进度</span>
            <span>操作</span>
          </div>
        )}
        {cards}
      </div>
      {!cards.length && (
        <p className="manage-empty">
          {samples.length
            ? '没有符合条件的样本。'
            : ws.assets.length
              ? '可直接选择整段默认视图或逻辑切片组装样本。'
              : '先在“素材与切片”中导入视频。'}
        </p>
      )}
    </>
  )
}

function Assembly({
  ws,
  dataset,
  clip,
  source,
  close,
  run,
  busy,
  openSample,
}: ManagementProps & AssemblySource & { close: () => void }) {
  const mutableDatasets = ws.datasets.filter((d) => !d.frozen)
  const [ds, setDs] = useState(
    source?.dataset_id ?? (dataset && !dataset.frozen ? dataset.id : mutableDatasets[0]?.id ?? ''),
  )
  const defaultTarget = clip ?? ws.clips[0]?.id ?? (ws.assets[0] ? 'asset:' + ws.assets[0].id : '')
  const [name, setName] = useState(
    source
      ? source.name + ' · 副本'
      : (ws.clips.find((c) => c.id === clip)?.name ??
          ws.assets.find((a) => 'asset:' + a.id === defaultTarget)?.name.replace(/\.[^.]*$/, '') ??
          ''),
  )
  const [channels, setChannels] = useState<Channel[]>(
    source?.channels ?? [{ slot: 'view_1', clip_id: defaultTarget, offset_s: 0 }],
  )
  function replace(rows: Channel[]) {
    setChannels(rows.map(({ anchor_frame, ...ch }) => ch))
  }
  function edit(i: number, p: Partial<Channel>) {
    replace(channels.map((ch, j) => (j === i ? { ...ch, ...p } : ch)))
  }
  function moveRow(i: number, delta: number) {
    const j = i + delta
    if (j < 0 || j >= channels.length) return
    const copy = [...channels]
    ;[copy[i], copy[j]] = [copy[j], copy[i]]
    replace(copy)
  }
  function add() {
    let number = 1
    while (channels.some((ch) => ch.slot === 'view_' + number)) number++
    const unusedClip = ws.clips.find((c) => !channels.some((ch) => ch.clip_id === c.id))
    const fallback = unusedClip?.id ?? ws.clips[0]?.id ?? 'asset:' + ws.assets[0].id
    replace([...channels, { slot: 'view_' + number, clip_id: fallback, offset_s: 0 }])
  }

  // Synthesize temporary virtual full views for previewing clocks when selecting 'asset:<id>'
  const previewAssetIds = channels.map((ch) =>
    ch.clip_id.startsWith('asset:')
      ? ch.clip_id.slice(6)
      : (ws.clips.find((c) => c.id === ch.clip_id)?.asset_id ?? ''),
  )
  const clocks = useClocks(ws, previewAssetIds)
  const previewWs = useMemo<Workspace>(() => {
    const extraClips: Clip[] = ws.assets.map((a) => ({
      id: 'asset:' + a.id,
      name: a.name + ' · 整段默认视图',
      asset_id: a.id,
      start_frame: 0,
      end_frame: Math.max(0, a.frame_count - 1),
      view_kind: 'full',
    }))
    return { ...clocks.ws, clips: [...clocks.ws.clips, ...extraClips] }
  }, [clocks.ws, ws.assets])

  const tracks = clocks.loading || clocks.error ? [] : resolveTracks(previewWs, channels)
  const duration = commonDuration(tracks)
  const slots = channels.map((ch) => ch.slot.trim())
  const unique = slots.every(Boolean) && new Set(slots).size === slots.length
  const valid =
    tracks.length === channels.length && duration > 0 && unique && channels.every((ch) => ch.offset_s >= 0)

  async function save() {
    if (!valid || busy || !ds || !name.trim()) return
    let created: Sample | undefined
    const ok = await run(async () => {
      // Materialize any 'asset:<id>' references into idempotent full default views on the backend.
      const resolvedChannels: Channel[] = []
      const ensured = new Map<string, string>()
      for (const ch of channels) {
        if (ch.clip_id.startsWith('asset:')) {
          const aid = ch.clip_id.slice(6)
          let viewId = ensured.get(aid)
          if (!viewId) {
            const view = await post<Clip>('assets/' + aid + '/default-view', {})
            viewId = view.id
            ensured.set(aid, viewId)
          }
          resolvedChannels.push({ ...ch, clip_id: viewId })
        } else {
          resolvedChannels.push(ch)
        }
      }
      created = await post<Sample>('samples', {
        name: name.trim(),
        dataset_id: ds,
        channels: resolvedChannels,
        source_sample_id: source?.id,
      })
    }, '样本已保存')
    if (ok && created) {
      close()
      openSample(created.id, ds)
    }
  }
  return (
    <Dialog title={source ? '克隆样本' : '组装多机位样本'} close={close} wide>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <div className="manage-dialog-body">
          <div className="manage-pair">
            <label>
              所属数据集
              <select value={ds} disabled={!!source} required onChange={(e) => setDs(e.target.value)}>
                {mutableDatasets.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              样本名称
              <input required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
            </label>
          </div>
          <small className="muted">
            每个输入位置对应一个素材视图（整段默认视图或剪辑视图）。顺序即题目契约中的输入位置；起点偏移可选（默认为 0，不强制多视图同步）。
          </small>
          {channels.map((ch, i) => (
            <div key={i} className="assembly-row">
              <label>
                输入 #{i + 1} 通道槽位
                <input
                  required
                  maxLength={80}
                  value={ch.slot}
                  onChange={(e) => edit(i, { slot: e.target.value })}
                />
              </label>
              <label>
                素材视图（整段默认视图 / 逻辑切片）
                <select
                  value={ch.clip_id}
                  required
                  onChange={(e) => edit(i, { clip_id: e.target.value, offset_s: 0 })}
                >
                  {ws.assets.map((a) => (
                    <optgroup key={a.id} label={a.name}>
                      <option value={'asset:' + a.id}>
                        [默认视图] 整段视频 · #0–{a.frame_count - 1}
                      </option>
                      {ws.clips
                        .filter((c) => c.asset_id === a.id)
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.view_kind === 'full' ? '[默认视图] ' : '[切片] '}
                            {c.name} · #{c.start_frame}–{c.end_frame}
                          </option>
                        ))}
                    </optgroup>
                  ))}
                </select>
              </label>
              <label>
                起点偏移（秒）
                <input
                  type="number"
                  min={0}
                  step="any"
                  required
                  value={Number.isFinite(ch.offset_s) ? ch.offset_s : ''}
                  onChange={(e) => edit(i, { offset_s: e.target.valueAsNumber })}
                />
              </label>
              <div className="manage-tools">
                <button
                  type="button"
                  className="bare"
                  title="上移输入顺序"
                  disabled={i === 0}
                  onClick={() => moveRow(i, -1)}
                >
                  <ArrowUp size={14} />
                </button>
                <button
                  type="button"
                  className="bare"
                  title="下移输入顺序"
                  disabled={i === channels.length - 1}
                  onClick={() => moveRow(i, 1)}
                >
                  <ArrowDown size={14} />
                </button>
                <button
                  type="button"
                  className="bare danger"
                  title="移除通道"
                  disabled={channels.length === 1}
                  onClick={() => replace(channels.filter((_, j) => j !== i))}
                >
                  <Trash2 size={15} />
                </button>
              </div>
            </div>
          ))}
          <button type="button" onClick={add} disabled={channels.length >= 32}>
            <Plus size={14} />
            添加输入视图
          </button>
          {source && (
            <p className="muted">
              克隆保留素材引用，历史答案仍属于原样本。编辑通道会清除副本中的事件锚点。
            </p>
          )}
        </div>
        <div className="manage-dialog-foot">
          <span>
            {clocks.error ||
              (clocks.loading ? (
                '正在读取帧时钟…'
              ) : !unique ? (
                '请填写唯一的通道槽位'
              ) : valid ? (
                <>
                  公共播放时长 <strong className="mono">{formatS(duration)}</strong>
                </>
              ) : (
                '请检查各通道偏移与视图范围'
              ))}
          </span>
          <div className="spacer" />
          <button type="button" onClick={close}>
            取消
          </button>
          <button className="primary" disabled={!valid || busy}>
            保存并进入工作台
          </button>
        </div>
      </form>
    </Dialog>
  )
}
