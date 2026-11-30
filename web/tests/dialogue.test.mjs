// web/tests/dialogue.test.mjs — M6 §2.1: Gus's dialogue box (pure logic + contract additions).
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { HOTSPOTS, PANEL_IDS, Z, createDialogueController, createPanelController } from '../app/contract.js';
import { suggestQuestions, FALLBACK_SUGGESTIONS, MAX_SUGGESTIONS, MIN_SUGGESTIONS } from '../dialogue/suggestions.js';
import { PORTRAIT_FRAMES, PORTRAIT_CROP, portraitSourceRect, latestGusLine, pendingUserText } from '../dialogue/dialogue.js';
import { DEFAULT_ATLAS } from '../room.js';
import { MOODS } from '../state_view.js';
import { computeStageLayout } from '../scene/geometry.js';
import { createMovement } from '../scene/movement.js';
import { familySpeakerAnchor, isSpeakerSteady, isSpeakerAvailable, speakerViewportAnchor } from '../scene/speakers.js';

const guest = (id, name, over = {}) => ({ id, name, email: 'm***@example.com', dish: null, invite: null, ...over });
const state = (over = {}) => ({
  mood: 'CONTENT',
  rollback: { detected: false, detected_at: null, lost: [] },
  rollback_history: [],
  plan: { guests: [] },
  lessons: [],
  degraded: false,
  ...over,
});

describe('M6 dialogue: suggested questions', () => {
  it('always offers 3–4 distinct questions, even with no state at all', () => {
    assert.equal(MIN_SUGGESTIONS, 3);
    assert.equal(MAX_SUGGESTIONS, 4);
    const cases = [null, undefined, {}, state(), state({ mood: 'SHOOK' }), state({ plan: null, lessons: null })];
    for (const mood of MOODS) cases.push(state({ mood }), state({ mood, plan: { guests: [guest('g1', 'Maya')] }, lessons: ['x'], rollback_history: [{ restore_id: 'r' }] }));
    for (const s of cases) {
      const list = suggestQuestions(s);
      assert.ok(list.length >= 3 && list.length <= 4, JSON.stringify(list));
      assert.equal(new Set(list).size, list.length);
      for (const q of list) assert.ok(typeof q === 'string' && q.length > 0 && q.length <= 60, q);
    }
    assert.deepEqual(suggestQuestions(null), ['Who should we invite to dinner?', FALLBACK_SUGGESTIONS[0], FALLBACK_SUGGESTIONS[1]]);
  });

  it('after a rollback it leads with "What got erased?"', () => {
    const list = suggestQuestions(state({ mood: 'SHOOK', rollback: { detected: true, detected_at: 't', lost: [{ seq: 4 }] } }));
    assert.equal(list[0], 'What got erased?');
    assert.equal(list[1], 'What do you still remember?');
    // SHOOK mood alone counts too (the view model treats it as a rollback)
    assert.equal(suggestQuestions(state({ mood: 'SHOOK' }))[0], 'What got erased?');
    assert.ok(!suggestQuestions(state()).includes('What got erased?'));
  });

  it('with guests but no invites it offers "Send the invitations"', () => {
    const noInvites = suggestQuestions(state({ plan: { guests: [guest('g1', 'Maya'), guest('g2', 'Sam', { dish: 'rolls' })] } }));
    assert.ok(noInvites.includes('Send the invitations'));
    assert.ok(noInvites.includes('What should Maya bring?'));
    assert.ok(!noInvites.includes('Who should we invite to dinner?'));

    const partly = suggestQuestions(state({ plan: { guests: [guest('g1', 'Maya', { invite: { status: 'done', at: 't' } }), guest('g2', 'Sam', { invite: { status: 'failed', at: 't' } })] } }));
    assert.ok(partly.includes('Send the invitations'));

    const allSent = suggestQuestions(state({ plan: { guests: [guest('g1', 'Maya', { dish: 'pie', invite: { status: 'done', at: 't' } })] } }));
    assert.ok(!allSent.includes('Send the invitations'));
    assert.ok(allSent.includes('Did everyone get their invitation?'));
    assert.ok(allSent.includes("Who's bringing what?"));
  });

  it('with an empty plan it asks who to invite; moods add their own question', () => {
    assert.equal(suggestQuestions(state())[0], 'Who should we invite to dinner?');
    assert.equal(suggestQuestions(state({ mood: 'STUFFED' }))[0], 'How is your stomach holding up?');
    assert.equal(suggestQuestions(state({ mood: 'HEATED' }))[0], "What's got you so worked up?");
    assert.equal(suggestQuestions(state({ mood: 'DROWSY' }))[0], 'Wake up, Gus — are you with us?');
    assert.equal(suggestQuestions(state({ mood: 'GROGGY' }))[0], 'Did you sleep well?');
  });

  it('memory state: lessons, past rewinds and degraded memory', () => {
    assert.ok(suggestQuestions(state({ lessons: ['Never trust a checkpoint.'] })).includes('What have you learned so far?'));
    assert.ok(suggestQuestions(state({ rollback_history: [{ restore_id: 'r1' }] })).includes('What did the last rewind erase?'));
    assert.equal(suggestQuestions(state({ degraded: true }))[0], 'Is your memory working right now?');
  });

  it('a long guest name is shortened, never injected raw', () => {
    const list = suggestQuestions(state({ plan: { guests: [guest('g1', `  ${'A'.repeat(80)}  `)] } }));
    const q = list.find((x) => x.startsWith('What should '));
    assert.ok(q && q.length <= 60, q);
  });
});

