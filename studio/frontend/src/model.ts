import { useEffect, useMemo, useState } from 'react'

export type Asset = {
  id: string
  name: string
  kind: string
  sha256: string
  width: number
  height: number
  frame_count: number
  fps: number
  codec: string
  has_audio: boolean
  size_bytes: number
  thumbnail_url: string
  clock: string
  pts_origin_s: number
  // Hydrated only for the current selection. Index lists stay out of workspace refreshes.
  frame_times_s: number[]
  duration_s: number
  media_end_s: number
  media_url: string
}
export type Clip = {
  id: string
  name: string
  asset_id: string
  start_frame: number
  end_frame: number
  view_kind?: 'full' | 'clip'
}
export type Dataset = {
  id: string
  name: string
  description?: string
  source_dataset_id?: string | null
  sample_ids?: string[]
  frozen?: boolean
}
export type Channel = {
  slot: string
  clip_id: string
  offset_s: number
  anchor_frame?: number | null
  kind?: string
}
export type Sample = {
  id: string
  dataset_id?: string | null
  name: string
  channels: Channel[]
  revision: number
  source_sample_id?: string | null
}
export type FieldConstraint = {
  kind: 'strictly_increasing' | 'non_decreasing' | 'distinct_frames' | 'same_slot'
  fields: string[]
  scope?: string | null
  message?: string
}
export type SchemaField = {
  title?: string
  type: string
  enum?: string[]
  'x-widget'?: string
  properties?: Record<string, unknown>
  required?: string[]
  items?: {
    type: string
    enum?: string[]
    properties?: Record<string, SchemaField>
    required?: string[]
    additionalProperties?: boolean
  }
  additionalProperties?: boolean
  minimum?: number
  maximum?: number
  minLength?: number
  maxLength?: number
  uniqueItems?: boolean
  minItems?: number
  maxItems?: number
  description?: string
}
export type Definition = {
  id: string
  dataset_id?: string | null
  name: string
  version: string
  source_definition_id?: string | null
  input_contract?: string
  guidelines: string
  answer_contract?: string
  constraints?: FieldConstraint[]
  schema: { type: string; properties: Record<string, SchemaField>; required?: string[] }
}
export type Annotator = { id: string; type: 'human' | 'ai'; name: string }
export type Runner = { id: string; name: string; configured?: boolean; url?: string }
export type Keyframe = { slot: string; frame: number }
export type Segment = { slot: string; start_frame: number; end_frame: number }
export type Point2D = [number, number]
export type SpatialObservation = Keyframe & {
  kind: 'point' | 'box' | 'polyline' | 'polygon'
  track_id: string
  label: string
  visibility: 'visible' | 'occluded'
  points: Point2D[]
}
export type AtomicAnswerValue = string | number | string[] | Keyframe | Segment
export type GroupItem = Record<string, AtomicAnswerValue>
export type AnswerValue = AtomicAnswerValue | GroupItem[] | SpatialObservation[]
export type Answer = Record<string, AnswerValue>
export type Result = {
  id: string
  sample_id: string
  definition_id: string
  annotator_id: string
  status?: 'completed' | 'skipped' | 'voided'
  answer: Answer
  reason?: string
  target_result_id?: string | null
  reference_result_ids?: string[]
  created_at: string
  runner?: string | null
}
export type DeliveryManifest = {
  id: string
  name: string
  note: string
  created_at: string
  dataset_id: string
  definition_id?: string | null
  annotator_id?: string | null
  annotator_type?: 'human' | 'ai' | null
  selection: 'all' | 'latest_per_sample' | 'latest_per_annotator'
  include_skipped: boolean
  include_voided: boolean
  split_group_by: 'none' | 'source_asset'
  sample_ids: string[]
  result_ids: string[]
  definition_ids: string[]
  asset_sha256s: string[]
}
export type Workspace = {
  assets: Asset[]
  clips: Clip[]
  datasets: Dataset[]
  samples: Sample[]
  definitions: Definition[]
  annotators: Annotator[]
  results: Result[]
  deliveries?: DeliveryManifest[]
}
export type StateAction = (action: () => Promise<unknown>, success: string) => Promise<boolean>
export type Track = { channel: Channel; asset: Asset; clip: Clip; origin: number; end: number }
export type ManagementProps = {
  ws: Workspace
  dataset?: Dataset
  run: StateAction
  busy: boolean
  selectDataset: (id: string) => void
  openSample: (id: string, ds: string, def?: string) => void
  presetClip?: string
  assemble: (clipId: string) => void
  notify: (msg: string, error?: boolean) => void
}

export function datasetSamples(ws: Workspace, datasetId?: string): Sample[] {
  if (!datasetId) return []
  const ds = ws.datasets.find((d) => d.id === datasetId)
  if (!ds) return []
  const byId = new Map(ws.samples.map((s) => [s.id, s]))
  const seen = new Set<string>()
  const out: Sample[] = []
  for (const sid of ds.sample_ids ?? []) {
    const item = byId.get(sid)
    if (item && !seen.has(sid)) {
      seen.add(sid)
      out.push(item)
    }
  }
  if (!ds.frozen) {
    for (const s of ws.samples) {
      if (s.dataset_id === datasetId && !seen.has(s.id)) {
        seen.add(s.id)
        out.push(s)
      }
    }
  }
  return out
}

