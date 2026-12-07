import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { AudioLines, ChevronLeft, ChevronRight, Pause, Play, Repeat, SkipBack, ZoomIn } from 'lucide-react'
import { displayFrame, formatS, type Keyframe, type Segment, type Track } from './model'
import { clamp, frameLabel, frameTime, lastInstant, rates, type Playback } from './usePlayback'
import { jump } from './Inspector'

export type Mark = {
  id: string
  label: string
  source: string
  value: Keyframe | Segment
}

function Waveform({ track }: { track: Track }) {
  const [peaks, setPeaks] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    async function decode() {
      const audio = await fetch(track.asset.media_url, { signal: controller.signal })
      if (!audio.ok) return
      const ctx = new OfflineAudioContext(1, 1, 11025)
      const samples = await ctx.decodeAudioData(await audio.arrayBuffer())
      if (controller.signal.aborted) return
      const data = samples.getChannelData(0)
      const start = track.asset.frame_times_s[track.clip.start_frame]
      const width = (track.end - start) / 1200
      const values = Array.from({ length: 1200 }, (_, i) => {
        const a = Math.floor((start + width * i) * samples.sampleRate)
        const b = Math.min(data.length, Math.ceil((start + width * (i + 1)) * samples.sampleRate))
        let peak = 0
        for (let j = a; j < b; j++) peak = Math.max(peak, Math.abs(data[j]))
        return peak
      })
      const gain = 10 / Math.max(0.001, ...values)
      setPeaks(
        values
          .map((v, i) => 'M' + i + ',' + (10 - v * gain).toFixed(1) + 'v' + (2 * v * gain).toFixed(1))
          .join(''),
      )
    }
    void decode().catch(() => setPeaks(''))
    return () => controller.abort()
  }, [track.asset.id, track.clip.id])
  return (
    <svg viewBox="0 0 1200 20" preserveAspectRatio="none" className="wb-wave">
      <path d={peaks} />
    </svg>
  )
}

function Transport({ p, zoom, onZoom }: { p: Playback; zoom: number; onZoom: (n: number) => void }) {
  const [typed, setTyped] = useState<string>()
  return (
    <div className="wb-transport">
      <button title="跳至起点" onClick={() => p.seek(0)}>
        <SkipBack size={15} />
      </button>
      <button className="mono" title="后退10帧 [Shift+←]" onClick={() => p.step(-10)}>
        −10
      </button>
      <button aria-label="上一帧" data-testid="step-prev" title="上一帧 [← / A]" onClick={() => p.step(-1)}>
        <ChevronLeft size={17} />
      </button>
      <button
        className="primary"
        data-testid="play-toggle"
        title="播放或暂停 [Space] · 穿梭 [J/K/L]"
        onClick={p.toggle}
      >
        {p.direction ? <Pause size={16} /> : <Play size={16} />}
      </button>
      <button aria-label="下一帧" data-testid="step-next" title="下一帧 [→ / D]" onClick={() => p.step(1)}>
        <ChevronRight size={17} />
      </button>
      <button className="mono" title="前进10帧 [Shift+→]" onClick={() => p.step(10)}>
        +10
      </button>
      {typed === undefined ? (
        <button
          className="bare mono"
          data-testid="time-readout"
          title="输入样本秒数或 #原片帧号"
          onClick={() => {
            p.seek(p.time)
            setTyped(String(p.time))
          }}
        >
          {p.time.toFixed(3)} / {formatS(p.duration)}
        </button>
      ) : (
        <input
          className="mono"
          autoFocus
          placeholder="秒数或 #帧号"
          aria-label="秒数或 #帧号"
          onFocus={(e) => e.target.select()}
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          onBlur={() => setTyped(undefined)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setTyped(undefined)
            if (e.key !== 'Enter') return
            const clean = typed.trim()
            const t = clean.startsWith('#') ? frameTime(p.driver, Number(clean.slice(1))) : Number(clean)
            if (!clean || !Number.isFinite(t)) return
            p.seek(t)
            setTyped(undefined)
          }}
        />
      )}
      <div className="spacer" />
      <button title={'设循环起点 [I] · ' + formatS(p.loop.a)} onClick={() => p.limit('a')}>
        A
      </button>
      <button title={'设循环出点 [O] · ' + formatS(p.loop.b)} onClick={() => p.limit('b')}>
        B
      </button>
      <button
        aria-pressed={p.loop.active}
        title={'A–B 循环 · ' + formatS(p.loop.a) + ' 到 ' + formatS(p.loop.b)}
        onClick={() => p.setLoop({ ...p.loop, active: !p.loop.active })}
      >
        <Repeat size={15} />
      </button>
      <select
        title="步进参考通道"
        aria-label="步进参考通道"
        value={p.driver.channel.slot}
        onChange={(e) => {
          p.setDriver(e.target.value)
          e.target.blur()
        }}
      >
        {p.tracks.map((t) => (
          <option key={t.channel.slot}>{t.channel.slot}</option>
        ))}
      </select>
      <select
        aria-label="播放速度"
        title="播放速度"
        className="mono"
        value={p.rate}
        onChange={(e) => {
          p.speed(Number(e.target.value))
          e.target.blur()
        }}
      >
        {rates.map((v) => (
          <option key={v} value={v}>
            {v}×
          </option>
        ))}
      </select>
      <ZoomIn size={15} />
      <input
        type="range"
        min={1}
        max={64}
        value={zoom}
        aria-label="时间轴缩放"
        title={'缩放 [Ctrl+滚轮] · ' + zoom + '×'}
        onChange={(e) => onZoom(Number(e.target.value))}
      />
    </div>
  )
}

