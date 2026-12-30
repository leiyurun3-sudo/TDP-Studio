import { useEffect, useRef, useState, type ComponentProps } from 'react'
import { createRoot } from 'react-dom/client'
import {
  BarChart3,
  Check,
  Clapperboard,
  Database,
  Download,
  Keyboard,
  Layers,
  PanelsTopLeft,
  RefreshCw,
  X,
} from 'lucide-react'
import './style.css'
import { Datasets, Media } from './Library'
import { Workbench } from './Workbench'
import { SensorStudio } from './SensorStudio'
import { ScanLine } from 'lucide-react'
import { Exporter, Reports } from './Reports'
import {
  api,
  datasetDefinitions,
  datasetSamples,
  useClocks,
  type Runner,
  type StateAction,
  type Workspace,
} from './model'

const pages = [
  { id: 'datasets', name: '数据集与样本', icon: Layers },
  { id: 'workbench', name: '对齐与标注', icon: PanelsTopLeft },
  { id: 'sensors', name: '多模态数据台', icon: ScanLine },
  { id: 'media', name: '素材与切片', icon: Clapperboard },
  { id: 'stats', name: '评估与统计', icon: BarChart3 },
  { id: 'export', name: '导出与执行器', icon: Download },
] as const
type Page = (typeof pages)[number]['id']
import './desktop.css'

const shortcuts = [
  ['Space', '播放 / 暂停'],
  ['← → / A D', '后退 / 前进 1 帧'],
  ['Shift + ← →', '后退 / 前进 10 帧'],
  ['J K L', '减速或回退 / 暂停 / 加速'],
  ['I O', '设定循环起止点，或切片入点、出点'],
  ['Enter', '在切片页保存选区'],
  ['1 – 8', '选择当前单选题的选项'],
  ['M', '记录当前字段的关键帧'],
  ['[  ]', '上一个 / 下一个样本'],
  ['Ctrl / ⌘ + Enter', '保存人工标注'],
  ['Ctrl + 滚轮', '缩放工作台时间轴'],
  ['?', '打开 / 关闭快捷键表'],
]
function KeyboardHelp() {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const handle = (e: KeyboardEvent) => {
      if ((e.key !== '?' && e.key !== '？') || e.repeat || e.isComposing) return
      if ((e.target as HTMLElement).closest?.('input, select, textarea, [contenteditable=true]')) return
      if (ref.current?.open) ref.current.close()
      else if (!document.querySelector('dialog[open], [role=dialog]')) ref.current?.showModal()
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [])
  return (
    <>
      <button
        className="bare"
        onClick={() => ref.current?.showModal()}
        title="键盘快捷键 [?]"
        aria-label="快捷键"
      >
        <Keyboard size={16} />
        <kbd>?</kbd>
      </button>
      <dialog ref={ref} className="key-help">
        <div>
          <h2>键盘快捷键</h2>
          <button aria-label="关闭" className="bare" onClick={() => ref.current?.close()}>
            <X size={17} />
          </button>
        </div>
        {shortcuts.map(([key, action]) => (
          <div key={key}>
            <span>{action}</span>
            <kbd>{key}</kbd>
          </div>
        ))}
      </dialog>
    </>
  )
}

function Session(props: ComponentProps<typeof Workbench>) {
  const ids = props.sample.channels.map((c) => props.ws.clips.find((s) => s.id === c.clip_id)?.asset_id ?? '')
  const data = useClocks(props.ws, ids)
  if (data.error || data.loading)
    return <p className="shell-empty">{data.error || '正在读取所选通道的时间轴…'}</p>
  return <Workbench {...props} ws={data.ws} />
}

