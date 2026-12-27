// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import EBotSidebar from '../components/EBotSidebar';
import { useEBot } from '../hooks/useEBot';

type Answer = () => Promise<Response>;

const answer = (status: number, body: string): Answer => () =>
  Promise.resolve(new Response(body, { status }));

let chat: Answer;
let root: Root;
let page: HTMLElement;

function Sidebar() {
  const ebot = useEBot();
  return (
    <EBotSidebar
      open
      connected={ebot.connected}
      loading={ebot.loading}
      onClose={() => {}}
      onGenerateQuery={ebot.generateQuery}
      onExplainQuery={ebot.explainQuery}
    />
  );
}

/** Let the request and the updates that follow it finish. */
const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

async function generate(text: string) {
  const input = page.querySelector('input')!;
  await act(async () => {
    // React tracks the value it set, so go through the native setter.
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => { page.querySelector<HTMLButtonElement>('.ebot-action-btn')!.click(); });
  await settle();
}

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('fetch', (url: string) => (url.endsWith('/status') ? answer(200, '{}')() : chat()));
  page = document.createElement('div');
  root = createRoot(page);
  await act(async () => { root.render(<Sidebar />); });
  await settle();
  expect(page.textContent).toContain('Query Assistant');
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  vi.unstubAllGlobals();
});

describe('eBot sidebar after a failed request', () => {
  it.each([429, 500])('shows the error and stays usable when the server answers %i', async (status) => {
    chat = answer(status, '{"error":"no"}');
    await generate('all users');
    expect(page.textContent).not.toContain('eBot Offline');
    expect(page.textContent).toContain(`eBot error (${status})`);

    chat = answer(200, '{"text":"SELECT * FROM users;"}');
    await generate('all users');
    expect(page.querySelector('.ebot-response-body')?.textContent).toBe('SELECT * FROM users;');
  });

  it('shows an error and stays usable when the answer is not JSON', async () => {
    chat = answer(200, '<html>');
    await generate('all users');
    expect(page.textContent).not.toContain('eBot Offline');
    expect(page.querySelector('.ebot-response-body')?.textContent).toMatch(/^❌/);
  });

  it('still says eBot is offline when the server cannot be reached', async () => {
    chat = () => Promise.reject(new TypeError('Failed to fetch'));
    await generate('all users');
    expect(page.textContent).toContain('eBot Offline');
  });
});
