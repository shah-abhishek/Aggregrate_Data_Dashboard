import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi } from 'vitest';
import { BookmarksView } from '../BookmarksView';

const mockBookmarks = [
    {
        id: '1',
        title: 'Revenue Growth',
        category: 'Finance',
        date: '1/1/2026',
        content: 'The revenue grew by 20% compared to last year.',
        conversationId: 'c1'
    },
    {
        id: '2',
        title: 'Customer Feedback',
        category: 'Product',
        date: '1/2/2026',
        content: 'Customers love the new UI.',
        conversationId: 'c2'
    }
];

describe('BookmarksView Component', () => {
    it('renders all bookmarks', () => {
        render(<BookmarksView bookmarks={mockBookmarks} onSelectBookmark={vi.fn()} />);

        expect(screen.getByText('Bookmarks')).toBeInTheDocument();
        expect(screen.getByText('Revenue Growth')).toBeInTheDocument();
        expect(screen.getByText('The revenue grew by 20% compared to last year.')).toBeInTheDocument();

        expect(screen.getByText('Customer Feedback')).toBeInTheDocument();
        expect(screen.getByText('Customers love the new UI.')).toBeInTheDocument();
    });

    it('renders categories dynamically', () => {
        render(<BookmarksView bookmarks={mockBookmarks} onSelectBookmark={vi.fn()} />);

        // The component includes an 'All' category by default and unique categories from bookmarks
        expect(screen.getByRole('button', { name: 'All' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Finance' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Product' })).toBeInTheDocument();
    });

    it('calls onSelectBookmark when "View Chat" is clicked', async () => {
        const mockOnSelect = vi.fn();
        render(<BookmarksView bookmarks={mockBookmarks} onSelectBookmark={mockOnSelect} />);

        const viewChatButtons = screen.getAllByText('View Chat');
        await userEvent.click(viewChatButtons[0]);

        // The first bookmark has conversationId 'c1'
        expect(mockOnSelect).toHaveBeenCalledWith('c1');
    });
});
