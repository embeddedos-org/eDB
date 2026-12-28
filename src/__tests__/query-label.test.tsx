// The SQL text area has an accessible name.
import { render, screen, cleanup } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import QueryEditor from '../components/QueryEditor';

afterEach(cleanup);

it('is found by its role and name', () => {
  render(<QueryEditor tables={[]} />);
  const field = screen.getByRole('textbox', { name: 'SQL query' }) as HTMLTextAreaElement;
  expect(field.value).toBe('SELECT * FROM users;');
});
