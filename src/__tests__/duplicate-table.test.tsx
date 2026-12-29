// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useDatabase } from '../hooks/useDatabase';

describe('createTable', () => {
  it.each(['users', 'USERS'])('refuses %s, which exists', (name) => {
    const { result } = renderHook(() => useDatabase());
    const before = result.current.tables;
    let created = true;
    act(() => { created = result.current.createTable(name); });
    expect(created).toBe(false);
    expect(result.current.tables).toBe(before);
  });

  it('adds and selects a new table', () => {
    const { result } = renderHook(() => useDatabase());
    let created = false;
    act(() => { created = result.current.createTable('orders'); });
    expect(created).toBe(true);
    expect(result.current.selectedTable?.name).toBe('orders');
  });
});
