import { useState } from 'react'
import { Dialog } from './ManagementDialog'
import { displayFrame, type AnswerValue, type Point2D, type SpatialObservation, type Track } from './model'
import { frameLabel, lastInstant, type Playback } from './usePlayback'
import { SpatialFrame } from './SpatialFrame'

const kinds = { point: '点', box: '矩形框', polyline: '折线', polygon: '多边形' } as const
type Kind = keyof typeof kinds

export function spatialList(value: AnswerValue | undefined): SpatialObservation[] {
  if (!Array.isArray(value)) return []
  return value.filter((row): row is SpatialObservation =>
    !!row && typeof row === 'object' && 'points' in row && 'kind' in row && 'track_id' in row
  ) as SpatialObservation[]
}

function geometryError(kind: Kind, points: Point2D[]) {
  if (points.length < { point: 1, box: 2, polyline: 2, polygon: 3 }[kind]) {
    return { point: '点击目标中心。', box: '点击矩形的两个对角。', polyline: '依次点击至少两个顶点。', polygon: '沿轮廓依次点击至少三个顶点。' }[kind]
  }
  if (kind === 'polygon' && new Set(points.map(p => p.join(','))).size !== points.length) return '轮廓顶点重复，请撤销并重画。'
  if (kind === 'polyline' && points.some((p, i) => i > 0 && p[0] === points[i-1][0] && p[1] === points[i-1][1])) return '相邻顶点重合，请撤销并重画。'
  if (kind === 'box' && (points[0][0] === points[1][0] || points[0][1] === points[1][1])) return '矩形需要有宽度和高度。'
  if (kind === 'polygon') {
    const area = points.reduce((sum, [x, y], i) => {
      const next = points[(i + 1) % points.length]
      return sum + x * next[1] - y * next[0]
    }, 0)
    if (Math.abs(area) < 1e-12) return '轮廓面积为零，请检查顶点顺序。'
  }
  return ''
}

function observationName(item: SpatialObservation) {
  return item.track_id + ' · ' + item.label + ' · ' + kinds[item.kind]
}

type EditorProps = {
  p: Playback
  items: SpatialObservation[]
  index: number | null
  limit: number
  close: () => void
  onSave?: (row: SpatialObservation) => void
}

