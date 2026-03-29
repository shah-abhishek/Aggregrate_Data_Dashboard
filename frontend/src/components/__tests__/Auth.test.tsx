import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { Auth } from '../Auth';

describe('Auth Component', () => {
    const mockOnLogin = vi.fn();

    beforeEach(() => {
        vi.clearAllMocks();
        global.fetch = vi.fn();
    });

    it('renders login view by default', () => {
        render(<Auth onLogin={mockOnLogin} />);
        expect(screen.getByText('Welcome back')).toBeInTheDocument();
        expect(screen.getByPlaceholderText('you@example.com')).toBeInTheDocument();
        expect(screen.getByPlaceholderText('••••••••')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Sign in/i })).toBeInTheDocument();
    });

    it('switches to register view when "Sign up" is clicked', async () => {
        render(<Auth onLogin={mockOnLogin} />);

        const signUpButton = screen.getByRole('button', { name: /Sign up/i });
        await userEvent.click(signUpButton);

        expect(screen.getByText('Create an account')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Create account/i })).toBeInTheDocument();
        expect(screen.getByPlaceholderText('John Doe')).toBeInTheDocument(); // Name field
    });

    it('submits form with correct credentials', async () => {
        global.fetch = vi.fn().mockResolvedValue({
            ok: true,
            json: async () => ({ access_token: 'fake-token', user: { name: 'admin' } })
        });
        render(<Auth onLogin={mockOnLogin} />);

        // Fill fields
        const emailInput = screen.getByPlaceholderText('you@example.com');
        const passwordInput = screen.getByPlaceholderText('••••••••');
        await userEvent.type(emailInput, 'test@example.com');
        await userEvent.type(passwordInput, 'password123');

        const signInButton = screen.getByRole('button', { name: /Sign in/i });
        await userEvent.click(signInButton);

        expect(global.fetch).toHaveBeenCalledWith(
            expect.stringContaining('/auth/login'),
            expect.objectContaining({
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email: 'test@example.com', password: 'password123' })
            })
        );
        expect(await waitFor(() => mockOnLogin.mock.calls.length > 0)).toBe(true);
    });

    it('switches to forgot password view', async () => {
        render(<Auth onLogin={mockOnLogin} />);

        const forgotPasswordBtn = screen.getByText('Forgot password?');
        await userEvent.click(forgotPasswordBtn);

        expect(screen.getByText('Reset Password')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Send Reset Link/i })).toBeInTheDocument();
    });
});
