import { useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Pencil, Trash2, X } from 'lucide-react'
import { patch, remove, type ManagementProps } from './model'

export function Dialog({
  title,
  close,
  wide,
  children,
}: {
  title: string
  close: () => void
  wide?: boolean
  children: ReactNode
}) {
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    const previous = document.activeElement
    const target = panel.current?.querySelector<HTMLElement>('input:not(:disabled), select:not(:disabled)')
    ;(target ?? panel.current)?.focus()
    return () => {
      if (previous instanceof HTMLElement) previous.focus()
    }
  }, [])
  return createPortal(
    <div
      className="manage-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <section
        ref={panel}
        className={'manage-dialog' + (wide ? ' wide' : '')}
        tabIndex={-1}
        aria-modal="true"
        role="dialog"
        aria-label={title}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            close()
            e.stopPropagation()
          }
          if (e.key !== 'Tab') return
          const controls = Array.from(
            e.currentTarget.querySelectorAll<HTMLElement>(
              'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary',
            ),
          ).filter((el) => el.getClientRects().length)
          const index = controls.indexOf(document.activeElement as HTMLElement)
          if (index < 0 || (e.shiftKey ? index === 0 : index === controls.length - 1)) {
            e.preventDefault()
            controls[e.shiftKey ? controls.length - 1 : 0]?.focus()
          }
        }}
      >
        <div className="manage-dialog-head">
          <h2>{title}</h2>
          <button className="bare" aria-label="关闭" onClick={close}>
            <X size={16} />
          </button>
        </div>
        {children}
      </section>
    </div>,
    document.body,
  )
}

const labels = { assets: '素材', clips: '切片', datasets: '数据集', definitions: '定义', samples: '样本' }
export function ItemActions({
  item,
  collection,
  run,
  busy,
}: Pick<ManagementProps, 'run' | 'busy'> & {
  item: { id: string; name: string }
  collection: keyof typeof labels
}) {
  const [mode, setMode] = useState<'rename' | 'delete'>()
  const [name, setName] = useState('')
  const label = labels[collection]
  const deleting = mode === 'delete'
  const close = () => setMode(undefined)
  const path = collection + '/' + item.id
  async function submit() {
    if (busy || (!deleting && !name.trim())) return
    const ok = deleting
      ? await run(() => remove(path), label + '已删除')
      : await run(() => patch(path, { name: name.trim() }), label + '已重命名')
    if (ok || deleting) close()
  }
  return (
    <>
      {collection !== 'definitions' && (
        <button
          title={'重命名' + label}
          className="bare"
          disabled={busy}
          onClick={() => {
            setName(item.name)
            setMode('rename')
          }}
        >
          <Pencil size={14} />
        </button>
      )}
      <button
        title={'删除' + label}
        className="bare danger"
        disabled={busy}
        onClick={() => setMode('delete')}
      >
        <Trash2 size={14} />
      </button>
      {mode && (
        <Dialog title={(deleting ? '删除' : '重命名') + label} close={close}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void submit()
            }}
          >
            <div className="manage-dialog-body">
              {deleting ? (
                <p>
                  确认删除“{item.name}”？如已有其他对象引用，工作台会列出这些引用并保留{label}。
                </p>
              ) : (
                <label>
                  新名称
                  <input required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
                </label>
              )}
            </div>
            <div className="manage-dialog-foot">
              <button type="button" onClick={close}>
                取消
              </button>
              <button
                className={deleting ? 'danger' : 'primary'}
                disabled={busy || (!deleting && !name.trim())}
              >
                {deleting ? '确认删除' : '保存名称'}
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </>
  )
}