function Editor({ p, items, index, limit, close, onSave }: EditorProps) {
  const initial = index == null ? undefined : items[index]
  const first = p.tracks.find(t => t.channel.slot === (initial?.slot ?? p.driver.channel.slot)) ?? p.tracks[0]
  const [slot, setSlot] = useState(first.channel.slot)
  const track = p.tracks.find(t => t.channel.slot === slot)!
  const [frame, setFrame] = useState(initial?.frame ?? displayFrame(first, p.time))
  const [kind, setKind] = useState<Kind>(initial?.kind ?? 'point')
  const [points, setPoints] = useState<Point2D[]>(initial?.points ?? [])
  const [id, setId] = useState(initial?.track_id ?? '')
  const [label, setLabel] = useState(initial?.label ?? '')
  const [visibility, setVisibility] = useState<SpatialObservation['visibility']>(initial?.visibility ?? 'visible')
  const [ready, setReady] = useState(false)
  const [historyPoints, setHistoryPoints] = useState(false)
  const readOnly = !onSave
  const min = displayFrame(track, 0)
  const max = displayFrame(track, lastInstant(p.duration))
  function move(to: number, next: Track = track) {
    if (!Number.isInteger(to) || to < displayFrame(next, 0) || to > displayFrame(next, lastInstant(p.duration))) return
    if (to === frame && next.channel.slot === slot) return
    setFrame(to)
    setSlot(next.channel.slot)
    if (to !== frame || next.asset.id !== track.asset.id) setReady(false)
    setPoints([])
  }
  function changeSlot(next: Track) {
    const sampleTime = track.asset.frame_times_s[frame] - track.origin
    move(displayFrame(next, Math.max(0, sampleTime)), next)
  }
  function addPoint(point: Point2D) {
    setPoints(previous => {
      if (kind === 'point') return [point]
      if (kind === 'box' && previous.length >= 2) return [point]
      return previous.length < 128 ? [...previous, point] : previous
    })
  }
  const duplicates = items.some((o, i) => i !== index && o.track_id === id.trim() && o.frame === frame && o.slot === slot)
  const error = geometryError(kind, points) || (!id.trim() || !label.trim() ? '填写对象 ID 和类别。' : '')
    || (duplicates ? '该机位的同一帧已存在此对象 ID。' : '')
    || (index == null && items.length >= limit ? '已达到本题的记录上限。' : '')
  function commit() {
    if (!onSave || error || !ready) return
    let normalized = points
    if (kind === 'box') {
      const [a, b] = points
      normalized = [[Math.min(a[0], b[0]), Math.min(a[1], b[1])], [Math.max(a[0], b[0]), Math.max(a[1], b[1])]]
    }
    onSave({ slot, frame, kind, points: normalized, track_id: id.trim(), label: label.trim(), visibility })
    close()
  }
  const sameFrame = items.filter((o, i) => o.slot === slot && o.frame === frame && i !== index)
  const knownObjects = new Map(items.map(o => [o.track_id, o]))
  const previousPoints = historyPoints ? items.filter(o => o.slot === slot && o.track_id === id.trim() &&
    o.kind === 'point' && o.frame < frame && o.visibility === 'visible')
    .sort((a,b) => a.frame - b.frame).slice(-12).map(o => o.points[0]) : []
  return (
    <Dialog title={readOnly ? '复核画面标注' : '画面标注'} close={close} wide>
      <div className="spatial-editor">
        <div className="spatial-toolbar">
          <label>机位<select data-testid="spatial-slot" value={slot} disabled={readOnly}
            onChange={e => changeSlot(p.tracks.find(t => t.channel.slot === e.target.value)!)}>
            {p.tracks.map(t => <option key={t.channel.slot}>{t.channel.slot}</option>)}
          </select></label>
          <button type="button" aria-label="前一帧" disabled={readOnly || frame <= min} onClick={() => move(frame - 1)}>−1</button>
          <label>原片帧<input type="number" min={min} max={max} value={frame} disabled={readOnly}
            data-testid="spatial-frame" onChange={e => move(e.target.valueAsNumber)} /></label>
          <button type="button" aria-label="后一帧" disabled={readOnly || frame >= max} onClick={() => move(frame + 1)}>+1</button>
          <span className="mono">PTS {track.asset.frame_times_s[frame].toFixed(6)} s</span>
        </div>
        <SpatialFrame track={track} frame={frame} active={{kind, points}} others={sameFrame} previousPoints={previousPoints}
          onPoint={readOnly ? undefined : addPoint} onReady={setReady} />
        <div className="spatial-toolbar">
          <label>形状<select value={kind} disabled={readOnly} data-testid="spatial-kind" onChange={e => {
            setKind(e.target.value as Kind); setPoints([])
          }}>
            {Object.entries(kinds).map(([k, title]) => <option key={k} value={k}>{title}</option>)}
          </select></label>
          <label>对象 ID<input data-testid="spatial-track" maxLength={120} value={id} readOnly={readOnly}
            placeholder="如 ball-1" onChange={e => setId(e.target.value)} /></label>
          <label>类别<input data-testid="spatial-label" maxLength={120} value={label} readOnly={readOnly}
            placeholder="如 网球" onChange={e => setLabel(e.target.value)} /></label>
          <label>可见性<select value={visibility} disabled={readOnly}
            data-testid="spatial-visibility" onChange={e => setVisibility(e.target.value as SpatialObservation['visibility'])}>
            <option value="visible">可见</option><option value="occluded">部分遮挡</option>
          </select></label>
        </div>
        {knownObjects.size > 0 && <div className="spatial-toolbar">
          {!readOnly && <label>沿用对象<select aria-label="沿用已有对象" value="" onChange={e => {
            const o = knownObjects.get(e.target.value)
            if (o) { setId(o.track_id); setLabel(o.label); if (kind !== o.kind) {setKind(o.kind); setPoints([])} }
          }}><option value="">选择已标对象</option>{[...knownObjects.values()].map(o =>
            <option key={o.track_id} value={o.track_id}>{o.track_id} · {o.label}</option>)}</select></label>}
          {kind === 'point' && <label><input type="checkbox" checked={historyPoints}
            onChange={e => setHistoryPoints(e.target.checked)} />叠加同机位前 12 个已标点</label>}
        </div>}
        <div className="spatial-actions">
          <small aria-live="polite">{readOnly ? frameLabel(frame) : error || '可加入草稿'} · {points.length} 个顶点</small>
          {!readOnly && <>
            <button type="button" disabled={!points.length} onClick={() => setPoints(points.slice(0,-1))}>撤销顶点</button>
            <button type="button" disabled={!points.length} onClick={() => setPoints([])}>重画</button>
            <button type="button" className="primary" data-testid="spatial-commit" disabled={!!error || !ready}
              onClick={commit}>{initial ? '更新草稿记录' : '加入标注草稿'}</button>
          </>}
        </div>
      </div>
    </Dialog>
  )
}

export function SpatialControl({ name, value, p, change, limit = 512, minimum = 0 }: {
  name: string; value?: AnswerValue; p: Playback; limit?: number; minimum?: number
  change?: (value: AnswerValue | undefined) => void
}) {
  const items = spatialList(value)
  const [index, setIndex] = useState<number | null | undefined>()
  function open(i: number | null) {
    p.stop()
    setIndex(i)
  }
  return (
    <div className="spatial-records">
      {change && <button type="button" disabled={!p.tracks.length || items.length >= limit}
        data-testid={'spatial-open-' + name} onClick={() => open(null)}>在画面上标注</button>}
      {!items.length && minimum === 0 && (value ? <small>已记录空观测</small> : change &&
        <button type="button" onClick={() => change([])}>确认空观测</button>)}
      {items.length > 0 && <ol>{items.map((item, i) => <li key={item.slot+'/'+item.frame+'/'+item.track_id}>
        <button type="button" title={observationName(item)} data-testid={'spatial-record-' + name + '-' + i}
          onClick={() => open(i)}>{observationName(item)}<small>{item.slot} {frameLabel(item.frame)} · {item.visibility === 'visible' ? '可见' : '部分遮挡'}</small></button>
        {change && <button type="button" className="bare danger" aria-label={'删除 '+observationName(item)}
          onClick={() => {
            const next = items.filter((_, n) => n !== i)
            change(next.length ? next : undefined)
          }}>删除</button>}
      </li>)}</ol>}
      {index !== undefined && <Editor p={p} items={items} index={index} limit={limit} close={() => setIndex(undefined)}
        onSave={change ? row => {
          const next = items.slice()
          if (index === null) next.push(row)
          else next[index] = row
          change(next)
        } : undefined} />}
    </div>
  )
}
