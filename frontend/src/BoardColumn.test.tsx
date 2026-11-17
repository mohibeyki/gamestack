import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { DndContext } from '@dnd-kit/core';
import { BoardColumnView, ColumnNameEditor } from './BoardColumn';
import { Card, Column } from './api';

const card: Card = { id: 1, igdb_id: 1, position: 1, notes: '', game: { igdb_id: 1, name: 'A game' }, stores: [], dlc: [] };
const column: Column = { id: 1, name: 'Owned', position: 1, cards: [card] };

function renderColumn(overrides: Partial<React.ComponentProps<typeof BoardColumnView>> = {}) {
  const props = {
    column, cards: [card], filtering: false, canMoveLeft: false, canMoveRight: true,
    onOpen: vi.fn(), onRename: vi.fn().mockResolvedValue(undefined), onDelete: vi.fn(), onMoveColumn: vi.fn(), onAdd: vi.fn(),
    renderCard: (item: Card) => <div key={item.id}>{item.game.name}</div>, ...overrides,
  };
  render(<DndContext><BoardColumnView {...props} /></DndContext>);
  return props;
}

afterEach(cleanup);

describe('Board columns', () => {
  it('keeps totals and deletion rules accurate when search hides every card', () => {
    renderColumn({ cards: [], filtering: true });
    expect(screen.getByLabelText('1 game in Owned').textContent).toBe('1');
    expect(screen.getByText('0 of 1 shown')).toBeTruthy();
    expect(screen.getByText('No matching games')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Options for Owned' }));
    expect((screen.getByRole('button', { name: 'Delete column' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Move left' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Move right' }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('closes the options on Escape or outside click, and preserves move actions', () => {
    const props = renderColumn();
    const toggle = screen.getByRole('button', { name: 'Options for Owned' });
    fireEvent.click(toggle);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(toggle);
    fireEvent.click(toggle);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('group', { name: 'Owned actions' })).toBeNull();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole('button', { name: 'Move right' }));
    expect(props.onMoveColumn).toHaveBeenCalledWith(column, 1);
  });

  it('renames inline instead of opening a browser prompt', async () => {
    const props = renderColumn();
    fireEvent.click(screen.getByRole('button', { name: 'Options for Owned' }));
    fireEvent.click(screen.getByRole('button', { name: 'Rename column' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Column name' }), { target: { value: 'Up next' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(props.onRename).toHaveBeenCalledWith(column, 'Up next'));
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull());
  });

  it('offers an add action and permits deletion only on a truly empty lane', () => {
    const props = renderColumn({ column: { ...column, cards: [] }, cards: [] });
    expect(screen.getByText('Room for a new adventure')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Add game to Owned' }));
    expect(props.onAdd).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: 'Options for Owned' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete column' }));
    expect(props.onDelete).toHaveBeenCalledWith({ ...column, cards: [] });
  });

  it('keeps a failed name edit open with a visible error', async () => {
    render(<ColumnNameEditor onSave={vi.fn().mockRejectedValue(new Error('Could not save'))} onCancel={vi.fn()} />);
    expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByRole('textbox', { name: 'Column name' }), { target: { value: 'New column' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not save');
    expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('New column');
  });
});
