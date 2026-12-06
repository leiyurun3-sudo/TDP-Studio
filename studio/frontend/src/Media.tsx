import { useVideoSource } from './useVideoSource'
import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Pause,
  Play,
  Repeat2,
  Volume2,
  VolumeX,
  Upload,
} from 'lucide-react'
import { ItemActions } from './ManagementDialog'
import { ClipTimeline } from './ClipTimeline'
import { rates, seekMedia, useShortcuts } from './usePlayback'
import {
  displayFrame,
  formatS,
  post,
  useClocks,
  type Asset,
  type Clip,
  type ManagementProps,
  type Track,
} from './model'

function upload(file: File, progress: (pct: number) => void) {
  return new Promise<Asset>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/assets/stream?' + new URLSearchParams({ name: file.name }))
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(Math.floor((e.loaded / e.total) * 100))
    }
    xhr.upload.onload = () => progress(100)
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response)
      else reject(new Error(xhr.response?.detail ?? '导入失败，HTTP ' + xhr.status))
    }
    xhr.onerror = () => reject(new Error('连接中断'))
    xhr.send(file)
  })
}

export function Media(props: ManagementProps) {
  const { ws, run, busy, notify } = props
  const [selected, setSelected] = useState('')
  const [query, setQuery] = useState('')
  const [drag, setDrag] = useState(false)
  const [progress, setProgress] = useState<{ name: string; percent: number }>()
  const filtered = ws.assets.filter((a) => a.name.toLowerCase().includes(query.trim().toLowerCase()))
  const id = filtered.find((a) => a.id === selected)?.id ?? filtered[0]?.id
  const clock = useClocks(ws, id ? [id] : [])
  const asset = clock.ws.assets.find((a) => a.id === id)
  const counts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const c of ws.clips) counts.set(c.asset_id, (counts.get(c.asset_id) ?? 0) + 1)
    return counts
  }, [ws.clips])
  async function add(files: FileList | null) {
    if (!files?.length || busy || progress) return
    const batch = Array.from(files)
    const errors: string[] = []
    // Finish the batch and refresh successful imports even if a later file fails.
    const ok = await run(async () => {
      for (const [i, file] of batch.entries()) {
        const mark = (percent: number) =>
          setProgress({ name: i + 1 + '/' + batch.length + ' · ' + file.name, percent })
        mark(0)
        try {
          const uploaded = await upload(file, mark)
          setQuery('')
          setSelected(uploaded.id)
        } catch (e) {
          errors.push(file.name + ' · ' + (e instanceof Error ? e.message : String(e)))
        }
      }
    }, '视频导入完成')
    setProgress(undefined)
    if (ok && errors.length) notify(errors.join(' / '), true)
  }
  return (
    <div className="manage media">
      <aside className="manage-list">
        <div className="manage-heading">
          <h2>
            原始素材 <span className="mono">{ws.assets.length}</span>
          </h2>
        </div>
        <label
          className={'media-drop ' + (drag ? 'dragging' : '')}
          onDragOver={(e) => {
            e.preventDefault()
            setDrag(true)
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDrag(false)
            void add(e.dataTransfer.files)
          }}
        >
          <input
            type="file"
            data-testid="upload-media"
            disabled={busy}
            multiple
            accept=".mp4,.mov,.webm"
            onChange={(e) => {
              void add(e.currentTarget.files)
              e.currentTarget.value = ''
            }}
          />
          <Upload size={15} />
          选择或拖入多个视频
        </label>
        {progress && (
          <div className="media-progress" role="status">
            <span>{progress.name}</span>
            <progress max={100} value={progress.percent} />
            <small>
              {progress.percent === 100 ? '解析帧时间与封面…' : '上传 ' + progress.percent + '%'}
            </small>
          </div>
        )}
        <input
          aria-label="搜索素材"
          className="media-search"
          placeholder="搜索文件名"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="manage-scroll">
          {filtered.map((a) => (
            <button
              key={a.id}
              className={'manage-row ' + (a.id === id ? 'current' : '')}
              onClick={() => setSelected(a.id)}
            >
              <img src={a.thumbnail_url} alt="" loading="lazy" />
              <span>
                <strong title={a.name}>{a.name}</strong>
                <small className="mono">
                  {a.width}×{a.height} · {a.fps.toFixed(2)} fps
                </small>
                <small className="mono">
                  {a.frame_count} 帧 · {formatS(a.duration_s)}
                </small>
                <small className="mono">
                  {a.codec.toUpperCase()} · {counts.get(a.id) ?? 0} 切片
                  {a.has_audio && <Volume2 aria-label="有音轨" size={13} />}
                </small>
              </span>
            </button>
          ))}
        </div>
      </aside>
      {asset ? (
        <section className="manage-pane">
          <div className="manage-heading">
            <h2 title={asset.name}>{asset.name}</h2>
            <div className="manage-tools">
              <button
                type="button"
                disabled={busy}
                title="不经过切片，直接以整段默认视图组装样本"
                onClick={async () => {
                  let view: Clip | undefined
                  const ok = await run(async () => {
                    view = await post<Clip>('assets/' + asset.id + '/default-view', {})
                  }, '已准备整段默认视图')
                  if (ok && view) props.assemble(view.id)
                }}
              >
                整段直接组装样本
                <ArrowRight size={14} />
              </button>
              <ItemActions item={asset} collection="assets" run={run} busy={busy} />
            </div>
          </div>
          {clock.error || clock.loading ? (
            <p className="manage-empty">{clock.error || '正在读取帧时钟…'}</p>
          ) : (
            <ClipEditor key={asset.id} {...props} asset={asset} />
          )}
        </section>
      ) : (
        <p className="manage-empty">
          {query ? '没有匹配的素材。' : '从左侧导入视频，按原片帧号创建切片。'}
        </p>
      )}
    </div>
  )
}

