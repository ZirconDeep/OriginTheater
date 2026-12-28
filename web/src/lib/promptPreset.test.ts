import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  createPresetDraft,
  isValidBudgetInput,
  normalizePreset,
  presetDirty,
  toWirePreset,
  toWirePresetNodes,
} from './promptPreset.ts'

const payload = {
  preset: {
    schema_version: 2 as const,
    preset_id: 'preset-1',
    total_budget: 100,
    system: [
      {
        name: 'group',
        kind: 'node' as const,
        enabled: true,
        text: null,
        children: [
          {
            name: 'leaf',
            kind: 'node' as const,
            enabled: true,
            text: 'hello',
          },
        ],
      },
    ],
    context: [
      {
        name: '最近正文',
        kind: 'node' as const,
        enabled: true,
        text: '{{plot.recent}}',
      },
    ],
    history: {
      id: 'history-1',
      name: '本轮历史',
      enabled: true,
      budget: 16000,
      allow_director_log: false,
    },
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
  assert.equal(draft.context[0].text, '{{plot.recent}}')
  assert.equal(draft.history.id, 'history-1')
})

test('wire conversion preserves canonical ids and group shape without entries', () => {
  const canonical = normalizePreset(payload.preset)
  const wire = toWirePresetNodes(canonical.system)
  assert.equal(wire[0].id, canonical.system[0].id)
  assert.equal(wire[0].text, null)
  assert.equal(wire[0].children?.[0].id, canonical.system[0].children[0].id)
  assert.equal(wire[0].children?.[0].text, 'hello')
  assert.equal('entries' in (wire[0] ?? {}), false)
  assert.equal('entries' in (wire[0]?.children?.[0] ?? {}), false)
})

test('wire preset is schema v2 with context and an unlimited history budget preserved', () => {
  const canonical = normalizePreset(payload.preset)
  const draft = createPresetDraft(canonical)
  draft.historyBudget = ''
  draft.context[0].text = 'changed'
  const wire = toWirePreset(draft, 'preset-1')
  assert.equal(wire.schema_version, 2)
  assert.equal(wire.preset_id, 'preset-1')
  assert.equal(wire.total_budget, 100)
  assert.equal(wire.system?.[0]?.text, null)
  assert.equal(wire.context?.[0]?.text, 'changed')
  assert.ok(wire.history)
  assert.equal(wire.history.id, 'history-1')
  assert.equal(wire.history.name, '本轮历史')
  assert.equal(wire.history.enabled, true)
  assert.equal(wire.history.allow_director_log, false)
  // null means unlimited; it must survive JSON serialisation, not fall back
  // to the server's 16000 default.
  assert.equal(JSON.parse(JSON.stringify(wire)).history.budget, null)
  assert.equal('user' in wire, false)
})

test('a missing history node falls back to the unlimited default engine node', () => {
  const canonical = normalizePreset({
    schema_version: 2,
    total_budget: null,
    system: [],
    context: [],
  } as never)
  assert.equal(canonical.history.name, '本轮历史')
  assert.equal(canonical.history.enabled, true)
  assert.equal(canonical.history.budget, null)
  assert.equal(canonical.history.allow_director_log, false)
  assert.equal(canonical.historyBudget, '')
  assert.equal(typeof canonical.history.id, 'string')
  assert.equal(canonical.totalBudget, '')
  assert.equal(canonical.system.length, 1)
  assert.equal(canonical.system[0].kind, 'tool_rules')
})

test('a missing preset normalizes to unlimited defaults and a stable tool_rules node', () => {
  const first = normalizePreset(null)
  const second = normalizePreset(null)
  assert.equal(first.totalBudget, '')
  assert.equal(first.historyBudget, '')
  assert.equal(first.history.budget, null)
  assert.equal(first.history.allow_director_log, false)
  assert.equal(first.system.length, 1)
  assert.equal(first.system[0].kind, 'tool_rules')
  assert.equal(first.system[0].id, second.system[0].id)
  const wire = toWirePreset(first)
  assert.equal(wire.system?.[0]?.kind, 'tool_rules')
  assert.equal(wire.system?.[0]?.enabled, true)
  assert.equal(wire.system?.[0]?.text, '')
  assert.equal(wire.total_budget, null)
  assert.equal(wire.history?.budget, null)
  assert.equal(wire.history?.allow_director_log, false)
})

test('nested tool_rules is not duplicated and tampered fields are normalized', () => {
  const canonical = normalizePreset({
    schema_version: 2,
    total_budget: null,
    system: [
      {
        id: 'grp-1',
        name: '分组',
        kind: 'node',
        enabled: true,
        text: null,
        children: [
          {
            id: 'rules-1',
            name: '工具规则',
            kind: 'tool_rules',
            enabled: false,
            text: 'fake',
            children: [],
            budget: 10,
          },
        ],
      },
    ],
    context: [],
    history: { id: 'h-1', name: '本轮历史', enabled: true, budget: null, allow_director_log: false },
  })
  assert.equal(canonical.system.length, 1)
  const rules = canonical.system[0].children[0]
  assert.equal(rules.id, 'rules-1')
  assert.equal(rules.enabled, true)
  assert.equal(rules.text, '')
  assert.deepEqual(rules.children, [])
  assert.equal(rules.budget, null)
})

test('dirty comparison ignores an unchanged clone and catches edits in every section', () => {
  const canonical = normalizePreset(payload.preset)
  assert.equal(presetDirty(createPresetDraft(canonical), canonical), false)
  assert.equal(
    presetDirty({ ...createPresetDraft(canonical), totalBudget: '101' }, canonical),
    true,
  )
  const contextEdit = createPresetDraft(canonical)
  contextEdit.context[0].text = 'edited'
  assert.equal(presetDirty(contextEdit, canonical), true)
  const historyEdit = createPresetDraft(canonical)
  historyEdit.historyBudget = '0'
  assert.equal(presetDirty(historyEdit, canonical), true)
  const logToggle = createPresetDraft(canonical)
  logToggle.history.allow_director_log = true
  assert.equal(presetDirty(logToggle, canonical), true)
  assert.equal(toWirePreset(logToggle).history?.allow_director_log, true)
  assert.equal(isValidBudgetInput(''), true)
  assert.equal(isValidBudgetInput('16000'), true)
  assert.equal(isValidBudgetInput('0'), false)
  assert.equal(isValidBudgetInput('-5'), false)
  assert.equal(isValidBudgetInput('1.5'), false)
  assert.equal(isValidBudgetInput('abc'), false)
})
