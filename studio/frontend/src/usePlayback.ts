import { useEffect, useRef, useState } from 'react'
import { commonDuration, displayFrame, type Track } from './model'

export const rates = [0.1, 0.25, 0.5, 1, 1.5, 2]
export const clamp = (n: number, low: number, high: number) => Math.max(low, Math.min(n, high))
export const frameLabel = (n: number) => '#' + String(n).padStart(4, '0')
export const frameTime = (track: Track, n: number) => track.asset.frame_times_s[n] - track.origin
export const lastInstant = (duration: number) => Math.max(0, duration - 0.000001)

export function useShortcuts(handle: (event: KeyboardEvent) => boolean) {
  const current = useRef(handle)
  current.current = handle
  useEffect(() => {
    let swallowedSpace = false
    function key(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.altKey ||
        ((event.ctrlKey || event.metaKey) && event.key !== 'Enter') ||
        document.querySelector('dialog[open], [role="dialog"]')
      )
        return
      const target = event.target
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable ||
          target.matches('input:not([type=range]):not([type=checkbox]), textarea, select'))
      )
        return
      if (event.repeat && !['ArrowLeft', 'ArrowRight', 'a', 'd'].includes(event.key)) return
      if (current.current(event)) {
        event.preventDefault()
        if (event.key === ' ') {
          swallowedSpace = true
          if (target instanceof HTMLElement && target.matches('button, input[type=range]')) {
            target.blur()
          }
        }
      }
    }
    function up(event: KeyboardEvent) {
      if (event.key === ' ' && swallowedSpace) {
        swallowedSpace = false
        event.preventDefault()
      }
    }
    window.addEventListener('keydown', key)
    window.addEventListener('keyup', up)
    return () => {
      window.removeEventListener('keydown', key)
      window.removeEventListener('keyup', up)
    }
  }, [])
}

// At a PTS boundary a decoder may truncate the seek to microseconds and paint the
// previous frame. Seek just inside the intended presentation interval.
export function seekMedia(video: HTMLVideoElement, track: Track, time: number) {
  const frame = displayFrame(track, time)
  const pts = track.asset.frame_times_s
  const end = pts[frame + 1] ?? track.asset.media_end_s
  const inset = Math.min(0.000003, (end - pts[frame]) / 4)
  const media = clamp(track.origin + time, pts[frame] + inset, end - inset)
  if (video.readyState >= 1 && Math.abs(video.currentTime - media) > 0.0000005) video.currentTime = media
}

type Direction = -1 | 0 | 1
type Interval = { a: number; b: number; active: boolean }

