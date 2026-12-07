import { useEffect, useRef, useState, type PointerEvent } from 'react'
import type { Point2D, SpatialObservation, Track } from './model'
import { useVideoSource } from './useVideoSource'
import './spatial.css'

type Shape = Pick<SpatialObservation, 'kind' | 'points'>

export function Outline({ shape, width, height }: { shape: Shape; width: number; height: number }) {
  const xy = shape.points.map(([x, y]) => [x * width, y * height])
  const radius = Math.max(width, height) / 275
  const data = xy.map(pair => pair.join(',')).join(' ')
  return (
    <>
      {shape.kind === 'box' && xy.length === 2 && (
        <rect x={Math.min(xy[0][0], xy[1][0])} y={Math.min(xy[0][1], xy[1][1])}
          width={Math.abs(xy[0][0] - xy[1][0])} height={Math.abs(xy[0][1] - xy[1][1])} />
      )}
      {shape.kind === 'polygon' && xy.length > 2 && <polygon points={data} />}
      {(shape.kind === 'polyline' || (shape.kind === 'polygon' && xy.length < 3)) && <polyline points={data} />}
      {xy.map(([x, y], i) => <circle key={i} cx={x} cy={y} r={radius} />)}
    </>
  )
}

type Props = {
  track: Track
  frame: number
  active: Shape
  others: SpatialObservation[]
  previousPoints: Point2D[]
  onPoint?: (point: Point2D) => void
  onReady: (ready: boolean) => void
}

// Both layers share the media's rendered orientation, aspect ratio and centered
// letterbox. The inverse SVG transform rejects clicks on the letterbox itself.
export function SpatialFrame({ track, frame, active, others, previousPoints, onPoint, onReady }: Props) {
  const { asset } = track
  const source = useVideoSource(asset)
  const media = useRef<HTMLVideoElement>(null)
  const [dimensions, setDimensions] = useState([asset.width, asset.height])
  const [status, setStatus] = useState('正在定位原片帧…')
  const [confirmed, setConfirmed] = useState('')
  const [attempt, setAttempt] = useState(0)
  const key = asset.id + '/' + frame
  const ready = confirmed === key
  const pts = asset.frame_times_s[frame]
  const end = asset.frame_times_s[frame + 1] ?? asset.media_end_s
  const previous = useRef<{ source: string; frame: number }>()
  useEffect(() => {
    const video = media.current
    onReady(false)
    setConfirmed('')
    setStatus('正在定位原片帧…')
    if (!source || !video) return
    if (typeof video.requestVideoFrameCallback !== 'function') {
      setStatus('当前浏览器无法核验画面时间戳。请使用支持逐帧回调的浏览器。')
      return
    }
    let handle = 0
    let disposed = false
    let timer = 0
    function accept() {
      if (disposed) return
      window.clearTimeout(timer)
      setConfirmed(key)
      setStatus('')
      onReady(true)
    }
    function watch(_: number, metadata: VideoFrameCallbackMetadata) {
      if (disposed || !video) return
      // Browser PTS can be rounded to a microsecond. A sub-frame tolerance
      // prevents an adjacent image from satisfying the requested frame.
      const tolerance = Math.min(0.00001, (end - pts) / 4, frame ? (pts - asset.frame_times_s[frame - 1]) / 4 : Infinity)
      if (Math.abs(metadata.mediaTime - pts) <= tolerance) {
        previous.current = { source: source!, frame }
        accept()
      } else {
        previous.current = undefined
        handle = video.requestVideoFrameCallback(watch)
      }
    }
    function seek() {
      if (!video || video.readyState < 1) return
      if (video.videoWidth && video.videoHeight) {
        setDimensions([video.videoWidth, video.videoHeight])
      }
      video.pause()
      const target = (pts + end) / 2
      if (previous.current && previous.current.source === source && previous.current.frame === frame &&
          !video.seeking && video.currentTime >= pts && video.currentTime < end) accept()
      else video.currentTime = target
    }
    const fail = () => setStatus('未取得目标帧。请重新定位，或检查此机位的原片。')
    handle = video.requestVideoFrameCallback(watch)
    timer = window.setTimeout(fail, 7500)
    video.addEventListener('loadedmetadata', seek)
    video.addEventListener('error', fail)
    seek()
    return () => {
      disposed = true
      window.clearTimeout(timer)
      video.cancelVideoFrameCallback(handle)
      video.removeEventListener('loadedmetadata', seek)
      video.removeEventListener('error', fail)
    }
  }, [source, asset.frame_times_s, end, frame, key, pts, attempt, onReady])

  const [width, height] = dimensions
  function pick(e: PointerEvent<SVGSVGElement>) {
    if (!ready || !onPoint || e.button !== 0 || !e.isPrimary) return
    const matrix = e.currentTarget.getScreenCTM()
    if (!matrix) return
    const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse())
    const x = pt.x / width, y = pt.y / height
    if (x < 0 || x > 1 || y < 0 || y > 1) return
    onPoint([Number(x.toFixed(7)), Number(y.toFixed(7))])
  }
  return (
    <div className="spatial-stage">
      <video key={asset.id} ref={media} muted playsInline preload="auto" src={source} aria-label="标注原片" />
      <svg viewBox={'0 0 ' + width + ' ' + height} preserveAspectRatio="xMidYMid meet"
        data-testid="spatial-stage" data-ready={ready} aria-label="标注画布"
        onPointerDown={pick} style={{ cursor: onPoint && ready ? 'crosshair' : 'default' }}>
        {ready && <>
          <g className="spatial-trail"><Outline shape={{kind:'polyline', points:previousPoints}} width={width} height={height} /></g>
          <g className="spatial-other">{others.map(observation => <Outline key={observation.track_id} shape={observation} width={width} height={height} />)}</g>
          <g className="spatial-active"><Outline shape={active} width={width} height={height} /></g>
        </>}
      </svg>
      {status && <div className="spatial-state" role="status">{status}
        {status.startsWith('未取得') && <button type="button" onClick={() => setAttempt(n => n + 1)}>重试</button>}
      </div>}
    </div>
  )
}
