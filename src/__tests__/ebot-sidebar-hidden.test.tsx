// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import EBotSidebar from '../components/EBotSidebar';

afterEach(cleanup);

function sidebar(open: boolean) {
  return (
    <EBotSidebar open={open} connected loading={false} onClose={vi.fn()} onGenerateQuery={vi.fn()} onExplainQuery={vi.fn()} />
  );
}

describe('the eBot sidebar', () => {
  it('is inert while closed, and keeps its text', () => {
    const { container, rerender } = render(sidebar(true));
    const root = container.firstElementChild!;
    expect(root.hasAttribute('inert')).toBe(false);
    fireEvent.change(screen.getByLabelText('Describe query or paste SQL'), { target: { value: 'all users' } });

    rerender(sidebar(false));
    expect(root.hasAttribute('inert')).toBe(true);

    rerender(sidebar(true));
    expect(root.hasAttribute('inert')).toBe(false);
    expect(screen.getByDisplayValue('all users')).toBeTruthy();
  });

  it('has a named close button', () => {
    render(sidebar(true));
    expect(screen.getByRole('button', { name: 'Close eBot' })).toBeTruthy();
  });
});
