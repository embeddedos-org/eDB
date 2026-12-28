// Every column of the grid has a name, and each row a header.
import { render, screen, cleanup } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import TableView from '../components/TableView';

afterEach(cleanup);

const table = {
  id: 't', name: 'users', columns: [{ name: 'id', type: 'INT' }, { name: 'bio', type: 'TEXT' }],
  rows: [{ id: '1', bio: 'A long description of a person' }, { id: '2', bio: 'short' }],
};

it('names the columns and the rows', () => {
  const nothing = () => {};
  render(<TableView table={table} onInsertRow={nothing} onUpdateRow={nothing} onDeleteRow={nothing} />);
  const names = (role: string) => screen.getAllByRole(role)
    .map((cell) => cell.getAttribute('aria-label') ?? cell.textContent);
  expect(names('columnheader')).toEqual(['Row number', 'id (INT)', 'bio (TEXT)', 'Actions']);
  expect(names('rowheader')).toEqual(['1', '2']);
});