describe('M6 dialogue: controller + contract additions', () => {
  it('HOTSPOTS.gus opens the dialogue and keeps the chat book as its history', () => {
    assert.equal(HOTSPOTS.gus.dialogue, true);
    assert.equal(HOTSPOTS.gus.panel, 'chat');
    for (const [id, h] of Object.entries(HOTSPOTS)) {
      assert.ok(PANEL_IDS.includes(h.panel));
      if (id !== 'gus') assert.equal(h.dialogue, undefined, `${id} must still open its book`);
    }
    assert.ok(Z.dialogue > Z.bubble && Z.dialogue > Z.hud && Z.dialogue < Z.book);
    const css = readFileSync(new URL('../styles/base.css', import.meta.url), 'utf8');
    assert.match(css, new RegExp(`--z-dialogue:\\s*${Z.dialogue};`));
  });

  it('opens once, closes once, and carries the focus-restore wish', () => {
    const d = createDialogueController();
    const events = [];
    const unsub = d.subscribe((ev) => events.push([ev.type, ev.source, ev.restoreFocus]));
    assert.equal(d.isOpen(), false);
    d.close(); // no-op
    assert.equal(d.open({ source: 'hotspot' }), true);
    assert.equal(d.open({ source: 'bubble' }), true); // already open: no second event
    assert.deepEqual(d.getState(), { open: true, source: 'hotspot' });
    d.close();
    d.close();
    assert.equal(d.toggle({ source: 'keyboard' }), true);
    d.close({ restoreFocus: false });
    assert.equal(d.toggle(), true);
    assert.equal(d.toggle(), false);
    unsub();
    d.open();
    assert.deepEqual(events, [
      ['open', 'hotspot', false],
      ['close', 'hotspot', true],
      ['open', 'keyboard', false],
      ['close', 'keyboard', false],
      ['open', 'unknown', false],
      ['close', 'unknown', true],
    ]);
  });

  it('main.js keeps the dialogue and the books exclusive and routes Escape', () => {
    // the same wiring as web/main.js, on the real controllers
    const panels = createPanelController();
    const d = createDialogueController();
    panels.subscribe((ev) => { if (ev.type === 'open') d.close({ restoreFocus: false }); });
    d.subscribe((ev) => { if (ev.type === 'open' && panels.getOpen()) panels.close(); });
    d.open({ source: 'hotspot' });
    panels.open('chat', { source: 'dialogue' }); // "History"
    assert.equal(d.isOpen(), false);
    assert.equal(panels.getOpen().panelId, 'chat');
    d.open({ source: 'bubble' });
    assert.equal(panels.getOpen(), null);
    assert.equal(d.isOpen(), true);

    const main = readFileSync(new URL('../main.js', import.meta.url), 'utf8');
    assert.match(main, /if \(ev\.type === 'open'\) dialogue\.close\(\{ restoreFocus: false \}\)/);
    assert.match(main, /e\.key === 'Escape' && dialogue\.isOpen\(\)/);
    assert.ok(main.indexOf("e.key === 'Escape' && panels.getOpen()") < main.indexOf("e.key === 'Escape' && dialogue.isOpen()"), 'a book closes first');
  });

  it('the dialogue sends only through actions.sendChat and links to the chat book', () => {
    const src = readFileSync(new URL('../dialogue/dialogue.js', import.meta.url), 'utf8');
    assert.match(src, /actions\.sendChat\(text\)/);
    assert.match(src, /panels\.open\('chat', \{ source: 'dialogue' \}\)/);
    assert.match(src, /setAttribute\('role', 'dialog'\)/);
    assert.doesNotMatch(src, /fetch\(|\/api\//);
  });
});

describe('M6 dialogue: portrait and latest reply', () => {
  it('crops a head from the existing gus_standing sheet for every mood', () => {
    const sheet = DEFAULT_ATLAS.sheets.gus_standing;
    const [fw, fh] = sheet.frame_size;
    const [sheetW, sheetH] = sheet.sheet_size || [fw * sheet.cols, fh * 6];
    assert.deepEqual(Object.keys(PORTRAIT_FRAMES).sort(), [...MOODS].sort());
    for (const mood of MOODS) {
      const r = portraitSourceRect(mood);
      assert.ok(r.sx >= 0 && r.sy >= 0 && r.sx + r.sw <= sheetW && r.sy + r.sh <= sheetH, `${mood}: ${JSON.stringify(r)}`);
      // the crop stays inside ONE frame cell (no neighbour bleeding in)
      assert.equal(Math.floor(r.sx / fw), Math.floor((r.sx + r.sw - 1) / fw));
      assert.equal(Math.floor(r.sy / fh), Math.floor((r.sy + r.sh - 1) / fh));
      assert.equal(r.sw, PORTRAIT_CROP.w);
    }
    assert.equal(portraitSourceRect('NOPE').frame, PORTRAIT_FRAMES.CONTENT);
    assert.match(sheet.file, /gus-standing\.png$/);
  });

  it('shows the newest Gus message, with its rewind marker; before any chat, the state line', () => {
    const history = [
      { role: 'gus', text: 'Old line.' },
      { role: 'user', text: 'hi' },
      { role: 'gus', text: ' Newest line. ', recovered: true, sourceBadge: 'LLM' },
      { role: 'user', text: 'and?', pending: true },
    ];
    assert.deepEqual(latestGusLine(history, { speech: 'x' }), { text: 'Newest line.', from: 'history', recovered: true, lost: false, sourceBadge: 'LLM' });
    assert.equal(pendingUserText(history), 'and?');
    assert.equal(pendingUserText(history.slice(0, 3)), '');
    assert.deepEqual(latestGusLine([], { speech: ' Pass the gravy. ' }), { text: 'Pass the gravy.', from: 'state', recovered: false, lost: false, sourceBadge: null });
    assert.equal(latestGusLine(null, null).text, '');
    assert.equal(latestGusLine([{ role: 'gus', text: 'gone', lost: true }], null).lost, true);
  });
});

describe('M6 family: speaker anchors from the movement snapshot', () => {
  const movement = createMovement({ seed: 3, now: 0 });
  const snap = movement.getSnapshot();
  const desktop = computeStageLayout(1000, 540);

  it('anchors sit above each seated or standing family member', () => {
    for (const id of ['lisa', 'june']) {
      const a = familySpeakerAnchor(id, snap);
      assert.equal(a.x, snap[id].seatX);
      assert.ok(a.y < snap[id].seatY - 100);
    }
    const ray = familySpeakerAnchor('ray', snap);
    assert.equal(snap.ray.pose, 'stand');
    assert.ok(ray.y < snap.ray.y - 180 && ray.y > 0);
    assert.equal(familySpeakerAnchor('nobody', snap), null);
    assert.equal(familySpeakerAnchor('lisa', null), null);
  });

  it('a walking or mid-sit speaker is not steady', () => {
    assert.equal(isSpeakerSteady('lisa', snap), true);
    assert.equal(isSpeakerSteady('ray', snap), true);
    assert.equal(isSpeakerSteady('ray', { ray: { ...snap.ray, moving: true, phase: 'to_chair' } }), false);
    assert.equal(isSpeakerSteady('ray', { ray: { ...snap.ray, phase: 'sit_down' } }), false);
    assert.equal(isSpeakerSteady('ray', { ray: { ...snap.ray, phase: 'eat', pose: 'sit' } }), true);
    assert.equal(isSpeakerSteady('ghost', snap), false);
  });

  it('on a desktop everyone is on screen; on a phone only the visible slice may speak', () => {
    for (const id of ['lisa', 'june', 'ray']) assert.equal(isSpeakerAvailable(id, snap, desktop, 0, 0), true, id);
    const phone = computeStageLayout(375, 812);
    const visible = ['lisa', 'june', 'ray'].filter((id) => isSpeakerAvailable(id, snap, phone, 0, 0));
    assert.ok(visible.length < 3, 'the phone shows a slice of the room');
    for (const id of ['lisa', 'june', 'ray']) {
      const pt = speakerViewportAnchor(id, snap, phone, 0, 0);
      assert.equal(pt.onScreen, pt.x >= 28 && pt.x <= 375 - 28 && pt.y >= 56 && pt.y <= 812 - 40);
    }
    assert.equal(speakerViewportAnchor('lisa', snap, null).onScreen, false);
  });
});
