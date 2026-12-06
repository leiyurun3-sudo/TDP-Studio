import { useEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
import { displayFrame, type Clip, type Track } from './model'

type Props = {
  track: Track
  clips: Clip[]
  first: number
  last: number
  frame: number
  seek: (frame: number) => void
  mark: (edge: 'in' | 'out', frame: number) => void
  preview: (clip: Clip) => void
}

function pack(clips: Clip[]) {
  const lanes: Clip[][] = []
  for (const clip of [...clips].sort((a, b) => a.start_frame - b.start_frame)) {
    const lane = lanes.find((row) => row.at(-1)!.end_frame < clip.start_frame)
    if (lane) lane.push(clip)
    else lanes.push([clip])
  }
  return lanes
}
type Drag = 'seek' | 'in' | 'out'

export function ClipTimeline({ track, clips, first, last, frame, seek, mark, preview }: Props) {
  const [zoom, setZoom] = useState(1)
  const scroll = useRef<HTMLDivElement>(null)
  const rail = useRef<HTMLDivElement>(null)
  const drag = useRef<Drag>()
  const lanes = useMemo(() => pack(clips), [clips])
  const times = track.asset.frame_times_s
  const duration = track.end - track.origin
  const position = (index: number) => (((times[index] ?? track.end) - track.origin) / duration) * 100
  const rect = (a: number, b: number) => ({
    left: position(a) + '%',
    width: position(b + 1) - position(a) + '%',
  })
  const percent = position(frame)
  useEffect(() => {
    const view = scroll.current
    if (!view || !rail.current || drag.current) return
    const x = (rail.current.offsetWidth * percent) / 100
    if (x < view.scrollLeft || x >= view.scrollLeft + view.clientWidth - 16) {
      view.scrollLeft = x - view.clientWidth * 0.5
    }
  }, [percent, zoom])
  function move(e: PointerEvent) {
    const kind = drag.current
    if (!kind || !rail.current?.hasPointerCapture(e.pointerId)) return
    const bounds = rail.current.getBoundingClientRect()
    const seconds = ((e.clientX - bounds.x) / bounds.width) * duration
    const index = displayFrame(track, seconds)
    if (kind === 'seek') seek(index)
    else {
      // The out handle sits on the exclusive time boundary *after* the inclusive end frame.
      const t = track.origin + seconds
      const nearest = index + (t - times[index] > (times[index + 1] ?? track.end) - t ? 1 : 0)
      mark(kind, kind === 'in' ? Math.min(nearest, last) : Math.max(first, nearest - 1))
    }
  }
  function start(e: PointerEvent, kind: Drag) {
    if (!e.isPrimary || e.button !== 0) return
    e.stopPropagation()
    drag.current = kind
    rail.current?.setPointerCapture(e.pointerId)
    if (kind === 'seek') move(e)
  }
  const divisions = 4 * zoom
  return (
    <div className="clip-timeline">
      <div className="clip-timeline-head">
        <span>
          原片时间 <small className="mono">/ s</small>
        </span>
        <label>
          时间轴缩放{' '}
          <select className="mono" value={zoom} onChange={(e) => setZoom(Number(e.target.value))}>
            {[1, 2, 4, 8, 16, 32].map((n) => (
              <option key={n} value={n}>
                {n}×
              </option>
            ))}
          </select>
        </label>
      </div>
      <div ref={scroll} className="clip-scroll">
        <div
          ref={rail}
          data-testid="clip-rail"
          className="clip-rail"
          style={{ width: zoom * 100 + '%' }}
          onPointerMove={move}
          onLostPointerCapture={() => {
            drag.current = undefined
          }}
        >
          <div className="clip-ruler mono" data-testid="clip-ruler" onPointerDown={(e) => start(e, 'seek')}>
            {Array.from({ length: divisions + 1 }, (_, i) => (
              <span key={i} style={{ left: (i * 100) / divisions + '%' }}>
                {(track.origin + (duration * i) / divisions).toFixed(3)}
              </span>
            ))}
          </div>
          <div className="clip-band" onPointerDown={(e) => start(e, 'seek')}>
            <div className="clip-selection" style={rect(first, last)} />
            <button
              className="clip-grip in"
              title="拖动入点 [I]"
              style={{ left: position(first) + '%' }}
              onPointerDown={(e) => start(e, 'in')}
              data-testid="clip-in"
            />
            <button
              className="clip-grip out"
              title="拖动出点 [O]"
              style={{ left: position(last + 1) + '%' }}
              onPointerDown={(e) => start(e, 'out')}
              data-testid="clip-out"
            />
          </div>
          {lanes.map((row, index) => (
            <div className="clip-band saved" key={index}>
              {row.map((c) => (
                <button
                  key={c.id}
                  title={c.name + ' · #' + c.start_frame + '–' + c.end_frame}
                  className="clip-block"
                  onClick={() => preview(c)}
                  style={rect(c.start_frame, c.end_frame)}
                >
                  {c.name}{' '}
                  <span className="mono">
                    #{c.start_frame}–{c.end_frame}
                  </span>
                </button>
              ))}
            </div>
          ))}
          <i className="clip-head" style={{ left: percent + '%' }} />
        </div>
      </div>
    </div>
  )
}
