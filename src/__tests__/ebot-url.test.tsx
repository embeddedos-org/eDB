// VITE_EBOT_URL sets where the UI looks for eBot.
import { render, screen, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';


afterEach(cleanup);

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

it.each([
  ['https://ebot.example/api', 'https://ebot.example/api'],
  ['', 'http://localhost:3001/api/ebot'],
])('with "%s" it asks %s', async (value, base) => {
  vi.resetModules();
  vi.stubEnv('VITE_EBOT_URL', value);
  const fetch = vi.fn(() => Promise.reject(new Error('offline')));
  vi.stubGlobal('fetch', fetch);
  const { default: App } = await import('../App');
  render(<App />);
  expect(fetch).toHaveBeenCalledWith(`${base}/status`);
  expect(screen.getByText(`Cannot connect to eBot server at ${base}.`)).toBeTruthy();
});
