/// <reference types="vite/client" />
// browser/edb.html does not create a second table of the same name.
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

it.each([
  ['Users', 2, true],
  ['   ', 2, false],
  [' orders ', 3, false],
])('entering "%s" leaves %s tables', (name, tables, warned) => {
  const alert = vi.fn();
  vi.stubGlobal('alert', alert);
  vi.stubGlobal('prompt', () => name);
  open();
  byId('aB').click();
  const titles = [...document.querySelectorAll('.it-t')].map((el) => el.textContent);
  expect(titles).toHaveLength(tables);
  expect(titles.every((title) => title === title!.trim())).toBe(true);
  expect(alert).toHaveBeenCalledTimes(warned ? 1 : 0);
});
