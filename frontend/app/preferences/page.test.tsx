import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import PreferencesPage from '@/app/preferences/page';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';

const setTheme = vi.fn();
vi.mock('@/lib/ThemeContext', () => ({ useTheme: () => ({ setTheme }) }));

const preferences = {
  locale: 'en-US',
  time_zone: 'UTC',
  density: 'comfortable' as const,
  contrast: 'standard' as const,
  motion: 'system' as const,
  theme: 'system' as const,
  updated_at: '2026-11-01T00:00:00Z',
};

describe('My Preferences', () => {
  beforeEach(() => {
    setTheme.mockClear();
    localStorage.clear();
    delete document.documentElement.dataset.density;
    delete document.documentElement.dataset.contrast;
    delete document.documentElement.dataset.motion;
    delete document.documentElement.dataset.timeZone;
  });

  it('loads, localizes, saves and applies regional and accessibility settings', async () => {
    const user = userEvent.setup();
    await renderAs(<PreferencesPage />, ME('finance'), {
      'GET /api/me/preferences': preferences,
      'PUT /api/me/preferences': ({ data }: { data: typeof preferences }) => ({
        ...data,
        updated_at: '2026-11-29T00:00:00Z',
      }),
    });

    const locale = await screen.findByRole('combobox', { name: 'Number and date locale' });
    expect(locale).toHaveValue('en-US');
    expect(screen.getByRole('button', { name: 'Save preferences' })).toBeDisabled();

    await user.selectOptions(locale, 'fr-FR');
    expect(await screen.findByRole('heading', { name: 'Mes préférences' })).toBeInTheDocument();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Format des nombres et des dates' }), 'fr-FR');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Fuseau horaire' }), 'Asia/Kathmandu');
    await user.selectOptions(screen.getByRole('combobox', { name: /Densité de l'information/ }), 'compact');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Contraste' }), 'high');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Animations' }), 'reduce');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Thème' }), 'dark');
    await user.click(screen.getByRole('button', { name: 'Enregistrer les préférences' }));

    await waitFor(() => expect(calls('put', '/api/me/preferences')).toHaveLength(1));
    expect(calls('put', '/api/me/preferences')[0][1]).toEqual({
      locale: 'fr-FR',
      time_zone: 'Asia/Kathmandu',
      density: 'compact',
      contrast: 'high',
      motion: 'reduce',
      theme: 'dark',
      updated_at: '2026-11-01T00:00:00Z',
    });
    expect(await screen.findByText('Préférences enregistrées dans votre compte.')).toBeInTheDocument();
    expect(document.documentElement).toHaveAttribute('lang', 'fr');
    expect(document.documentElement.dataset).toMatchObject({
      density: 'compact',
      contrast: 'high',
      motion: 'reduce',
      timeZone: 'Asia/Kathmandu',
    });
    expect(JSON.parse(localStorage.getItem('nimbus_preferences') ?? '{}')).toMatchObject({
      locale: 'fr-FR',
      time_zone: 'Asia/Kathmandu',
      density: 'compact',
      contrast: 'high',
      motion: 'reduce',
      theme: 'dark',
    });
    expect(setTheme).toHaveBeenLastCalledWith('dark');
  });

  it('shows the API error and keeps the edited state when saving is refused', async () => {
    await renderAs(<PreferencesPage />, ME('finance'), {
      'GET /api/me/preferences': preferences,
      'PUT /api/me/preferences': apiFailure('Preference update is not permitted.'),
    });

    await userEvent.selectOptions(
      await screen.findByRole('combobox', { name: 'Number and date locale' }),
      'en-GB'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save preferences' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Preference update is not permitted.');
    expect(screen.getByRole('combobox', { name: 'Number and date locale' })).toHaveValue('en-GB');
    expect(screen.getByRole('button', { name: 'Save preferences' })).toBeEnabled();
  });
});
