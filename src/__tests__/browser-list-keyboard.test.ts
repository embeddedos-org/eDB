/// <reference types="vite/client" />
// The table list in browser/edb.html works from the keyboard.
import { beforeEach, expect, it, vi } from 'vitest';
import page from '../../browser/edb.html?raw';

const byId = (id: string) => document.getElementById(id)!;

/** Puts the page's body in the document and runs its script. */
function open() {
  const [, body, script] = page.match(/<body>([\s\S]*)<script>([\s\S]*)<\/script>/)!;
  document.body.innerHTML = body;
  new Function(script)();
}

beforeEach(() => {
  vi.unstubAllGlobals();
  // Our own, empty for each test: some Node versions define one that does not work.
  const stored = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
  });
});

it.each(['Enter', ' '])('key "%s" opens the table and keeps the focus on it', (key) => {
  open();
  const entry = document.querySelector<HTMLElement>('.it')!;
  expect([entry.tabIndex, entry.getAttribute('role')]).toEqual([0, 'button']);
  entry.focus();
  entry.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true }));
  expect(byId('det').querySelector('h2')!.textContent).toContain('users');
  expect(document.activeElement!.getAttribute('aria-pressed')).toBe('true');
  expect(document.activeElement!.textContent).toContain('users');
});

it('ignores other keys', () => {
  open();
  document.querySelector('.it')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }));
  expect(byId('det').querySelector('h2')).toBeNull();
});