export function sampleDatasets(ws: Workspace, sample: Sample): Dataset[] {
  return ws.datasets.filter(
    (d) => (d.sample_ids ?? []).includes(sample.id) || (!d.frozen && sample.dataset_id === d.id),
  )
}

export function datasetDefinitions(ws: Workspace, datasetId?: string): Definition[] {
  if (!datasetId) return ws.definitions
  return ws.definitions.filter((d) => !d.dataset_id || d.dataset_id === datasetId)
}

export function voidedResultIds(ws: Workspace): Set<string> {
  return new Set(
    ws.results.filter((r) => r.status === 'voided' && r.target_result_id).map((r) => r.target_result_id!),
  )
}

export function isActiveCompleted(r: Result, voided: Set<string>): boolean {
  return (r.status ?? 'completed') === 'completed' && !voided.has(r.id)
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) {
    if (value.every((v) => typeof v === 'string')) return JSON.stringify([...value].sort())
    return '[' + value.map((v) => canonical(v)).join(',') + ']'
  }
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>
    return (
      '{' +
      Object.keys(obj)
        .sort()
        .map((k) => JSON.stringify(k) + ':' + canonical(obj[k]))
        .join(',') +
      '}'
    )
  }
  return JSON.stringify(value)
}

export function equalAnswers(a: Answer, b: Answer) {
  return (
    Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every((key) => Object.hasOwn(b, key) && canonical(a[key]) === canonical(b[key]))
  )
}

const clocks = new Map<string, number[]>()

export function useClocks(ws: Workspace, assetIds: string[]) {
  const key = [...new Set(assetIds.filter(Boolean))].sort().join(',')
  const [loaded, setLoaded] = useState<{ key: string; error: string }>()
  const wanted = useMemo(() => new Set(key ? key.split(',') : []), [key])
  useEffect(() => {
    const controller = new AbortController()
    const missing = [...wanted].filter((id) => !clocks.has(id))
    if (!missing.length) return
    Promise.all(
      missing.map(async (id) => {
        const data = await api<{ frame_times_s: number[] }>('assets/' + id + '/clock', {
          signal: controller.signal,
        })
        if (!controller.signal.aborted) clocks.set(id, data.frame_times_s)
      }),
    )
      .then(() => {
        if (controller.signal.aborted) return
        for (const id of clocks.keys()) {
          if (clocks.size <= 64) break
          if (!wanted.has(id)) clocks.delete(id)
        }
        setLoaded({ key, error: '' })
      })
      .catch((err) => {
        if (!controller.signal.aborted) setLoaded({ key, error: String(err.message) })
      })
    return () => controller.abort()
  }, [key, wanted, ws])
  return useMemo(() => {
    const missing = [...wanted].some((id) => !clocks.has(id))
    const assets = ws.assets.map((a) =>
      wanted.has(a.id) ? { ...a, frame_times_s: clocks.get(a.id) ?? [] } : a,
    )
    const error = missing && loaded?.key === key ? loaded.error : ''
    return { ws: { ...ws, assets }, loading: missing && !error, error }
  }, [key, loaded, wanted, ws])
}

export function resolveTracks(ws: Workspace, channels: Channel[]): Track[] {
  return channels.flatMap((channel) => {
    const clip = ws.clips.find((c) => c.id === channel.clip_id)
    const asset = ws.assets.find((a) => a.id === clip?.asset_id)
    if (!clip || !asset?.frame_times_s?.length) return []
    return [
      {
        channel,
        clip,
        asset,
        origin: asset.frame_times_s[clip.start_frame] + channel.offset_s,
        end: asset.frame_times_s[clip.end_frame + 1] ?? asset.media_end_s,
      },
    ]
  })
}

export const commonDuration = (tracks: Track[]) =>
  tracks.length ? Math.max(0, Math.min(...tracks.map((t) => t.end - t.origin))) : 0

// Last frame whose presentation timestamp is at or before the requested media time.
export function displayFrame(track: Track, sampleTime: number) {
  const pts = track.asset.frame_times_s
  const target = track.origin + sampleTime + 1e-9
  let lo = track.clip.start_frame,
    hi = track.clip.end_frame
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2)
    if (pts[mid] <= target) lo = mid
    else hi = mid - 1
  }
  return lo
}

export async function response(path: string, init?: RequestInit) {
  const res = await fetch('/api/' + path, init).catch((err: unknown) => {
    if (err instanceof TypeError) throw new Error('无法连接本机服务。请确认 TDP Studio 正在运行，然后重试。')
    throw err
  })
  if (!res.ok) {
    const error = await res.json().catch(() => ({}))
    const details = Array.isArray(error.detail)
      ? error.detail.map((v: { msg?: string }) => v.msg).join(' · ')
      : error.detail
    throw new Error(typeof details === 'string' ? details : '请求失败 HTTP ' + res.status)
  }
  return res
}
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await response(path, init)).json() as Promise<T>
}
const write = <T>(method: string, path: string, body: unknown) =>
  api<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
export const post = <T>(path: string, body: unknown) => write<T>('POST', path, body)
export const patch = <T>(path: string, body: unknown) => write<T>('PATCH', path, body)
export const put = <T>(path: string, body: unknown) => write<T>('PUT', path, body)
export const remove = (path: string) => api(path, { method: 'DELETE' })

export function download(filename: string, file: Blob) {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export const formatS = (n: number) => n.toFixed(3) + ' s'
