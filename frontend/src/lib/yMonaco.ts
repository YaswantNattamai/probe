// Two-way binding between a Yjs Y.Text and a Monaco text model, with remote cursors.
//
// Adapted from y-monaco 0.1.6 (MIT License, Copyright (c) 2019 Kevin Jahns), with three changes
// (DECISIONS D39):
//  1. A collapsed cursor is anchored to the character on its LEFT (assoc -1). The original
//     anchors to the right, so when two people type at the same spot at the same time, a
//     remote insert pushed your cursor past their text and the two inputs interleaved letter
//     by letter. Anchoring left keeps your cursor after your own last character, as Google
//     Docs does.
//  2. Listeners and your shared cursor are cleaned up on destroy (the original leaked the
//     cursor listener and left a ghost cursor behind).
//  3. Typed, and imports Monaco from the app's single instance (no path alias needed).
import * as Y from 'yjs'
import { createMutex } from 'lib0/mutex'
import type { Awareness } from 'y-protocols/awareness'
import { monaco } from './monaco'

interface RelativeSelection {
  start: Y.RelativePosition
  end: Y.RelativePosition
  direction: monaco.SelectionDirection
}

function relativeSelection(editor: monaco.editor.IStandaloneCodeEditor, model: monaco.editor.ITextModel, type: Y.Text): RelativeSelection | null {
  const sel = editor.getSelection()
  if (!sel) return null
  const collapsed = sel.isEmpty()
  return {
    start: Y.createRelativePositionFromTypeIndex(type, model.getOffsetAt(sel.getStartPosition()), collapsed ? -1 : 0),
    end: Y.createRelativePositionFromTypeIndex(type, model.getOffsetAt(sel.getEndPosition()), -1),
    direction: sel.getDirection(),
  }
}

function absoluteSelection(model: monaco.editor.ITextModel, type: Y.Text, rel: RelativeSelection, doc: Y.Doc): monaco.Selection | null {
  const start = Y.createAbsolutePositionFromRelativePosition(rel.start, doc)
  const end = Y.createAbsolutePositionFromRelativePosition(rel.end, doc)
  if (!start || !end || start.type !== type || end.type !== type) return null
  const s = model.getPositionAt(start.index)
  const e = model.getPositionAt(end.index)
  return monaco.Selection.createWithDirection(s.lineNumber, s.column, e.lineNumber, e.column, rel.direction)
}

export class MonacoBinding {
  private doc: Y.Doc
  private mux = createMutex()
  private saved = new Map<monaco.editor.IStandaloneCodeEditor, RelativeSelection>()
  private decorations = new Map<monaco.editor.IStandaloneCodeEditor, string[]>()
  private disposables: monaco.IDisposable[] = []
  private ytext: Y.Text
  private model: monaco.editor.ITextModel
  private editors: Set<monaco.editor.IStandaloneCodeEditor>
  private awareness: Awareness | null

  constructor(ytext: Y.Text, model: monaco.editor.ITextModel, editors: Set<monaco.editor.IStandaloneCodeEditor>, awareness: Awareness | null) {
    this.ytext = ytext
    this.model = model
    this.editors = editors
    this.awareness = awareness
    this.doc = ytext.doc!

    this.doc.on('beforeAllTransactions', this.beforeTransaction)
    ytext.observe(this.onYText)
    if (model.getValue() !== ytext.toString()) model.setValue(ytext.toString())

    this.disposables.push(
      model.onDidChangeContent((event) => {
        this.mux(() => {
          this.doc.transact(() => {
            // Apply right to left so earlier offsets stay valid.
            ;[...event.changes].sort((a, b) => b.rangeOffset - a.rangeOffset).forEach((c) => {
              ytext.delete(c.rangeOffset, c.rangeLength)
              ytext.insert(c.rangeOffset, c.text)
            })
          }, this)
        })
      }),
      model.onWillDispose(() => this.destroy()),
    )

    if (awareness) {
      editors.forEach((editor) => {
        this.disposables.push(editor.onDidChangeCursorSelection(() => this.publishSelection(editor)))
      })
      awareness.on('change', this.renderRemote)
    }
  }

