import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  playerActionDraftForSave,
  playerActionDraftReady,
  storyTrigger,
} from './storyAction.ts'

test('story draft controls stay locked until the GET resolved with draft data', () => {
  // Pending and failed loads both leave no usable server draft.
  assert.equal(playerActionDraftReady({ isSuccess: false, data: undefined }), false)
  // A cached success without data is not a loaded draft either.
  assert.equal(playerActionDraftReady({ isSuccess: true, data: undefined }), false)
  // A successful load of a genuinely empty or populated draft is ready.
  assert.equal(playerActionDraftReady({ isSuccess: true, data: { text: '' } }), true)
  assert.equal(playerActionDraftReady({ isSuccess: true, data: { text: '已有草稿' } }), true)
  // A background refetch can replace the visible draft; stay locked until it lands.
  assert.equal(
    playerActionDraftReady({ isSuccess: true, isFetching: true, data: { text: '已有草稿' } }),
    false,
  )
})

test('saving a player action keeps real text and clears empty or whitespace-only drafts', () => {
  assert.equal(playerActionDraftForSave('今晚去码头找船夫'), '今晚去码头找船夫')
  assert.equal(playerActionDraftForSave('  第一行\n第二行  '), '  第一行\n第二行  ')
  assert.equal(playerActionDraftForSave(''), '')
  assert.equal(playerActionDraftForSave('   \n\t '), '')
})

test('the immersive story input triggers the director generation with text or continue', () => {
  assert.deepEqual(storyTrigger('  推开门  '), { type: 'player_action', text: '推开门' })
  assert.deepEqual(storyTrigger(''), { type: 'continue' })
  assert.deepEqual(storyTrigger('  \n '), { type: 'continue' })
})
