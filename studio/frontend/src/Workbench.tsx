import { FrameEvidence } from './SensorStudio'
import { displayFrame as sensorFrameAt } from './model'
import { useEffect, useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, Link, PanelRight, PencilLine, SlidersHorizontal } from 'lucide-react'
import { Inspector, temporal } from './Inspector'
import { spatialList } from './SpatialControl'
import { Monitor } from './Player'
import { Timeline, type Mark } from './Timeline'
import { clamp, frameLabel, lastInstant, usePlayback, useShortcuts } from './usePlayback'
import {
  datasetSamples,
  formatS,
  isActiveCompleted,
  patch,
  post,
  resolveTracks,
  voidedResultIds,
  type Answer,
  type Channel,
  type Dataset,
  type Definition,
  type GroupItem,
  type Runner,
  type Sample,
  type StateAction,
  type Track,
  type Workspace,
} from './model'
import './workbench.css'

type Props = {
  ws: Workspace
  dataset?: Dataset
  sample: Sample
  align: boolean
  setAlign: (next: boolean) => void
  entryTime: number
  definition?: Definition
  definitions: Definition[]
  onDefinition: (id: string) => void
  selectDataset: (id: string) => void
  openSample: (id: string, ds: string, def?: string) => void
  notify: (msg: string, error?: boolean) => void
  runners: Runner[]
  run: StateAction
  busy: boolean
}

function savedPins(channels: Channel[]) {
  return Object.fromEntries(
    channels.filter((c) => c.anchor_frame != null).map((c) => [c.slot, c.anchor_frame!]),
  )
}

