import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { ExportDestinations } from '@/components/ExportDestinations';
import { calls, ME, renderAs } from '@/test/utils';

describe('Export destinations', () => {
  it('uses generic labels while preserving configured destination types', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    const target = screen.getByLabelText('Target application');
    expect(target).toHaveDisplayValue('Generic destination');
    expect(screen.getByRole('option', { name: 'Sales audit' })).toHaveValue('SalesAudit');
    expect(screen.getByRole('option', { name: 'Merchandising' })).toHaveValue('RMS');
    expect(screen.queryByRole('option', { name: /Oracle|RMS/ })).toBeNull();
  });

  it('lets IT configure a destination as ReIM', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
      'POST /api/exports/destinations': {},
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    await userEvent.type(screen.getByLabelText('Name'), 'ReIM Production');
    await userEvent.selectOptions(screen.getByLabelText('Kind'), 'file');
    await userEvent.selectOptions(screen.getByLabelText('Target application'), 'ReIM');
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(calls('post', '/api/exports/destinations')).toHaveLength(1));
    expect(calls('post', '/api/exports/destinations')[0][1]).toMatchObject({
      name: 'ReIM Production',
      kind: 'file',
      format: 'json',
      target_application: 'ReIM',
    });
  });

  it('lets IT target a file destination to RMS', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
      'POST /api/exports/destinations': {},
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    await userEvent.type(screen.getByLabelText('Name'), 'RMS Production');
    await userEvent.selectOptions(screen.getByLabelText('Kind'), 'file');
    await userEvent.selectOptions(screen.getByLabelText('Target application'), 'RMS');
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(calls('post', '/api/exports/destinations')).toHaveLength(1));
    expect(calls('post', '/api/exports/destinations')[0][1]).toMatchObject({
      name: 'RMS Production',
      kind: 'file',
      format: 'json',
      target_application: 'RMS',
    });
  });

  it('creates a CSV UAR destination with a selected UAR usage type', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
      'POST /api/exports/destinations': {},
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    await userEvent.type(screen.getByLabelText('Name'), 'UAR credit card clearing');
    await userEvent.selectOptions(screen.getByLabelText('Target application'), 'UAR');
    expect(screen.getByLabelText('Kind')).toHaveValue('file');
    expect(screen.getByLabelText('Format')).toHaveValue('csv');
    expect(screen.getByLabelText('Kind')).toBeDisabled();
    expect(screen.getByLabelText('Format')).toBeDisabled();
    await userEvent.selectOptions(
      screen.getByLabelText('Account reconciliation usage type'),
      'Credit Card'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(calls('post', '/api/exports/destinations')).toHaveLength(1));
    expect(calls('post', '/api/exports/destinations')[0][1]).toMatchObject({
      name: 'UAR credit card clearing',
      kind: 'file',
      format: 'csv',
      target_application: 'UAR',
      uar_usage_type: 'Credit Card',
    });
  });

  it('locks SIM destinations to the Oracle flat-file contract', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
      'POST /api/exports/destinations': {},
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    await userEvent.type(screen.getByLabelText('Name'), 'SIM Production');
    await userEvent.selectOptions(screen.getByLabelText('Target application'), 'SIM');
    expect(screen.getByLabelText('Kind')).toHaveValue('file');
    expect(screen.getByLabelText('Format')).toHaveValue('flat');
    expect(screen.getByLabelText('Kind')).toBeDisabled();
    expect(screen.getByLabelText('Format')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(calls('post', '/api/exports/destinations')).toHaveLength(1));
    expect(calls('post', '/api/exports/destinations')[0][1]).toMatchObject({
      name: 'SIM Production',
      kind: 'file',
      format: 'flat',
      target_application: 'SIM',
    });
  });

  it('locks sales audit destinations to XML file delivery for POSLog', async () => {
    await renderAs(<ExportDestinations />, ME('it', 'it@example.test'), {
      'GET /api/me/preferences': {},
      'GET /api/exports/destinations': [],
      'POST /api/exports/destinations': {},
    });

    await userEvent.click(await screen.findByRole('button', { name: 'Add destination' }));
    await userEvent.type(screen.getByLabelText('Name'), 'Sales audit POSLog');
    await userEvent.selectOptions(screen.getByLabelText('Target application'), 'SalesAudit');
    expect(screen.getByLabelText('Kind')).toHaveValue('file');
    expect(screen.getByLabelText('Format')).toHaveValue('xml');
    expect(screen.getByLabelText('Kind')).toBeDisabled();
    expect(screen.getByLabelText('Format')).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(calls('post', '/api/exports/destinations')).toHaveLength(1));
    expect(calls('post', '/api/exports/destinations')[0][1]).toMatchObject({
      name: 'Sales audit POSLog',
      kind: 'file',
      format: 'xml',
      target_application: 'SalesAudit',
    });
  });
});
