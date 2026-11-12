import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  createPresetDraft,
  normalizePreset,
  presetDirty,
  toWirePresetNodes,
} from './promptPreset.ts'

const payload = {
  preset: {
    schema_version: 1 as const,
    preset_id: 'preset-1',
    total_budget: 100,
    system: [
      {
        name: 'group',
        enabled: true,
        entries: 'both' as const,
        text: null,
        children: [
          {
            name: 'leaf',
            enabled: true,
            entries: 'advance' as const,
            text: 'hello',
          },
        ],
      },
    ],
    user: [],
  },
}

test('a draft cloned from the canonical preset keeps generated node ids', () => {
  const canonical = normalizePreset(payload.preset)
  const groupId = canonical.system[0].id
  const leafId = canonical.system[0].children[0].id
  assert.equal(typeof groupId, 'string')
  assert.equal(typeof leafId, 'string')
  assert.notEqual(groupId, leafId)

  const draft = createPresetDraft(canonical)
  assert.equal(draft.system[0].id, groupId)
  assert.equal(draft.system[0].children[0].id, leafId)
})

test('wire conversion preserves canonical ids and group shape', () => {
  const canonical = normalizePreset(payload.preset)
  const wire = toWirePresetNodes(canonical.system)
  assert.equal(wire[0].id, canonical.system[0].id)
  assert.equal(wire[0].text, null)
  assert.equal(wire[0].children?.[0].id, canonical.system[0].children[0].id)
  assert.equal(wire[0].children?.[0].text, 'hello')
})

test('dirty comparison ignores an unchanged clone and catches budget edits', () => {
  const canonical = normalizePreset(payload.preset)
  assert.equal(presetDirty(createPresetDraft(canonical), canonical), false)
  assert.equal(
    presetDirty({ ...createPresetDraft(canonical), totalBudget: '101' }, canonical),
    true,
  )
})
