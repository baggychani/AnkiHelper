const INVALID_FILE_CHARS = /[\\/:*?"<>|]/g

/** Suggested APKG name from the name already shown for this workspace. */
export function suggestedApkgName(sourceName: string, copy = false): string {
  const leaf = (sourceName.split(/[\\/]/).pop() ?? '').trim()
  const stem = leaf.replace(/\.apkg$/i, '').replace(INVALID_FILE_CHARS, '_').replace(/[. ]+$/g, '').trim()
  return `${stem || 'Anki'}${copy ? '_수정본' : ''}.apkg`
}
