// Query results line up whatever the length of the values.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import QueryEditor from '../components/QueryEditor';

afterEach(cleanup);

it('pads each column to its longest value', () => {
  const table = {
    id: 't', name: 'users', columns: [{ name: 'bio', type: 'TEXT' }, { name: 'id', type: 'INT' }],
    rows: [{ bio: 'A long description of a person', id: '1' }, { bio: 'short', id: '2' }],
  };
  const { container } = render(<QueryEditor tables={[table]} />);
  fireEvent.click(screen.getByText('▶ Run'));
  const lines = container.querySelector('.query-results')!.textContent!.split('\n').slice(0, 4);
  const separators = lines.map((line) => line.search(/[|+]/));
  expect(new Set(separators).size).toBe(1);
  expect(lines[2]).toContain('A long description of a person | 1');
  vi.restoreAllMocks();
});
