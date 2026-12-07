import { useLayoutEffect, useRef, useState, type RefObject } from 'react'
import type { SpatialObservation, Track } from './model'
import { Outline } from './SpatialFrame'

type Presented = { source: string; pts: number }
type Props = {
  video: RefObject<HTMLVideoElement | null>
  source?: string
  track: Track
  frame: number
  paused: boolean
  observations: SpatialObservation[]
  transform: string
}

export function MonitorGeometry({ video, source, track, frame, paused, observations, transform }: Props) {
  const latest = useRef<Presented | null>(null)
  const [painted, setPainted] = useState<Presented | null>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  // A video can already be paused on a labeled frame when the user enables its
  // layer. Remember actual decoded presentation times even while the layer is off.
  useLayoutEffect(() => {
    const el = video.current
    latest.current = null
    setPainted(null)
    if (!el || !source || !el.requestVideoFrameCallback) return
    const observer = new ResizeObserver(([entry]) => {
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    observer.observe(el)
    const update = () => {
      setPainted(el.paused && !el.seeking && el.readyState >= 2 ? latest.current : null)
    }
    let active = true
    let handle = 0
    function watch(_: number, meta: VideoFrameCallbackMetadata) {
      if (!active || !el || !source) return
      latest.current = { source, pts: meta.mediaTime }
      if (el.paused) update()
      handle = el.requestVideoFrameCallback(watch)
    }
    handle = el.requestVideoFrameCallback(watch)
    for (const event of ['seeking','seeked','pause','playing','emptied','error']) el.addEventListener(event, update)
    return () => {
      active = false
      el.cancelVideoFrameCallback(handle)
      for (const event of ['seeking','seeked','pause','playing','emptied','error']) el.removeEventListener(event, update)
      observer.disconnect()
    }
  }, [video, source])
  if (!paused || !painted || painted.source !== source || !observations.length || !size.width || !size.height) return null
  const { asset, channel } = track
  const pts = asset.frame_times_s
  const before = frame ? pts[frame] - pts[frame - 1] : Infinity
  const after = (pts[frame + 1] ?? asset.media_end_s) - pts[frame]
  if (Math.abs(painted.pts - pts[frame]) > Math.min(0.00001, before / 4, after / 4)) return null
  const rows = observations.filter(item => item.slot === channel.slot && item.frame === frame)
  const width = video.current?.videoWidth, height = video.current?.videoHeight
  if (!rows.length || !width || !height) return null
  return (
    <svg className="monitor-geometry" data-testid={'monitor-geometry-' + channel.slot} data-frame={frame}
      aria-label={'画面标注 · ' + channel.slot + ' · 原片第 ' + frame + ' 帧'}
      style={{width:size.width,height:size.height,transform:'translate(-50%, -50%) '+transform}}
      viewBox={'0 0 '+width+' '+height} preserveAspectRatio="xMidYMid meet">
      {rows.map((item, i) => {
        const [x, y] = item.points[0]
        const fontSize = Math.max(width, height) / 70
        return <g key={item.track_id+'/'+i} data-track-id={item.track_id} data-kind={item.kind}
          className={'monitor-shape ' + (item.visibility === 'occluded' ? 'occluded' : '')}>
          <title>{item.label} · {item.track_id}</title>
          <Outline shape={item} width={width} height={height}/>
          <text x={x*width} y={Math.max(fontSize, y*height-fontSize/2)} fontSize={fontSize}
            textAnchor={x < 0.76 ? 'start' : 'end'}>{item.label} · {item.track_id}</text>
        </g>
      })}
    </svg>
  )
}
