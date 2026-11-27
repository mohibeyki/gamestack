import { render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ErrorBoundary } from './errorboundary';

afterEach(() => vi.restoreAllMocks());

it('shows a message and a Reload button when a child throws', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  function Boom(): never { throw new Error('boom'); }
  render(<ErrorBoundary><Boom /></ErrorBoundary>);
  expect(screen.getByRole('alert').textContent).toContain('Something went wrong');
  expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy();
});
