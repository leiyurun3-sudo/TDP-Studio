import { useVideoSource } from './useVideoSource'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Crosshair, Expand, Minimize, Volume2, VolumeX } from 'lucide-react'
import { displayFrame, formatS, type SpatialObservation, type Track } from './model'
import { MonitorGeometry } from './MonitorGeometry'
import { clamp, frameLabel, frameTime, seekMedia, type Playback } from './usePlayback'

type Props = {
  track: Track
  overlay: SpatialObservation[]
  p: Playback
  align: boolean
  enlarged: boolean
  compact: boolean
  selected?: number
  setOffset: (slot: string, value: number) => void
  pin: (slot: string, n: number) => void
  focus: () => void
  enlarge: () => void
  notify: (msg: string, error?: boolean) => void
}

export function Monitor({
  track,
  overlay,
  p,
  align,
  selected,
  pin,
  setOffset,
  enlarge,
  enlarged,
  focus,
  compact,
  notify,
}: Props) {
  const { asset, clip, channel } = track
  const videoSource = useVideoSource(asset)
  const slot = channel.slot
  const [audio, setAudio] = useState(false)
  const [loading, setLoading] = useState(true)
  const [showLoading, setShowLoading] = useState(false)
  const [seeking, setSeeking] = useState(false)
  const [failed, setFailed] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  useEffect(() => {
    if (!loading) {
      setShowLoading(false)
      return
    }
    const timer = window.setTimeout(() => setShowLoading(true), 160)
    return () => window.clearTimeout(timer)
  }, [loading])
  const area = useRef<HTMLDivElement>(null)
  const monitorVideo = useRef<HTMLVideoElement | null>(null)
  const imageTransform = 'translate(' + pan.x + 'px,' + pan.y + 'px) scale(' + zoom + ')'
  const n = p.independent[slot] ?? displayFrame(track, p.time)
  const [typed, setTyped] = useState('')
  const [editing, setEditing] = useState(false)
  function choose(value: string) {
    const next = Number(value)
    setTyped(value)
    if (!value || !Number.isInteger(next) || next < clip.start_frame || next > clip.end_frame) return
    p.previewFrame(track, next)
    if (p.videos.get(slot)?.seeking) setSeeking(true)
  }
  function shift(direction: number) {
    const pts = asset.frame_times_s
    const interval = (pts[n + 1] ?? asset.media_end_s) - pts[n]
    setOffset(slot, channel.offset_s + (direction > 0 ? interval : -(n ? pts[n] - pts[n - 1] : interval)))
  }
  function magnify(scale: number) {
    setZoom(scale)
    setPan({ x: 0, y: 0 })
  }
  useEffect(() => {
    const root = area.current!
    function wheel(e: WheelEvent) {
      if (e.ctrlKey || !e.deltaY) return
      e.preventDefault()
      magnify(clamp(zoom * (e.deltaY < 0 ? 2 : 0.5), 1, 4))
    }
    root.addEventListener('wheel', wheel, { passive: false })
    return () => root.removeEventListener('wheel', wheel)
  }, [zoom])

  return (
    <div className={'wb-monitor' + (compact ? ' wb-thumb' : '')}>
      <div className="wb-camera-head">
        <button type="button" className="bare" onClick={focus} title={'设为主画面 · ' + slot}>
          {slot}
        </button>
        <span title={clip.name}>{clip.name}</span>
        <small className="mono" title={asset.width + ' × ' + asset.height + ' · 平均帧率'}>
          {asset.height}p · {Number(asset.fps.toFixed(2))}fps
        </small>
        <b className="mono">+{channel.offset_s.toFixed(3)}s</b>
      </div>
      <div
        className="wb-image"
        ref={area}
        style={
          {
            aspectRatio: asset.width + '/' + asset.height,
            '--wb-ratio': asset.width / asset.height,
            cursor: zoom > 1 ? 'grab' : compact ? 'pointer' : 'default',
          } as CSSProperties
        }
        onClick={() => {
          if (compact && zoom === 1) focus()
        }}
        onDoubleClick={() => {
          if (!compact) enlarge()
        }}
        onPointerDown={(e) => {
          if (zoom > 1) e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={(e) => {
          if (!e.currentTarget.hasPointerCapture(e.pointerId)) return
          const rect = e.currentTarget.getBoundingClientRect()
          const x = (rect.width * (zoom - 1)) / 2,
            y = (rect.height * (zoom - 1)) / 2
          setPan((prev) => ({ x: clamp(prev.x + e.movementX, -x, x), y: clamp(prev.y + e.movementY, -y, y) }))
        }}
      >
        <video
          muted={!audio}
          playsInline
          preload="auto"
          data-testid={'video-' + slot}
          src={videoSource}
          ref={(el) => {
            monitorVideo.current = el
            if (el) p.videos.set(slot, el)
            else p.videos.delete(slot)
          }}
          style={{ transform: imageTransform }}
          onLoadedMetadata={(e) =>
            seekMedia(e.currentTarget, track, slot in p.independent ? frameTime(track, n) : p.time)
          }
          onLoadedData={() => setLoading(false)}
          onSeeking={() => setSeeking(true)}
          onSeeked={() => setSeeking(false)}
          onError={() => {
            setFailed(true)
            p.stop()
            notify(slot + ' 无法播放，请检查视频编码或媒体文件', true)
          }}
        />
        <MonitorGeometry video={monitorVideo} source={videoSource} track={track} frame={n}
          observations={overlay} paused={!p.direction && !seeking && !failed && !loading} transform={imageTransform} />
        {(failed || showLoading) && <div className="wb-loading">{failed ? '无法解码视频' : '加载画面…'}</div>}
      </div>
      <div className="wb-camera-foot">
        <span className="mono">
          <span className="wb-long">原片帧 </span>
          {frameLabel(n)}
        </span>
        <small className="mono">PTS {formatS(asset.frame_times_s[n])}</small>
        <div className="spacer" />
        <button
          type="button"
          className="bare mono"
          title="切换画面缩放 · 放大后可拖动"
          onClick={() => magnify(zoom === 4 ? 1 : zoom * 2)}
        >
          {zoom}×
        </button>
        <button
          type="button"
          className="bare"
          disabled={!asset.has_audio}
          title={asset.has_audio ? (audio ? '静音' : '开声') : '无音轨'}
          data-testid={'audio-' + slot}
          onClick={() => setAudio(!audio)}
        >
          {audio ? <Volume2 size={14} /> : <VolumeX size={14} />}
        </button>
        <button
          type="button"
          className="bare"
          title={enlarged ? '退出全屏检视' : '单机位全屏检视'}
          onClick={enlarge}
        >
          {enlarged ? <Minimize size={14} /> : <Expand size={14} />}
        </button>
      </div>
      {align && (
        <div className="wb-calibrate">
          <div className="wb-row">
            <button
              type="button"
              title="本路前一帧"
              disabled={n <= clip.start_frame}
              onClick={() => choose(String(n - 1))}
            >
              −
            </button>
            <input
              type="number"
              aria-label={slot + ' 原片帧'}
              data-testid={'event-frame-' + slot}
              className="mono"
              min={clip.start_frame}
              max={clip.end_frame}
              value={editing ? typed : n}
              onFocus={() => {
                setTyped(String(n))
                setEditing(true)
              }}
              onBlur={() => setEditing(false)}
              onChange={(e) => choose(e.target.value)}
            />
            <button
              type="button"
              title="本路后一帧"
              disabled={n >= clip.end_frame}
              onClick={() => choose(String(n + 1))}
            >
              +
            </button>
            <button
              type="button"
              disabled={failed || loading || seeking || (editing && (!typed || Number(typed) !== n))}
              title="设为同步事件锚点"
              data-testid={'event-select-' + slot}
              aria-pressed={selected === n}
              onClick={() => {
                p.previewFrame(track, n)
                pin(slot, n)
              }}
            >
              <Crosshair size={14} />
              {selected === n ? '已设锚点' : '设为锚点'}
            </button>
          </div>
          <div className="wb-row">
            <small>偏移</small>
            <button type="button" onClick={() => shift(-1)}>
              −1帧
            </button>
            <button type="button" onClick={() => setOffset(slot, channel.offset_s - 0.01)}>
              −10ms
            </button>
            <button type="button" onClick={() => setOffset(slot, channel.offset_s + 0.01)}>
              +10ms
            </button>
            <button type="button" onClick={() => shift(1)}>
              +1帧
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
