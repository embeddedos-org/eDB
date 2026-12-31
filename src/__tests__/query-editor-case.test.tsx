// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import QueryEditor from '../components/QueryEditor';

const tables = [{
  id: 't1', name: 'users',
  columns: [{ name: 'id', type: 'INT' }, { name: 'name', type: 'TEXT' }],
  rows: [{ id: '1', name: 'Alice' }, { id: '2', name: 'Bob' }],
}];

afterEach(cleanup);

function run(sql: string) {
  const { container } = render(<QueryEditor tables={tables} />);
  fireEvent.change(screen.getByPlaceholderText('Enter SQL query...'), { target: { value: sql } });
  fireEvent.click(screen.getByText('▶ Run'));
  return container.querySelector('.query-results')!;
}

describe('table names in the demo query editor', () => {
  it.each(['users', 'Users', 'USERS'])('finds the table as %s', (name) => {
    expect(run(`SELECT * FROM ${name}`).textContent).toContain('Alice');
  });
});
