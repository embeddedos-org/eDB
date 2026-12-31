/// <reference types="vite/client" />
// browser/edb.html works when the browser blocks storage.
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

it('lists, adds and switches the theme', () => {
  const blocked = () => {
    throw new DOMException('blocked', 'SecurityError');
  };
  vi.stubGlobal('localStorage', { getItem: blocked, setItem: blocked });
  vi.stubGlobal('prompt', () => 'orders');
  open();
  byId('aB').click();
  const titles = [...document.querySelectorAll('.it-t')].map((el) => el.textContent);
  expect(titles).toEqual(['users', 'projects', 'orders']);
  byId('thm').click();
  expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
});
