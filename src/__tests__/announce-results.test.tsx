// Results and answers appear inside a live region that is already there.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import EBotSidebar from '../components/EBotSidebar';
import QueryEditor from '../components/QueryEditor';

afterEach(cleanup);

it('puts a query result in a status region', () => {
  render(<QueryEditor tables={[]} />);
  const region = screen.getByRole('status');
  expect(region.textContent).toBe('');
  fireEvent.click(screen.getByText('▶ Run'));
  expect(region.textContent).toContain('not found');
});

it("puts eBot's answer in a status region", async () => {
  const answer = () => Promise.resolve('SELECT 1');
  render(
    <EBotSidebar open connected loading={false} onClose={() => {}} onGenerateQuery={answer} onExplainQuery={answer} />,
  );
  fireEvent.change(screen.getByPlaceholderText(/Describe query/), { target: { value: 'one' } });
  fireEvent.click(screen.getByText('Generate'));
  expect((await screen.findByText('SELECT 1')).closest('[role="status"]')).not.toBeNull();
});
