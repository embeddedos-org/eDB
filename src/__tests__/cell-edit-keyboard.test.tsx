// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import TableView from '../components/TableView';

afterEach(cleanup);

function table(id: string, names: string[]) {
  return { id, name: id, columns: [{ name: 'name', type: 'TEXT' }], rows: names.map((name) => ({ name })) };
}

function show() {
  const onUpdateRow = vi.fn();
  render(
    <TableView table={table('users', ['Alice', 'Bob'])} onInsertRow={vi.fn()} onUpdateRow={onUpdateRow} onDeleteRow={vi.fn()} />,
  );
  return onUpdateRow;
}

describe('editing a cell from the keyboard', () => {
  it.each(['Enter', 'F2'])('%s opens the focused cell, and Enter saves', (key) => {
    const onUpdateRow = show();
    const cell = screen.getByText('Bob');
    cell.focus();
    expect(document.activeElement).toBe(cell);
    fireEvent.keyDown(cell, { key });
    const field = screen.getByRole('textbox', { name: 'name, row 2' });
    fireEvent.change(field, { target: { value: 'Bobby' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(onUpdateRow.mock.calls).toEqual([['users', 1, 'name', 'Bobby']]);
    expect(screen.queryByRole('textbox')).toBeNull();
  });

  it('other keys do not open it', () => {
    show();
    fireEvent.keyDown(screen.getByText('Bob'), { key: 'a' });
    expect(screen.queryByRole('textbox')).toBeNull();
  });

  it('names the row a delete button deletes', () => {
    show();
    expect(screen.getByRole('button', { name: 'Delete row 2' })).toBeTruthy();
  });
});
