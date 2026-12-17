import { StrictMode, useState } from 'react'
import { createRoot } from 'react-dom/client'
import type { NoteType } from '../src/api'
import { DataPage } from '../src/pages/DataPage'
import '../src/styles.css'

const fields = ['ID', 'Hindi', 'Romanization', 'Meaning', 'Gender', 'Sentence', 'SentenceMeaning']
const count = Math.max(1, Math.min(100000, Number(new URLSearchParams(location.search).get('rows')) || 80))
const noteType: NoteType = {
  id: 'delhi',
  name: 'New_Delhi',
  fields: fields.map((name, order) => ({ name, order })),
  templates: [],
  css: '',
  notes: Array.from({ length: count }, (_, index) => fields.map((name) => `${name} 값 ${index + 1} 화면 밖으로 밀릴 만큼 긴 문장입니다`)),
}

export function Shell() {
  const [data, setData] = useState(noteType)
  return <main className="h-screen overflow-hidden bg-[#eef1f7] p-3">
    <div className="flex h-full min-w-0">
      <aside className="w-[224px] shrink-0" />
      <section className="ml-4 flex h-full min-w-0 flex-1 flex-col overflow-hidden">
        <header className="h-[72px] shrink-0" />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden px-3 pb-4">
          <DataPage noteType={data} onUpdate={async (row, column, value) => setData((current) => {
            const notes = current.notes.slice()
            notes[row] = notes[row].slice()
            notes[row][column] = value
            return { ...current, notes }
          })} />
        </div>
      </section>
    </div>
  </main>
}

createRoot(document.getElementById('root')!).render(<StrictMode><Shell /></StrictMode>)
