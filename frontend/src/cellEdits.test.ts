import { expect, it, vi } from 'vitest'
import { createCellEdits } from './cellEdits'

it('serializes full-workspace replies and keeps a failed edit for explicit retry', async () => {
  const edits = createCellEdits()
  const order: string[] = []
  const first = vi.fn().mockImplementationOnce(async () => {
    order.push('first')
    throw new Error('rejected')
  }).mockImplementationOnce(async () => { order.push('retry') })
  edits.stage('1:0', 'draft', first)
  edits.stage('2:0', 'next', async () => { order.push('second') })
  const blur = edits.commit('1:0')
  expect(await edits.flush()).toBe(false)
  expect(await blur).toBe(false)
  expect(order).toEqual(['first', 'second'])
  expect(edits.get('1:0')).toBe('draft')
  expect(edits.get('2:0')).toBeUndefined()
  expect(await edits.flush()).toBe(true)
  expect(order).toEqual(['first', 'second', 'retry'])
})

it('does not send a cancelled edit waiting behind another cell', async () => {
  const edits = createCellEdits()
  const cancelled = vi.fn()
  edits.stage('1:0', 'first', async () => {})
  edits.stage('2:0', 'second', cancelled)
  const save = edits.flush()
  edits.clear('2:0')
  expect(await save).toBe(true)
  expect(cancelled).not.toHaveBeenCalled()
})

it('does not mark an edit typed during a previous save as persisted', async () => {
  const edits = createCellEdits()
  const newer = vi.fn().mockResolvedValue(undefined)
  edits.stage('1:0', 'first', async () => { edits.stage('1:0', 'newer', newer) })
  expect(await edits.flush()).toBe(false)
  expect(edits.get('1:0')).toBe('newer')
  expect(await edits.flush()).toBe(true)
  expect(newer).toHaveBeenCalledOnce()
})
