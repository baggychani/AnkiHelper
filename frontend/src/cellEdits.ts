type Edit = {
  value: string
  apply: () => Promise<void>
  request?: Promise<boolean>
}

// Blur and a file action can arrive in either order. Share the same PATCH and
// keep failed edits available until a retry, Escape or a workspace replacement.
export function createCellEdits(onDirty?: (dirty: boolean) => void) {
  const edits = new Map<string, Edit>()
  let tail = Promise.resolve()

  function clear(key: string) {
    edits.delete(key)
    onDirty?.(edits.size > 0)
  }

  function commit(key: string): Promise<boolean> {
    const edit = edits.get(key)
    if (!edit) return Promise.resolve(true)
    if (edit.request) return edit.request
    // Each PATCH returns a full workspace. Apply results in edit order.
    const request = tail.then(() => {
      // The user may have cancelled a queued edit while another row was saving.
      if (edits.get(key) === edit) return edit.apply()
    }).then(
      () => {
        if (edits.get(key) === edit) clear(key)
        return true
      },
      () => {
        edit.request = undefined
        return false
      },
    )
    tail = request.then(() => undefined)
    edit.request = request
    return request
  }

  return {
    get: (key: string) => edits.get(key)?.value,
    hasChanges: () => edits.size > 0,
    stage(key: string, value: string, apply: Edit['apply']) {
      edits.set(key, { value, apply })
      onDirty?.(true)
    },
    clear,
    commit,
    async flush() {
      const results = await Promise.all([...edits.keys()].map(commit))
      return results.every(Boolean) && edits.size === 0
    },
    settled: () => tail,
    reset() {
      edits.clear()
      onDirty?.(false)
    },
  }
}

export type CellEdits = ReturnType<typeof createCellEdits>
