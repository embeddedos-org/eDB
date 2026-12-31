// Dropping a table asks first.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App';

afterEach(cleanup);

it.each([
  [false, true],
  [true, false],
])('answer %s keeps the table: %s', (answer, kept) => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))));
  const confirm = vi.fn(() => answer);
  vi.stubGlobal('confirm', confirm);
  render(<App />);
  fireEvent.click(screen.getAllByTitle('Drop table')[0]);
  expect(confirm).toHaveBeenCalledWith('Drop table "users" and its 3 row(s)?');
  expect(screen.queryAllByText('users').length > 0).toBe(kept);
  vi.unstubAllGlobals();
});
