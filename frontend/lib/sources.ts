export interface Source {
  source_system: string;
  enabled: boolean;
  in_daily_batch: boolean;
  manual_sync: boolean;
  require_day_close: boolean;
  expected_delivery_count: number | null;
  delivery_mode: 'end-of-day' | 'trickle';
  poll_interval_minutes: number;
  pulled: boolean;
  configured: boolean | null;
  last_received_at: string | null;
  quarantined: number;
  sync_frequency: 'daily' | 'weekly' | null;
  sync_time: string | null;
  sync_weekday: number | null;
  sync_timezone: string | null;
  store_day_cutoff_time: string | null;
  store_day_cutoff_timezone: string | null;
  schedule: string | null;
  last_scheduled_run_at: string | null;
  last_scheduled_status: string | null;
  last_scheduled_message: string | null;
  next_run_at: string | null;
}