function App() {
  const [page, setPage] = useState<Page>(() => pages.find(p => p.id === new URLSearchParams(location.search).get('page'))?.id ?? 'workbench')
  const [ws, setWorkspace] = useState<Workspace>()
  const [runners, setRunners] = useState<Runner[]>([])
  const [busy, setBusy] = useState(false)
  const writing = useRef(false)
  const [notice, setNotice] = useState<{ message: string; error: boolean }>()
  const [entry, setEntry] = useState(() => new URLSearchParams(location.search))
  const [datasetId, setDataset] = useState('')
  const [sampleId, setSample] = useState(entry.get('sample') ?? '')
  const [defId, setDef] = useState(entry.get('definition') ?? '')
  const [alignMode, setAlignMode] = useState(false)
  const [presetClip, setPreset] = useState<string>()
  function notify(message: string, error = false) {
    setNotice({ message, error })
  }
  useEffect(() => {
    if (!notice || notice.error) return
    const timer = window.setTimeout(() => setNotice(undefined), 3000)
    return () => clearTimeout(timer)
  }, [notice])
  async function refresh() {
    const [data, registered] = await Promise.all([api<Workspace>('workspace'), api<Runner[]>('runners')])
    setWorkspace(data)
    setRunners(registered)
  }
  useEffect(() => {
    refresh().catch((err) => notify(err.message, true))
  }, [])
  const run: StateAction = async (action, success) => {
    if (writing.current) return false
    writing.current = true
    setBusy(true)
    setNotice(undefined)
    try {
      await action()
      await refresh()
      if (success) notify(success)
      return true
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), true)
      return false
    } finally {
      writing.current = false
      setBusy(false)
    }
  }
  const dsId =
    datasetId ||
    ws?.samples.find((s) => s.id === sampleId)?.dataset_id ||
    ws?.datasets.find((d) => (d.sample_ids ?? []).includes(sampleId))?.id
  const dataset = ws?.datasets.find((d) => d.id === dsId) ?? ws?.datasets[0]
  const samples = ws ? datasetSamples(ws, dataset?.id) : []
  const sample = samples.find((s) => s.id === sampleId) ?? samples[0]
  const defs = ws ? datasetDefinitions(ws, dataset?.id) : []
  const definition = defs.find(d => d.id === defId)
    ?? defs.find(d => Object.values(d.schema.properties).some(field => field['x-widget'] === 'spatial_observations'))
    ?? defs[0]
  const seconds = Number(entry.get('t'))
  function clearLocation() {
    if (location.search) history.replaceState(null, '', location.pathname)
    setEntry(new URLSearchParams())
  }
  function go(next: Page, preset?: string) {
    if (next !== page) {
      setNotice(undefined)
      if (next !== 'workbench') setAlignMode(false)
    }
    clearLocation()
    setPage(next)
    setPreset(preset)
  }
  function selectDataset(id: string) {
    clearLocation()
    setDataset(id)
    setSample('')
    setDef('')
    setNotice(undefined)
  }
  function openSample(id: string, ds: string, def?: string) {
    go('workbench')
    setDataset(ds)
    setSample(id)
    setDef(def ?? (dataset?.id === ds ? defId : ''))
  }
  const actions = {
    dataset,
    run,
    busy,
    notify,
    selectDataset,
    openSample,
    presetClip,
    assemble: (clip: string) => go('datasets', clip),
  }
  return (
    <div className="studio-shell">
      <header className="topbar">
        <div className="brand">
          <PanelsTopLeft size={22} />
          TDP <span>Studio</span>
        </div>
        <nav aria-label="功能模块">
          {pages.map(({ id, name, icon: Icon }) => (
            <button
              key={id}
              disabled={busy}
              aria-current={id === page ? 'page' : undefined}
              data-testid={'nav-' + id}
              title={name}
              onClick={() => go(id)}
            >
              <Icon size={16} />
              <span>{name}</span>
            </button>
          ))}
        </nav>
        <div className="spacer" />
        <span className="store-name">
          <Database size={14} />
          本地工作区
        </span>
        <button
          className="bare"
          title="刷新工作区"
          aria-label="刷新工作区"
          disabled={busy}
          onClick={() => run(async () => {}, '已刷新工作区')}
        >
          <RefreshCw size={15} />
        </button>
        <KeyboardHelp />
      </header>
      {notice && (
        <div
          className={'studio-toast ' + (notice.error ? 'is-error' : '')}
          data-testid="status-note"
          role={notice.error ? 'alert' : 'status'}
        >
          {!notice.error && <Check size={16} />}
          <span>{notice.message}</span>
          <button aria-label="关闭提示" className="bare" onClick={() => setNotice(undefined)}>
            <X size={14} />
          </button>
        </div>
      )}
      <main className="studio-main" key={page}>
        {!ws && <p className="shell-empty">{notice?.error ? '请检查服务并刷新工作区' : '正在打开工作区…'}</p>}
        {ws &&
          page === 'workbench' &&
          (sample ? (
            <Session
              key={sample.id}
              ws={ws}
              runners={runners}
              sample={sample}
              align={alignMode}
              setAlign={setAlignMode}
              entryTime={
                sample.id === entry.get('sample') && Number.isFinite(seconds) ? Math.max(0, seconds) : 0
              }
              definition={definition}
              definitions={defs}
              onDefinition={(id) => {
                clearLocation()
                setDef(id)
              }}
              {...actions}
            />
          ) : (
            <section className="shell-empty">
              <h2>{dataset ? '此数据集还没有样本' : '开始组装样本'}</h2>
              <button onClick={() => go('media')}>导入视频并切片</button>
              <button className="primary" onClick={() => go('datasets')}>
                选择数据集或创建样本
              </button>
            </section>
          ))}
        {ws && page === 'sensors' && <SensorStudio />}
        {ws && page === 'media' && <Media ws={ws} {...actions} />}
        {ws && page === 'datasets' && <Datasets ws={ws} {...actions} />}
        {ws && page === 'stats' && <Reports ws={ws} openSample={openSample} />}
        {ws && page === 'export' && <Exporter ws={ws} runners={runners} {...actions} />}
      </main>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
