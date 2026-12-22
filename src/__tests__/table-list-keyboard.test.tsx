// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import TableList from '../components/TableList';

const tables = ['users', 'projects'].map((name) => ({ id: name, name, columns: [], rows: [] }));

afterEach(cleanup);

function show() {
  const onSelect = vi.fn();
  const onDrop = vi.fn();
  render(
    <TableList tables={tables} selectedTableId="users" onSelect={onSelect} onCreate={vi.fn()} onDrop={onDrop} />,
  );
  return { onSelect, onDrop };
}

describe('the table list', () => {
  it('has a button for each table, which selects it once', () => {
    const { onSelect } = show();
    const button = screen.getByRole('button', { name: 'projects' });
    button.focus();
    expect(document.activeElement).toBe(button);
    // A browser turns Enter and Space on a focused button into a click.
    fireEvent.click(button);
    expect(onSelect.mock.calls).toEqual([['projects']]);
  });

  it('says which table is selected', () => {
    show();
    expect(screen.getByRole('button', { name: 'users' }).getAttribute('aria-current')).toBe('true');
    expect(screen.getByRole('button', { name: 'projects' }).getAttribute('aria-current')).toBeNull();
  });

  it('names the table a drop button drops, and does not select it', () => {
    const { onSelect, onDrop } = show();
    fireEvent.click(screen.getByRole('button', { name: 'Drop table projects' }));
    expect(onDrop.mock.calls).toEqual([['projects']]);
    expect(onSelect).not.toHaveBeenCalled();
  });
});
