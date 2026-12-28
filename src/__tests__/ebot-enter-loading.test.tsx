// Enter sends nothing while eBot is answering.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import EBotSidebar from '../components/EBotSidebar';

afterEach(cleanup);

it.each([
  [true, 0],
  [false, 1],
])('loading %s: %s request(s)', (loading, requests) => {
  const generate = vi.fn(() => Promise.resolve(''));
  render(
    <EBotSidebar open connected loading={loading} onClose={() => {}} onGenerateQuery={generate} onExplainQuery={generate} />,
  );
  const field = screen.getByPlaceholderText(/Describe query/);
  fireEvent.change(field, { target: { value: 'one' } });
  fireEvent.keyDown(field, { key: 'Enter' });
  expect(generate).toHaveBeenCalledTimes(requests);
});
