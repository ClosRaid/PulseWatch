export interface UserRead {
  id: string;
  email: string;
  created_at: string;
}

export interface RegisterRequest { email: string; password: string }
export interface LoginRequest { email: string; password: string }
export interface TokenResponse { access_token: string; token_type: 'bearer' }

export interface MonitorRead {
  id: string;
  user_id: string;
  name: string;
  url: string;
  interval_seconds: number;
  timeout_seconds: number;
  expected_status_code: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface MonitorCreateRequest {
  name: string;
  url: string;
  interval_seconds: number;
  timeout_seconds: number;
  expected_status_code: number;
  is_active?: boolean;
}

export interface MonitorCheckRead {
  id: string;
  monitor_id: string;
  status: 'UP' | 'DOWN';
  http_status_code: number | null;
  response_time_ms: number | null;
  error_message: string | null;
  checked_at: string;
}

export interface MonitorChecksPage {
  items: MonitorCheckRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface MonitorStatsRead {
  monitor_id: string;
  total_checks: number;
  up_checks: number;
  down_checks: number;
  uptime_percentage: number;
  average_response_time_ms: number | null;
  last_checked_at: string | null;
  current_status: 'UP' | 'DOWN' | 'UNKNOWN';
}

export interface DashboardRead {
  total_monitors: number;
  up_monitors: number;
  down_monitors: number;
  unknown_monitors: number;
  average_response_time_ms: number | null;
  uptime_percentage: number;
}
