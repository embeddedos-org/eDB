/// <reference types="vite/client" />
// An error status from eBot is not shown as an answer.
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
  [{ ok: false, status: 500, json: async () => ({ error: 'model not loaded' }) }, 'eBot answered with an error (500).'],
  [{ ok: true, status: 200, json: async () => ({ reply: 'Use SELECT' }) }, 'Use SELECT'],
])('%o', async (response, text) => {
  vi.stubGlobal('fetch', async () => response);
  open();
  document.querySelector<HTMLElement>('.esb')!.click();
  await vi.waitFor(() => expect(byId('eR').textContent).toBe(text));
});