export function usePlayback(
  tracks: Track[],
  initial: number,
  notify: (msg: string, error?: boolean) => void,
) {
  const duration = commonDuration(tracks)
  const maxTime = lastInstant(duration)
  const [time, setTime] = useState(clamp(initial, 0, maxTime))
  const [rate, setRate] = useState(1)
  const [direction, setDirection] = useState<Direction>(0)
  const [loop, setLoop] = useState<Interval>({ a: 0, b: duration, active: false })
  const [driverSlot, setDriverSlot] = useState(tracks[0].channel.slot)
  const [independent, setIndependent] = useState<Record<string, number>>({})
  const driver = tracks.find((t) => t.channel.slot === driverSlot) ?? tracks[0]
  const videos = useRef(new Map<string, HTMLVideoElement>()).current
  const position = useRef(time)
  const pendingSeek = useRef<number>()
  const command = useRef(0)
  function report(t: number) {
    position.current = t
    setTime(t)
  }
  function stop() {
    command.current++
    videos.forEach((v) => v.pause())
    setDirection(0)
  }
  function place(t: number) {
    for (const track of tracks) {
      const video = videos.get(track.channel.slot)
      if (video) seekMedia(video, track, t)
    }
    report(t)
  }
  function seek(t: number) {
    if (!Number.isFinite(t)) return
    stop()
    setIndependent({})
    place(clamp(t, 0, maxTime))
  }
  function step(count: number) {
    const n = displayFrame(driver, position.current) + count
    seek(frameTime(driver, clamp(n, driver.clip.start_frame, driver.clip.end_frame)))
  }
  function previewFrame(track: Track, n: number) {
    stop()
    setIndependent((p) => ({ ...p, [track.channel.slot]: n }))
    const video = videos.get(track.channel.slot)
    if (video) seekMedia(video, track, frameTime(track, n))
  }
  function limit(side: 'a' | 'b') {
    const t = position.current
    if (side === 'a') setLoop({ a: t, b: loop.b > t ? loop.b : duration, active: loop.active })
    else if (t > 0) setLoop({ a: loop.a < t ? loop.a : 0, b: t, active: true })
    else notify('循环出点需晚于起点', true)
  }
  async function play(dir: Direction = 1, speed = rate, range = loop) {
    if (!dir) return seek(position.current)
    const a = range.active ? range.a : 0
    const b = lastInstant(range.active ? range.b : duration)
    let start = position.current
    if (dir === 1 && (start < a || start >= b)) start = a
    if (dir === -1 && (start <= a || start > b)) start = b
    seek(start)
    const serial = command.current
    setRate(speed)
    setDirection(dir)
    if (dir < 0) return
    try {
      await Promise.all(
        tracks.map((t) => {
          const v = videos.get(t.channel.slot)
          if (!v || v.readyState < 1) throw new Error('视频仍在载入')
          v.playbackRate = speed
          return v.play()
        }),
      )
    } catch (err) {
      if (command.current !== serial) return
      stop()
      notify('播放失败 · ' + (err instanceof Error ? err.message : String(err)), true)
    }
  }
  function playSegment(track: Track, start: number, end: number) {
    const a = Math.max(0, frameTime(track, start))
    const b = Math.min(duration, (track.asset.frame_times_s[end + 1] ?? track.end) - track.origin)
    const range = { a, b, active: true }
    setLoop(range)
    seek(a)
    void play(1, rate, range)
  }
  function shuttle(dir: 1 | -1) {
    const speed = dir === direction ? rates[(rates.indexOf(rate) + 1) % rates.length] : 1
    void play(dir, speed)
  }

  // A channel edit changes the origin even when the playhead doesn't move.
  const signature = JSON.stringify(tracks.map((t) => [t.clip.id, t.channel.slot, t.origin]))
  useEffect(() => {
    const target = pendingSeek.current ?? position.current
    pendingSeek.current = undefined
    seek(target)
    setLoop({ a: 0, b: duration, active: false })
  }, [signature])
  useEffect(
    () => () => {
      command.current++
      videos.forEach((v) => v.pause())
    },
    [videos],
  )

  useEffect(() => {
    const master = videos.get(driver.channel.slot)
    if (!direction || !master) return
    const a = loop.active ? loop.a : 0
    const b = loop.active ? loop.b : duration
    if (direction < 0) {
      // Native negative playbackRate is unavailable in Chromium.
      let last = performance.now()
      const timer = window.setInterval(() => {
        if (master.seeking) return
        const now = performance.now()
        let t = position.current - ((now - last) * rate) / 1000
        last = now
        if (t <= a) {
          if (!loop.active) return seek(0)
          t = lastInstant(b)
        }
        place(t)
      }, 33)
      return () => clearInterval(timer)
    }
    let request = 0
    let active = true
    const native = typeof master.requestVideoFrameCallback === 'function'
    function finish() {
      if (!active) return
      if (loop.active) {
        place(a)
        void play(1, rate, loop)
      } else seek(lastInstant(b))
    }
    function tick(pts: number) {
      if (!active || !master || master.paused || master.seeking) return
      const clock = master.currentTime - driver.origin
      if (clock >= b || master.ended) return finish()
      // The displayed frame drives annotation time. Rate correction compares
      // playback clocks, avoiding artificial drift caused by different frame rates.
      const frame = displayFrame(driver, pts - driver.origin + 0.000001)
      report(clamp(frameTime(driver, frame), a, lastInstant(b)))
      for (const track of tracks) {
        const v = videos.get(track.channel.slot)
        if (!v || v === master || v.seeking) continue
        const delta = v.currentTime - track.origin - clock
        const drift = Math.abs(delta)
        const correction = drift >= 0.015 && drift <= 0.065 ? (delta > 0 ? 0.97 : 1.03) : 1
        if (v.playbackRate !== rate * correction) v.playbackRate = rate * correction
        if (drift > 0.065) seekMedia(v, track, clamp(clock, a, lastInstant(b)))
      }
    }
    function schedule() {
      if (!active || !master) return
      request = native
        ? master.requestVideoFrameCallback((_, meta) => {
            tick(meta.mediaTime)
            schedule()
          })
        : requestAnimationFrame(() => {
            tick(master.currentTime)
            schedule()
          })
    }
    schedule()
    master.addEventListener('ended', finish)
    // VFR gaps, hidden tabs and a final still frame may have no further frame callbacks.
    const timer = window.setInterval(() => {
      if (!master.paused && !master.seeking && master.currentTime - driver.origin >= b) finish()
    }, 16)
    return () => {
      active = false
      clearInterval(timer)
      master.removeEventListener('ended', finish)
      if (native) master.cancelVideoFrameCallback(request)
      else cancelAnimationFrame(request)
    }
  }, [direction, driver, rate, loop, tracks, duration])

  const toggle = () => (direction ? seek(position.current) : void play())
  useShortcuts((e) => {
    switch (e.key.toLowerCase()) {
      case ' ':
        toggle()
        break
      case 'arrowleft':
      case 'a':
        step(e.shiftKey ? -10 : -1)
        break
      case 'arrowright':
      case 'd':
        step(e.shiftKey ? 10 : 1)
        break
      case 'j':
        shuttle(-1)
        break
      case 'k':
        seek(position.current)
        break
      case 'l':
        shuttle(1)
        break
      case 'i':
        limit('a')
        break
      case 'o':
        limit('b')
        break
      default:
        return false
    }
    return true
  })
  return {
    tracks,
    time,
    duration,
    direction,
    rate,
    loop,
    driver,
    videos,
    independent,
    seek,
    expectSeek(t: number) {
      pendingSeek.current = t
    },
    step,
    stop,
    toggle,
    previewFrame,
    limit,
    setLoop,
    playSegment,
    setDriver(slot: string) {
      seek(time)
      setDriverSlot(slot)
    },
    speed(n: number) {
      setRate(n)
      videos.forEach((v) => {
        v.playbackRate = n
      })
    },
  }
}
export type Playback = ReturnType<typeof usePlayback>
