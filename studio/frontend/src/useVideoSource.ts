import { useEffect, useState } from 'react'
import type { Asset } from './model'

// Rapid seeks can exhaust Chromium's range buffers on loopback. Share small
// clips across monitors (including a layout remount). Stream large files.
type Entry = {
  ready: Promise<string>
  resolved?: string
  users: number
  bytes: number
  abort: AbortController
}
const pool = new Map<string, Entry>()
const MiB = 1024 * 1024

export function useVideoSource({ media_url: key, size_bytes: bytes }: Asset) {
  const [source, setSource] = useState<{ key: string; url: string } | undefined>(() => {
    const existing = pool.get(key)
    return existing?.resolved ? { key, url: existing.resolved } : undefined
  })
  useEffect(() => {
    let entry = pool.get(key)
    if (!entry) {
      const used = [...pool.values()].reduce((n, item) => n + item.bytes, 0)
      if (!bytes || bytes > 32 * MiB || used + bytes > 96 * MiB) {
        setSource({ key, url: key })
        return
      }
      const abort = new AbortController()
      const created: Entry = { ready: Promise.resolve(key), users: 0, bytes, abort }
      created.ready = fetch(key, { signal: abort.signal })
        .then(async (response) => {
          if (!response.ok) return key
          const url = URL.createObjectURL(await response.blob())
          created.resolved = url
          return url
        })
        .catch(() => {
          created.resolved = key
          return key
        })
      entry = created
      pool.set(key, entry)
    }
    const active = entry
    active.users++
    let mounted = true
    if (active.resolved) setSource({ key, url: active.resolved })
    else {
      active.ready.then((url) => {
        if (mounted) setSource({ key, url })
      })
    }
    return () => {
      mounted = false
      active.users--
      // Chromium can finish an old media task after React detaches the element.
      // Keep its object URL valid across the handoff and rapid remounts.
      window.setTimeout(() => {
        if (active.users || pool.get(key) !== active) return
        pool.delete(key)
        active.abort.abort()
        active.ready.then((url) => {
          if (url !== key) URL.revokeObjectURL(url)
        })
      }, 1500)
    }
  }, [key, bytes])
  return source?.key === key ? source.url : undefined
}
