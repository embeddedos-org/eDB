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

describe('the demo query editor', () => {
  it.each([
    'SELECT name FROM users',
    'SELECT * FROM users WHERE id = 1',
    'SELECT * FROM users LIMIT 1;',
    'SELECT * FROM users; DROP TABLE users',
    'SELECT 1',
  ])('refuses %s, which it cannot run', (sql) => {
    const results = run(sql);
    expect(results.className).toContain('error');
    expect(results.textContent).toContain('Only SELECT * FROM <table>');
    expect(results.textContent).not.toContain('Alice');
  });

  it.each(['SELECT * FROM users;', '  select *\n from users  '])('runs %j', (sql) => {
    expect(run(sql).textContent).toContain('2 row(s) returned.');
  });

  it('names a table that does not exist', () => {
    expect(run('SELECT * FROM nosuch').textContent).toBe('Error: Table "nosuch" not found.');
  });
});
