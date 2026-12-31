/// <reference types="vite/client" />
// Every control in browser/edb.html without readable text has a name.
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

it('names the icon buttons and the fields', () => {
  open();
  byId('il').querySelector<HTMLElement>('.it')!.click();
  const unnamed = [...document.querySelectorAll('button, input, textarea')]
    .filter((el) => !el.getAttribute('aria-label') && !/[a-z]/i.test(el.textContent!));
  expect(unnamed.map((el) => el.outerHTML)).toEqual([]);
});
