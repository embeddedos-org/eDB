// The sidebar can find an eBot service that starts after the page.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App';

afterEach(cleanup);

it('connects when the service answers the second time', async () => {
  const fetch = vi.fn()
    .mockRejectedValueOnce(new Error('refused'))
    .mockResolvedValueOnce({ ok: true });
  vi.stubGlobal('fetch', fetch);
  render(<App />);
  fireEvent.click(screen.getByText(/^🤖 eBot$/));
  expect(screen.queryByPlaceholderText(/Describe query/)).toBeNull();
  fireEvent.click(await screen.findByText('Try again'));
  expect(await screen.findByPlaceholderText(/Describe query/)).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
  vi.unstubAllGlobals();
});