export function Workbench(props: Props) {
  const {
    ws,
    dataset,
    sample,
    align,
    setAlign,
    entryTime,
    definition,
    definitions,
    onDefinition,
    selectDataset,
    openSample,
    notify,
    run,
    busy,
  } = props
  const [columns, setColumns] = useState(sample.channels.length > 3 ? 'grid' : 'focus')
  const [hideInspector, setHideInspector] = useState(false)
  const [primary, setPrimary] = useState(sample.channels[0].slot)
  const [channels, setChannels] = useState(sample.channels)
  const [pins, setPins] = useState(savedPins(sample.channels))
  const [needsApply, setNeedsApply] = useState(false)
  const [draft, setDraft] = useState<Answer>({})
  const [layerSource, setLayerSource] = useState<'saved' | 'draft' | 'off'>('saved')
  const [newName, setNewName] = useState(sample.name + ' · 调校')
  const [manualLink, setManualLink] = useState('')
  const [history, setHistory] = useState(() => {
    const params = new URLSearchParams(location.search)
    return params.get('sample') === sample.id && params.get('view') === 'compare'
  })
  const activeDatasetId = dataset?.id ?? sample.dataset_id ?? ''
  const queue = useMemo(() => datasetSamples(ws, activeDatasetId), [ws, activeDatasetId])
  const index = queue.findIndex((s) => s.id === sample.id)
  const activeChannels = align ? channels : sample.channels
  const tracks = useMemo(() => resolveTracks(ws, activeChannels), [ws, activeChannels])
  const p = usePlayback(tracks, entryTime, notify)
  const voided = useMemo(() => voidedResultIds(ws), [ws])
  const results = useMemo(() => ws.results.filter((r) => r.sample_id === sample.id), [ws, sample])
  const task = useMemo(
    () => results.filter((r) => r.definition_id === definition?.id).reverse(),
    [results, definition],
  )
  const authors = useMemo(() => new Map(ws.annotators.map((a) => [a.id, a])), [ws.annotators])
  const layerResult = task.find(result => isActiveCompleted(result, voided))
  const spatialFields = useMemo(() => Object.entries(definition?.schema.properties ?? {})
    .filter(([, field]) => field['x-widget'] === 'spatial_observations').map(([key]) => key), [definition])
  const layerAnswer = layerSource === 'saved' ? layerResult?.answer : layerSource === 'draft' ? draft : undefined
  const layerRows = useMemo(() => spatialFields.flatMap(key => spatialList(layerAnswer?.[key])), [spatialFields, layerAnswer])
  const marks = useMemo(() => {
    if (align)
      return Object.entries(pins).map(([slot, frame]) => ({
        id: slot,
        label: '同步事件',
        source: 'draft',
        value: { slot, frame },
      }))
    const list: Mark[] = []
    function add(answer: Answer, id: string, kind: string, label: string) {
      Object.entries(answer).forEach(([k, v]) => {
        const prop = definition?.schema.properties[k]
        const title = prop?.title || k
        if (temporal(v)) {
          list.push({
            id: id + '-' + k,
            source: kind,
            label: label + ' · ' + title,
            value: v,
          })
        } else if (prop?.['x-widget'] === 'spatial_observations') {
          for (const o of spatialList(v)) {
            list.push({id: [id,k,o.slot,o.frame,o.track_id].join('/'), label: o.label + ' · ' + o.track_id,
              source: kind, value: {slot: o.slot, frame: o.frame}})
          }
        } else if (Array.isArray(v) && prop?.['x-widget'] === 'event_group') {
          const subProps = prop.items?.properties ?? {}
          ;(v as GroupItem[]).forEach((item, idx) => {
            Object.entries(item).forEach(([sk, sv]) => {
              if (temporal(sv)) {
                list.push({
                  id: `${id}-${k}-${idx}-${sk}`,
                  source: kind,
                  label: `${label} · ${title}#${idx + 1} · ${subProps[sk]?.title || sk}`,
                  value: sv,
                })
              }
            })
          })
        }
      })
    }
    for (const r of [...task].reverse()) {
      if (!isActiveCompleted(r, voided)) continue
      const author = authors.get(r.annotator_id)!
      add(r.answer, r.id, author.type, author.name)
    }
    add(draft, 'draft', 'draft', '草稿')
    return list
  }, [align, pins, draft, definition, authors, task, voided])
  const single = columns === 'single'
  const canExpand = (columns === 'grid' && !align && tracks.length > 2) || (single && !align)
  const main = tracks.find((t) => t.channel.slot === primary) ?? tracks[0]
  const split = columns === 'focus' || single
  const side = columns === 'focus' ? tracks.filter((t) => t !== main) : []
  function view(layout: string, key = primary) {
    p.stop()
    if (layout === 'single') {
      p.setDriver(key)
      setHideInspector(true)
    } else if (columns === 'single') {
      setHideInspector(false)
    }
    setPrimary(key)
    setColumns(layout)
  }
  function mode(next: boolean) {
    p.seek(p.time)
    setAlign(next)
    if (single) view('focus')
  }
  const move = (n: number) => {
    const s = queue[index + n]
    if (s) openSample(s.id, activeDatasetId || s.dataset_id || '', definition?.id)
  }
  useShortcuts((e) => {
    if (e.key === 'Escape' && single) {
      view('focus')
      return true
    }
    if (e.key !== '[' && e.key !== ']' && e.key !== '【' && e.key !== '】') return false
    if (!busy) move(e.key === ']' || e.key === '】' ? 1 : -1)
    return true
  })
  function reset() {
    p.seek(p.time)
    setChannels(sample.channels)
    setPins(savedPins(sample.channels))
    setNeedsApply(false)
  }
  useEffect(() => {
    reset()
    setDraft({})
  }, [sample.revision])
  useEffect(() => {
    setDraft({})
    setManualLink('')
  }, [definition?.id])

  async function copyPosition() {
    const url = new URL(window.location.pathname, window.location.origin)
    url.searchParams.set('sample', sample.id)
    if (definition) url.searchParams.set('definition', definition.id)
    if (!align && history) url.searchParams.set('view', 'compare')
    url.searchParams.set('t', String(p.time))
    window.history.replaceState(null, '', url)
    try {
      await navigator.clipboard.writeText(url.href)
      notify('定位链接已复制')
    } catch {
      setManualLink(url.href)
    }
  }
  function setOffset(slot: string, value: number) {
    const track = tracks.find((t) => t.channel.slot === slot)!
    if (!Number.isFinite(value)) return
    const length = track.end - track.asset.frame_times_s[track.clip.start_frame]
    const offset = +clamp(value, 0, lastInstant(length)).toFixed(12)
    p.stop()
    setPins({})
    setNeedsApply(false)
    setChannels((list) =>
      list.map((c) => ({ ...c, anchor_frame: null, offset_s: c.slot === slot ? offset : c.offset_s })),
    )
  }
  function applyEvent() {
    const starts = tracks.map(
      (t) => t.asset.frame_times_s[pins[t.channel.slot]] - t.asset.frame_times_s[t.clip.start_frame],
    )
    const common = Math.min(...starts)
    const nextChannels = channels.map((c, i) => ({
      ...c,
      anchor_frame: pins[c.slot],
      offset_s: +(starts[i] - common).toFixed(12),
    }))
    const sameOffsets = nextChannels.every((c, i) => c.offset_s === channels[i].offset_s)
    if (sameOffsets) p.seek(common)
    else p.expectSeek(common)
    setChannels(nextChannels)
    setNeedsApply(false)
  }

  const hasHistory =
    ws.results.some((r) => r.sample_id === sample.id) ||
    ws.datasets.some((d) => d.frozen && d.sample_ids?.includes(sample.id)) ||
    ws.deliveries?.some((item) => item.sample_ids.includes(sample.id)) ||
    !!dataset?.frozen
  async function saveAlignment() {
    let saved = sample
    const targetDs =
      dataset && !dataset.frozen
        ? dataset.id
        : (sample.dataset_id && !ws.datasets.find((d) => d.id === sample.dataset_id)?.frozen
            ? sample.dataset_id
            : null)
    const ok = await run(
      async () => {
        saved = hasHistory
          ? await post<Sample>('samples', {
              dataset_id: targetDs,
              channels,
              name: newName.trim(),
              source_sample_id: sample.id,
            })
          : await patch<Sample>('samples/' + sample.id, { channels, expected_revision: sample.revision })
      },
      hasHistory ? '新样本已保存' : '对齐参数已保存',
    )
    if (ok) {
      setAlign(false)
      if (saved.id !== sample.id) openSample(saved.id, saved.dataset_id ?? activeDatasetId, definition?.id)
    }
  }
  function camera(t: Track) {
    const slot = t.channel.slot
    return (
      <Monitor
        key={slot}
        track={t}
        overlay={layerRows}
        p={p}
        align={align}
        selected={pins[slot]}
        pin={(s, n) => {
          setPins({ ...pins, [s]: n })
          setNeedsApply(true)
        }}
        setOffset={setOffset}
        compact={split && t !== main}
        enlarged={single}
        notify={notify}
        focus={() => view('focus', slot)}
        enlarge={() => view(single ? 'focus' : 'single', slot)}
      />
    )
  }
  const changed = sample.channels.some(
    (c, i) => c.offset_s !== channels[i].offset_s || c.anchor_frame !== channels[i].anchor_frame,
  )
  return (
    <div
      className={
        'wb wb-layout-' +
        columns +
        (align ? ' wb-align' : '') +
        (canExpand && hideInspector ? ' wb-expanded' : '')
      }
    >
      <div className="wb-toolbar">
        <select
          aria-label="选择数据集"
          data-testid="dataset-select"
          disabled={busy}
          value={activeDatasetId}
          onChange={(e) => {
            selectDataset(e.target.value)
            e.target.blur()
          }}
        >
          {ws.datasets.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name}
            </option>
          ))}
        </select>
        <select
          aria-label="选择样本"
          data-testid="sample-select"
          disabled={busy}
          value={sample.id}
          onChange={(e) => {
            openSample(e.target.value, activeDatasetId, definition?.id)
            e.target.blur()
          }}
        >
          {queue.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        {['human', 'ai'].map((kind, i) => {
          const present = task.some(
            (r) => isActiveCompleted(r, voided) && authors.get(r.annotator_id)?.type === kind,
          )
          return (
            <i
              key={kind}
              className={'wb-dot ' + (present ? kind : '')}
              title={(i ? '算法' : '人工') + (present ? '已提交' : '待提交')}
            />
          )
        })}
        <button className="bare" disabled={!index || busy} title="上一个样本 [" onClick={() => move(-1)}>
          <ChevronLeft size={16} />
        </button>
        <span className="mono">
          {index + 1}/{queue.length}
        </span>
        <button
          className="bare"
          disabled={index === queue.length - 1 || busy}
          title="下一个样本 ]"
          onClick={() => move(1)}
        >
          <ChevronRight size={16} />
        </button>
        <div className="spacer" />
        <div className="wb-modes">
          <button aria-pressed={!align} onClick={() => mode(false)}>
            <PencilLine size={14} />
            标注模式
          </button>
          <button data-testid="alignment-mode" aria-pressed={align} onClick={() => mode(true)}>
            <SlidersHorizontal size={14} />
            通道对齐
          </button>
        </div>
        <div className="spacer" />
        <select
          aria-label="画面布局"
          value={columns}
          onChange={(e) => {
            view(e.target.value)
            e.target.blur()
          }}
        >
          <option value="focus">主副焦点</option>
          <option value="pair">并排对比</option>
          <option value="grid">机位网格</option>
          <option value="single">单机位全屏</option>
        </select>
        {canExpand && (
          <button title="切换检查器面板" onClick={() => setHideInspector(!hideInspector)}>
            <PanelRight size={14} />
            {hideInspector ? '显示标注' : single ? '隐藏标注' : '展开网格'}
          </button>
        )}
        <button
          data-testid="copy-position"
          disabled={align && (changed || needsApply)}
          title={align && (changed || needsApply) ? '先保存对齐参数' : '复制定位链接'}
          onClick={copyPosition}
        >
          <Link size={15} />
          <span>复制定位链接</span>
        </button>
      </div>
      {sample.id.startsWith("sensor-") && main && <FrameEvidence runId={sample.id.slice(7)} frame={sensorFrameAt(main, p.time)} />}
      {manualLink && (
        <input
          readOnly
          autoFocus
          onFocus={(e) => e.target.select()}
          onBlur={() => setManualLink('')}
          value={manualLink}
        />
      )}
      <div className="wb-body">
        <aside className="source-rail" aria-label="样本与视频源">
          <section><h3>样本列表 <span>{queue.length}</span></h3>
            <div className="dock-items">{queue.map((item, i) => <button type="button" disabled={busy} key={item.id}
              className="dock-item" aria-current={item.id === sample.id ? 'true' : undefined}
              title={item.name} onClick={() => item.id !== sample.id && openSample(item.id, activeDatasetId, definition?.id)}>
              <small>{String(i+1).padStart(2,'0')}</small><span>{item.name}</span></button>)}</div>
          </section>
          <section><h3>视频源 <span>{tracks.length}</span></h3>
            <div className="dock-items">{tracks.map(t => <button type="button" disabled={align || busy} key={t.channel.slot}
              className="dock-item source-entry" aria-pressed={main?.channel.slot === t.channel.slot}
              onClick={() => view('focus', t.channel.slot)} title={'主监看 · '+t.asset.name}>
              <span className="source-indicator" /><span>{t.asset.name}<small>{t.channel.slot}</small></span></button>)}</div>
          </section>
        </aside>
        <div className="wb-main"><div className="panel-strip"><span>预览监看</span>
          {spatialFields.length > 0 && <label className="monitor-layer-selector">暂停帧标注层
            <select data-testid="monitor-layer-source" aria-label="暂停帧标注层" value={layerSource}
              onChange={event => setLayerSource(event.target.value as typeof layerSource)}>
              <option value="saved">{layerResult ? '最近提交 · ' + (authors.get(layerResult.annotator_id)?.name ?? '未知标注员') : '最近提交 · 暂无'}</option>
              <option value="draft">当前编辑草稿</option><option value="off">隐藏标注</option>
            </select></label>}
          <small>{tracks.length} 路视频</small></div>
          <div
            className="wb-cameras"
            style={{ gridTemplateColumns: split || tracks.length === 1 ? '1fr' : undefined }}
          >
            {(split ? [main] : tracks).map(camera)}
          </div>
          <Timeline p={p} marks={marks} align={align} setOffset={setOffset} />
        </div>
        <aside className="wb-aside">
          {side.length > 0 && <div className="wb-secondary">{side.map(camera)}</div>}
          <section className="wb-inspector">
            {align ? (
              <>
                <div className="wb-scroll wb-align-inspector">
                  <h3>通道起点</h3>
                  <small>正偏移跳过切片开头。可直接拖动下方轨道，或在各路画面选取同一事件。</small>
                  {tracks.map((t) => {
                    const { slot, offset_s } = t.channel
                    const n = pins[slot]
                    return (
                      <div className="wb-offset" key={slot}>
                        <div className="wb-row">
                          <strong>{slot}</strong>
                          <div className="spacer" />
                          <input
                            type="number"
                            min="0"
                            step=".001"
                            aria-label="起点偏移"
                            value={Number(offset_s.toFixed(4))}
                            onChange={(e) => setOffset(slot, e.target.valueAsNumber)}
                          />{' '}
                          s
                        </div>
                        {Number.isInteger(n) && (
                          <button className="bare mono" onClick={() => p.previewFrame(t, n)}>
                            锚点 {frameLabel(n)} · {formatS(t.asset.frame_times_s[n])}
                          </button>
                        )}
                      </div>
                    )
                  })}
                  <div className="wb-row">
                    <button
                      data-testid="apply-event-alignment"
                      disabled={!channels.every((c) => Number.isInteger(pins[c.slot]))}
                      onClick={applyEvent}
                    >
                      计算对齐偏移
                    </button>
                    <button className="bare" onClick={reset}>
                      还原
                    </button>
                  </div>
                  {needsApply && <small>选好各路锚点后，计算偏移并预览。</small>}
                  <p>
                    公共播放区 <strong className="mono">{formatS(p.duration)}</strong>
                  </p>
                </div>
                <div className="wb-actions">
                  {hasHistory && (
                    <>
                      <small>标注、静态集或交付清单已引用原样本。新参数将另存为关联样本。</small>
                      <input
                        aria-label="新样本名称"
                        value={newName}
                        onChange={(e) => setNewName(e.target.value)}
                      />
                    </>
                  )}
                  <button
                    className="primary"
                    disabled={busy || needsApply || (hasHistory ? !newName.trim() : !changed)}
                    data-testid="save-alignment"
                    onClick={saveAlignment}
                  >
                    {hasHistory ? '另存为新版本样本' : '保存对齐参数'}
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="wb-definition">
                  <select
                    aria-label="标注定义"
                    data-testid="definition-select"
                    value={definition?.id ?? ''}
                    onChange={(e) => {
                      onDefinition(e.target.value)
                      e.target.blur()
                    }}
                  >
                    {definitions.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} · {d.version}
                      </option>
                    ))}
                  </select>
                  {definition && <b className="mono">v{definition.version.replace(/^v/i, '')}</b>}
                </div>
                {definition ? (
                  <Inspector
                    key={definition.id}
                    history={history}
                    setHistory={setHistory}
                    {...props}
                    definition={definition}
                    p={p}
                    results={task}
                    draft={draft}
                    setDraft={setDraft}
                    next={index + 1 < queue.length ? () => move(1) : undefined}
                  />
                ) : (
                  <div className="wb-scroll muted">可在数据集页面添加标注定义。</div>
                )}
              </>
            )}
          </section>
        </aside>
      </div>
    </div>
  )
}