  private beforeTransaction = () => {
    this.mux(() => {
      this.saved = new Map()
      this.editors.forEach((editor) => {
        if (editor.getModel() !== this.model) return
        const rel = relativeSelection(editor, this.model, this.ytext)
        if (rel) this.saved.set(editor, rel)
      })
    })
  }

  private onYText = (event: Y.YTextEvent) => {
    this.mux(() => {
      let index = 0
      event.delta.forEach((op) => {
        if (op.retain !== undefined) {
          index += op.retain
        } else if (op.insert !== undefined) {
          const pos = this.model.getPositionAt(index)
          const text = op.insert as string
          this.model.applyEdits([{ range: new monaco.Range(pos.lineNumber, pos.column, pos.lineNumber, pos.column), text }])
          index += text.length
        } else if (op.delete !== undefined) {
          const pos = this.model.getPositionAt(index)
          const end = this.model.getPositionAt(index + op.delete)
          this.model.applyEdits([{ range: new monaco.Range(pos.lineNumber, pos.column, end.lineNumber, end.column), text: '' }])
        }
      })
      this.saved.forEach((rel, editor) => {
        const sel = absoluteSelection(this.model, this.ytext, rel, this.doc)
        if (sel) editor.setSelection(sel)
      })
    })
    this.renderRemote()
  }

  private publishSelection(editor: monaco.editor.IStandaloneCodeEditor) {
    if (!this.awareness || editor.getModel() !== this.model) return
    const sel = editor.getSelection()
    if (!sel) return
    let anchor = this.model.getOffsetAt(sel.getStartPosition())
    let head = this.model.getOffsetAt(sel.getEndPosition())
    if (sel.getDirection() === monaco.SelectionDirection.RTL) [anchor, head] = [head, anchor]
    this.awareness.setLocalStateField('selection', {
      field: this.field,
      anchor: Y.createRelativePositionFromTypeIndex(this.ytext, anchor, anchor === head ? -1 : 0),
      head: Y.createRelativePositionFromTypeIndex(this.ytext, head, -1),
    })
  }

  /** Which shared text this selection belongs to (a room has two editors). */
  private get field(): string {
    let name = ''
    this.doc.share.forEach((value, key) => { if ((value as unknown) === this.ytext) name = key })
    return name
  }

  private renderRemote = () => {
    if (!this.awareness) return
    const field = this.field
    this.editors.forEach((editor) => {
      if (editor.getModel() !== this.model) return
      const next: monaco.editor.IModelDeltaDecoration[] = []
      this.awareness!.getStates().forEach((state, clientId) => {
        const sel = (state as { selection?: { field?: string; anchor?: Y.RelativePosition; head?: Y.RelativePosition } }).selection
        if (clientId === this.doc.clientID || !sel?.anchor || !sel.head || (sel.field && sel.field !== field)) return
        const a = Y.createAbsolutePositionFromRelativePosition(sel.anchor, this.doc)
        const h = Y.createAbsolutePositionFromRelativePosition(sel.head, this.doc)
        if (!a || !h || a.type !== this.ytext || h.type !== this.ytext) return
        const forward = a.index <= h.index
        const start = this.model.getPositionAt(forward ? a.index : h.index)
        const end = this.model.getPositionAt(forward ? h.index : a.index)
        next.push({
          range: new monaco.Range(start.lineNumber, start.column, end.lineNumber, end.column),
          options: {
            className: `yRemoteSelection yRemoteSelection-${clientId}`,
            afterContentClassName: forward ? `yRemoteSelectionHead yRemoteSelectionHead-${clientId}` : null,
            beforeContentClassName: forward ? null : `yRemoteSelectionHead yRemoteSelectionHead-${clientId}`,
          },
        })
      })
      this.decorations.set(editor, editor.deltaDecorations(this.decorations.get(editor) ?? [], next))
    })
  }

  destroy(): void {
    this.disposables.forEach((d) => d.dispose())
    this.disposables = []
    this.ytext.unobserve(this.onYText)
    this.doc.off('beforeAllTransactions', this.beforeTransaction)
    if (this.awareness) {
      this.awareness.off('change', this.renderRemote)
      const local = this.awareness.getLocalState() as { selection?: { field?: string } } | null
      if (local?.selection?.field === this.field) this.awareness.setLocalStateField('selection', null)
    }
  }
}
