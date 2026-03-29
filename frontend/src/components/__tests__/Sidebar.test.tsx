import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi } from 'vitest';
import { Sidebar } from '../Sidebar';

const mockHistory = [
    { id: '1', title: 'Test Conversation 1', date: '1/1/2026' },
    { id: '2', title: 'Test Conversation 2', date: '1/2/2026' }
];

const mockBookmarks = [
    { id: '10', title: 'Important insight', category: 'Strategy' },
    { id: '11', title: 'Q1 Data Point', category: 'Finance' }
];

describe('Sidebar Component', () => {
    const defaultProps = {
        isCollapsed: false,
        onToggle: vi.fn(),
        onSelectHistory: vi.fn(),
        onSelectBookmark: vi.fn(),
        onLogout: vi.fn(),
        history: mockHistory,
        bookmarks: mockBookmarks
    };

    it('renders history and bookmark items when expanded', () => {
        render(<Sidebar {...defaultProps} />);

        expect(screen.getByText('Activity')).toBeInTheDocument();
        expect(screen.getByText('Test Conversation 1')).toBeInTheDocument();
        expect(screen.getByText('Test Conversation 2')).toBeInTheDocument();

        expect(screen.getByText('Important insight')).toBeInTheDocument();
        expect(screen.getByText('Strategy')).toBeInTheDocument();
        expect(screen.getByText('Q1 Data Point')).toBeInTheDocument();
    });

    it('calls onSelectHistory when a history item is clicked', async () => {
        render(<Sidebar {...defaultProps} />);

        const historyItem = screen.getByText('Test Conversation 1');
        await userEvent.click(historyItem);

        expect(defaultProps.onSelectHistory).toHaveBeenCalledWith('1');
    });

    it('calls onSelectBookmark when a bookmark item is clicked', async () => {
        render(<Sidebar {...defaultProps} />);

        const bookmarkItem = screen.getByText('Important insight');
        await userEvent.click(bookmarkItem);

        expect(defaultProps.onSelectBookmark).toHaveBeenCalledWith('10');
    });

    it('calls onLogout when logout button is clicked', async () => {
        render(<Sidebar {...defaultProps} />);

        const logoutBtn = screen.getByText('Log out');
        await userEvent.click(logoutBtn);

        expect(defaultProps.onLogout).toHaveBeenCalled();
    });
});
