// Ctrl+Enter and Meta+Enter run the query; Enter alone does not.
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import QueryEditor from '../components/QueryEditor';

afterEach(cleanup);

const table = { id: 't', name: 'users', columns: [{ name: 'id', type: 'INT' }], rows: [{ id: '1' }] };

it.each([
  [{ ctrlKey: true }, true],
  [{ metaKey: true }, true],
  [{}, false],
])('Enter with %o runs it: %s', (modifier, runs) => {
  const { container } = render(<QueryEditor tables={[table]} />);
  fireEvent.keyDown(container.querySelector('textarea')!, { key: 'Enter', ...modifier });
  expect(screen.queryByText(/1 row\(s\) returned/) !== null).toBe(runs);
});