type Props = { p: Playback; marks: Mark[]; align: boolean; setOffset: (slot: string, n: number) => void }
type Range = { low: number; high: number }
export function Timeline({ p, marks, align, setOffset }: Props) {
  const root = useRef<HTMLDivElement>(null)
  const lanes = useRef<HTMLDivElement>(null)
  const [zoom, setZoom] = useState(1)
  const [center, setCenter] = useState(0)
  const [fixed, setFixed] = useState<Range>()
  const [hover, setHover] = useState<number>()
  const [wave, setWave] = useState<Record<string, boolean>>({})
  const [dragInfo, setDragInfo] = useState<{ slot: string; offset: number; delta: number }>()
  const drag = useRef<{ slot: string; x: number; offset: number; scale: number }>()
  const min = Math.min(0, ...p.tracks.map((t) => -t.channel.offset_s))
  const max = Math.max(...p.tracks.map((t) => t.end - t.origin))
  const span = (max - min) / zoom
  const start = clamp(center - span / 2, min, max - span)
  const { low, high } = fixed ?? { low: start, high: start + span }
  function magnify(v: number) {
    setZoom(clamp(v, 1, 64))
    setCenter(p.time)
  }
  useEffect(() => {
    if (!fixed && (p.time < low || p.time > high)) setCenter(p.time)
  }, [p.time, low, high, fixed])
  useEffect(() => {
    const panel = root.current!
    function wheel(e: WheelEvent) {
      if (!e.ctrlKey) return
      e.preventDefault()
      setCenter(p.time)
      setZoom((z) => clamp(e.deltaY < 0 ? z * 2 : z / 2, 1, 64))
    }
    panel.addEventListener('wheel', wheel, { passive: false })
    return () => panel.removeEventListener('wheel', wheel)
  }, [p.time])
  const percent = (t: number) => (100 * (t - low)) / (high - low)
  const part = (a: number, b: number) => ({ left: percent(a) + '%', width: percent(b) - percent(a) + '%' })
  const coordinate = (e: PointerEvent) => {
    const bounds = lanes.current!.getBoundingClientRect()
    return low + ((high - low) * (e.clientX - bounds.left)) / bounds.width
  }
  const trackAt = (slot: string) => p.tracks.find((t) => t.channel.slot === slot)
  const unit = 10 ** Math.floor(Math.log10((high - low) / 7))
  const tick = [1, 2, 5, 10].find((m) => m * unit >= (high - low) / 7)! * unit
  const labels = Array.from({ length: 9 }, (_, i) => (Math.ceil(low / tick) + i) * tick).filter(
    (x) => x < high,
  )
  return (
    <section className="wb-dock" ref={root}><div className="panel-strip"><span>时间轴</span><small>播放控制</small></div>
      <Transport p={p} zoom={zoom} onZoom={magnify} />
      <div className="wb-tracks">
        <div className="wb-legends">
          <div>样本时间</div>
          <div>{align ? '事件锚点' : '标注轨'}</div>
          {p.tracks.map((t) => (
            <div key={t.channel.slot}>
              <span title={t.channel.slot}>{t.channel.slot}</span>
              {t.asset.has_audio && (
                <button
                  aria-pressed={!!wave[t.channel.slot]}
                  className="bare"
                  title="切换音轨波形参考"
                  onClick={() => setWave({ ...wave, [t.channel.slot]: !wave[t.channel.slot] })}
                >
                  <AudioLines size={13} />
                </button>
              )}
            </div>
          ))}
        </div>
        <div
          className="wb-lanes"
          ref={lanes}
          onPointerMove={(e) => setHover(coordinate(e))}
          onPointerLeave={() => setHover(undefined)}
        >
          <div className="wb-axis mono">
            {p.loop.active && <div className="wb-loop" style={part(p.loop.a, p.loop.b)} />}
            {labels.map((t) => {
              const pct = percent(t)
              return (
                <span
                  key={t}
                  className={pct > 88 ? 'edge-end' : ''}
                  style={{ left: pct + '%' }}
                >
                  {+t.toFixed(4)}s
                  {zoom >= 4 && t >= 0 && t < p.duration && ' · ' + frameLabel(displayFrame(p.driver, t))}
                </span>
              )
            })}
            <input
              aria-label="样本时间"
              type="range"
              step="any"
              data-testid="sample-time"
              min={low}
              max={high}
              value={p.time}
              onChange={(e) => p.seek(Number(e.target.value))}
            />
          </div>
          <div
            className="wb-markers"
            onPointerDown={(e) => {
              if (e.target === e.currentTarget) p.seek(coordinate(e))
            }}
          >
            {marks.map((mark) => {
              const v = mark.value
              const track = trackAt(v.slot)
              if (!track) return
              const point = 'frame' in v
              const first = point ? v.frame : v.start_frame
              const t = frameTime(track, first)
              const end = point ? t : (track.asset.frame_times_s[v.end_frame + 1] ?? track.end) - track.origin
              if (end < low || t > high) return
              const detail =
                mark.label +
                ' · ' +
                v.slot +
                ' ' +
                frameLabel(first) +
                (point ? '' : ' – ' + frameLabel(v.end_frame))
              return (
                <button
                  key={mark.id}
                  type="button"
                  className={'wb-mark ' + mark.source + (point ? ' point' : ' segment')}
                  style={point ? { left: 'clamp(6px, ' + percent(t) + '%, 100% - 6px)' } : part(t, end)}
                  data-testid={'marker-' + mark.id}
                  title={detail}
                  aria-label={detail}
                  onClick={() => {
                    if (align && point) p.previewFrame(track, first)
                    else jump(p, v)
                  }}
                />
              )
            })}
          </div>
          {p.tracks.map((t) => {
            const { slot, offset_s } = t.channel
            return (
              <div
                key={slot}
                className="wb-track"
                data-testid={'track-' + slot}
                title={align ? '左右拖动改变偏移 · 向左拖动增加偏移' : '蓝色为公共区间，灰色为区间外原片'}
                onPointerDown={(e) => {
                  if (e.button !== 0) return
                  if (!align) {
                    p.seek(coordinate(e))
                    return
                  }
                  p.seek(p.time)
                  drag.current = {
                    slot,
                    x: e.clientX,
                    offset: offset_s,
                    scale: (high - low) / e.currentTarget.clientWidth,
                  }
                  setFixed({ low, high })
                  e.currentTarget.setPointerCapture(e.pointerId)
                }}
                onPointerMove={(e) => {
                  const d = drag.current
                  if (d && d.slot === slot && e.currentTarget.hasPointerCapture(e.pointerId)) {
                    const step = e.shiftKey ? 0.0001 : 0.001
                    const raw = d.offset + (d.x - e.clientX) * d.scale
                    const snapped = Math.max(0, Math.round(raw / step) * step)
                    setOffset(slot, snapped)
                    setDragInfo({ slot, offset: snapped, delta: snapped - d.offset })
                  }
                }}
                onLostPointerCapture={() => {
                  drag.current = undefined
                  setDragInfo(undefined)
                  setFixed(undefined)
                }}
              >
                <div className="wb-interval" style={part(-offset_s, t.end - t.origin)} />
                <div className="wb-overlap" style={part(0, p.duration)} />
                {wave[slot] && (
                  <div style={part(-offset_s, t.end - t.origin)}>
                    <Waveform track={t} />
                  </div>
                )}
                <b className="mono">+{formatS(offset_s)}</b>
              </div>
            )
          })}
          <div className="wb-head" style={{ left: clamp(percent(p.time), 0, 100) + '%' }} />
        </div>
      </div>
      {dragInfo && (
        <div className="wb-hover wb-drag-hint mono">
          {dragInfo.slot} 偏移 +{dragInfo.offset.toFixed(3)} s（
          {(dragInfo.delta >= 0 ? '+' : '') + (dragInfo.delta * 1000).toFixed(0)} ms · ← 跳过更多开头 / → 减少跳过）
        </div>
      )}
      {!dragInfo && hover !== undefined && (
        <div className="wb-hover mono">
          {formatS(hover)}{' '}
          {p.tracks
            .map(
              (t) =>
                t.channel.slot +
                ' ' +
                (hover < -t.channel.offset_s || hover >= t.end - t.origin
                  ? '—'
                  : frameLabel(displayFrame(t, hover))),
            )
            .join(' · ')}
        </div>
      )}
    </section>
  )
}
