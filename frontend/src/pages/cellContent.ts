export function splitCellContent(value: string) {
  const mediaMatches = [...value.matchAll(/\[sound:([^\]]+)\]|<(img|audio|video)\b[^>]*\bsrc=["']([^"']+)["'][^>]*>(?:[\s\S]*?<\/\2>)?/gi)]
  const media = mediaMatches.map((match) => {
    const filename = match[1] ?? match[3]?.split(/[\\/]/).pop() ?? ''
    return { filename, isSound: match[2]?.toLowerCase() !== 'img' }
  }).filter((item) => item.filename)
  const text = value
    .replace(/\[sound:[^\]]+\]/gi, ' ')
    .replace(/<img\b[^>]*>/gi, ' ')
    .replace(/<(audio|video)\b[^>]*>[\s\S]*?<\/\1>/gi, ' ')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()
  return { text, media, filename: media[0]?.filename }
}
