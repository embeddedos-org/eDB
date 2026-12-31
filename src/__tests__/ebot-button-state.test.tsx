// The eBot button says whether the sidebar is open.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App';

afterEach(cleanup);

it('switches between collapsed and expanded', () => {
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))));
  const { container } = render(<App />);
  const button = container.querySelector('.topbar-ebot-btn')!;
  expect(button.getAttribute('aria-expanded')).toBe('false');
  fireEvent.click(button);
  expect(button.getAttribute('aria-expanded')).toBe('true');
  expect(screen.getByText('eBot — DB AI')).toBeTruthy();
  vi.unstubAllGlobals();
});