type Props = ManagementProps & { asset: Asset }

function ClipEditor({ asset, ws, run, busy, assemble, notify }: Props) {
  const videoSource = useVideoSource(asset)
  const video = useRef<HTMLVideoElement>(null)
  const [name, setName] = useState('')
  const [ready, setReady] = useState(false)
  const [failed, setFailed] = useState(false)
  const [frame, setFrame] = useState(0)
  const times = asset.frame_times_s
  const limit = times.length - 1
  const [first, setFirst] = useState(0)
  const [last, setLast] = useState(limit)
  const [loop, setLoop] = useState(false)
  const [muted, setMuted] = useState(true)
  const [speed, setSpeed] = useState(1)
  const [playing, setPlaying] = useState(false)
  const clips = useMemo(() => ws.clips.filter((c) => c.asset_id === asset.id), [ws.clips, asset.id])
  const track = useMemo<Track>(
    () => ({
      asset,
      clip: { id: '', asset_id: asset.id, name: asset.name, start_frame: 0, end_frame: limit },
      channel: { slot: '', clip_id: '', offset_s: 0 },
      origin: times[0],
      end: asset.media_end_s,
    }),
    [asset, limit, times],
  )
  function seek(to: number) {
    const target = Math.max(0, Math.min(to, limit))
    const v = video.current
    if (v) {
      v.pause()
      seekMedia(v, track, times[target] - track.origin)
    }
    setFrame(target)
  }
  function play() {
    video.current?.play().catch((e: Error) => {
      if (e.name !== 'AbortError') notify('播放失败，请确认浏览器支持该编码', true)
    })
  }
  function toggle() {
    if (playing) {
      seek(frame)
      return
    }
    if (loop && (frame < first || frame >= last)) seek(first)
    else if (frame === limit) seek(0)
    play()
  }
  function preview(c: Clip) {
    setFirst(c.start_frame)
    setLast(c.end_frame)
    setLoop(true)
    seek(c.start_frame)
    play()
  }
  useEffect(() => {
    if (video.current) video.current.playbackRate = speed
  }, [speed, ready])
  useEffect(() => {
    const v = video.current
    if (!v || !playing) return
    let raf: number
    let callback: number | undefined
    const usingFrames = typeof v.requestVideoFrameCallback === 'function'
    function update(time: number) {
      // Frame-callback mediaTime may have been rounded to a whole microsecond.
      const n = displayFrame(track, time - track.origin + (usingFrames ? 1e-6 : 0))
      if (!loop || (first <= n && n <= last)) setFrame(n)
    }
    const onFrame: VideoFrameRequestCallback = (_, meta) => {
      if (!v.seeking && !v.paused) update(meta.mediaTime)
      callback = v.requestVideoFrameCallback(onFrame)
    }
    const onTick = () => {
      if (!v.seeking && !v.paused) {
        if (loop && v.currentTime >= (times[last + 1] ?? track.end)) {
          seekMedia(v, track, times[first] - track.origin)
          setFrame(first)
        } else if (!usingFrames) update(v.currentTime)
      }
      raf = requestAnimationFrame(onTick)
    }
    if (usingFrames) callback = v.requestVideoFrameCallback(onFrame)
    if (loop || !usingFrames) raf = requestAnimationFrame(onTick)
    return () => {
      cancelAnimationFrame(raf)
      if (callback !== undefined) v.cancelVideoFrameCallback(callback)
    }
  }, [track, times, playing, first, last, loop])
  function mark(edge: 'in' | 'out', n = frame) {
    seek(n)
    if (edge === 'in') {
      setFirst(n)
      if (n > last) setLast(n)
    } else {
      setLast(n)
      if (n < first) setFirst(n)
    }
  }
  const suggested = asset.name.replace(/\.[^.]*$/, '').slice(0, 176) + ' · ' + first + '–' + last
  async function save(next: boolean) {
    if (busy || (next && last === limit)) return
    video.current?.pause()
    if (
      await run(
        () =>
          post('clips', {
            asset_id: asset.id,
            name: name.trim() || suggested,
            start_frame: first,
            end_frame: last,
          }),
        '切片已保存',
      )
    ) {
      setName('')
      setLoop(false)
      if (next) {
        const start = last + 1
        seek(start)
        setFirst(start)
        setLast(limit)
      }
    }
  }
  useShortcuts((e) => {
    if (!ready || failed || busy || e.ctrlKey || e.metaKey) return false
    const step = e.shiftKey ? 10 : 1
    switch (e.key.toLowerCase()) {
      case 'arrowleft':
      case 'a':
        seek(frame - step)
        break
      case 'arrowright':
      case 'd':
        seek(frame + step)
        break
      case ' ':
        toggle()
        break
      case 'i':
        mark('in')
        break
      case 'o':
        mark('out')
        break
      case 'k':
        seek(frame)
        break
      case 'j':
        if (!playing || speed === rates[0]) seek(frame - 10)
        else setSpeed(rates[rates.indexOf(speed) - 1])
        break
      case 'l':
        if (!playing) toggle()
        else setSpeed(speed === 2 ? 1 : rates[rates.indexOf(speed) + 1])
        break
      case 'enter':
        if (!e.repeat) void save(false)
        break
      default:
        return false
    }
    return true
  })
  return (
    <div className="clip-editor">
      <div className="clip-stage">
        <video
          muted={muted}
          ref={video}
          preload="auto"
          playsInline
          src={videoSource}
          data-testid="clip-video"
          onLoadedMetadata={() => seek(frame)}
          onLoadedData={() => setReady(true)}
          onError={() => setFailed(true)}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onEnded={() => {
            if (loop) {
              seek(first)
              play()
            } else seek(limit)
          }}
          onClick={() => {
            if (ready) toggle()
          }}
        />
        {(failed || !ready) && (
          <span role="status">{failed ? '浏览器未能解码视频，请检查原片和编码。' : '正在加载视频…'}</span>
        )}
      </div>
      <div className="manage-tools clip-controls">
        <button title="后退十帧 [Shift + ←]" onClick={() => seek(frame - 10)}>
          −10
        </button>
        <button title="上一帧 [← / A]" onClick={() => seek(frame - 1)}>
          <ChevronLeft size={14} />
        </button>
        <button
          className="primary"
          title={playing ? '暂停 [Space / K]' : '播放 [Space / L]'}
          disabled={!ready || failed}
          onClick={toggle}
        >
          {playing ? <Pause size={16} /> : <Play size={16} />}
        </button>
        <button title="下一帧 [→ / D]" onClick={() => seek(frame + 1)}>
          <ChevronRight size={14} />
        </button>
        <button title="前进十帧 [Shift + →]" onClick={() => seek(frame + 10)}>
          +10
        </button>
        <label>
          原片帧 #<FrameNumber value={frame} max={limit} label="跳至原片帧" commit={seek} />
          <span className="mono">/ {times.length} 帧</span>
        </label>
        <span className="mono" data-testid="slice-pts">
          PTS {formatS(times[frame])}
        </span>
        <div className="spacer" />
        <button
          title={muted ? '打开声音' : '静音'}
          disabled={!asset.has_audio}
          onClick={() => setMuted(!muted)}
        >
          {muted ? <VolumeX size={16} /> : <Volume2 size={16} />}
        </button>
        <select
          aria-label="切片播放速度"
          title="调整播放速度 [J / L]"
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value))}
        >
          {rates.map((n) => (
            <option value={n} key={n}>
              {n}×
            </option>
          ))}
        </select>
        <button
          aria-pressed={loop}
          onClick={() => {
            setLoop(!loop)
            if (!loop) {
              seek(first)
              play()
            }
          }}
          disabled={!ready || failed}
        >
          <Repeat2 size={14} />
          循环选区
        </button>
      </div>
      <ClipTimeline
        track={track}
        clips={clips}
        first={first}
        last={last}
        frame={frame}
        mark={mark}
        seek={seek}
        preview={preview}
      />
      <div className="manage-tools clip-save">
        <div className="manage-tools">
          <button title="当前帧设为入点 [I]" onClick={() => mark('in')}>
            入点 <kbd>I</kbd>
          </button>
          <FrameNumber label="起始帧" value={first} max={limit} commit={(n) => mark('in', n)} />
        </div>
        <div className="manage-tools">
          <button title="当前帧设为出点 [O]" onClick={() => mark('out')}>
            出点 <kbd>O</kbd>
          </button>
          <FrameNumber label="结束帧" value={last} max={limit} commit={(n) => mark('out', n)} />
        </div>
        <span className="mono">{last - first + 1} 帧</span>
        <input
          aria-label="切片名称"
          maxLength={200}
          value={name}
          placeholder={suggested}
          onChange={(e) => setName(e.target.value)}
        />
        <button
          title="保存后将下一帧设为入点"
          disabled={busy || last === limit}
          onClick={() => void save(true)}
        >
          保存并切下一拍
        </button>
        <button
          className="primary"
          title="保存切片 [Enter]"
          disabled={busy}
          onClick={() => void save(false)}
        >
          保存切片 <kbd>↵</kbd>
        </button>
      </div>
      <h3>
        已有素材视图与切片 <span className="mono">{clips.length}</span>
      </h3>
      {clips.map((c) => (
        <div key={c.id} className="manage-tools clip-entry">
          <button className="bare" title="循环预览此视图" onClick={() => preview(c)}>
            <Play size={13} />
            {c.name}
          </button>
          <span className={'badge-tag' + (c.view_kind === 'full' ? ' accent' : '')}>
            {c.view_kind === 'full' ? '默认整段视图' : '剪辑视图'}
          </span>
          <span className="mono">
            #{c.start_frame}–{c.end_frame} ·{' '}
            {formatS((times[c.end_frame + 1] ?? track.end) - times[c.start_frame])}
          </span>
          <div className="spacer" />
          <button onClick={() => assemble(c.id)} title="用此视图组装样本">
            组装样本
            <ArrowRight size={14} />
          </button>
          <ItemActions item={c} collection="clips" run={run} busy={busy} />
        </div>
      ))}
    </div>
  )
}

function FrameNumber({
  value,
  max,
  label,
  commit,
}: {
  value: number
  max: number
  label: string
  commit: (n: number) => void
}) {
  const [draft, setDraft] = useState<string>()
  function apply() {
    const n = Number(draft)
    if (draft?.trim() && Number.isInteger(n) && n >= 0 && n <= max) commit(n)
    setDraft(undefined)
  }
  return (
    <input
      className="mono frame-number"
      type="number"
      min={0}
      max={max}
      value={draft ?? String(value).padStart(4, '0')}
      aria-label={label}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={apply}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur()
        if (e.key === 'Escape') setDraft(undefined)
      }}
    />
  )
}
