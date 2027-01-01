export const DEFAULT_CONFIG = {
  min_price: 10.0,
  min_market_cap: 1000000000.0,
  min_volume: 1000000.0,
  min_rvol: 1.30,
  max_rvol: 20.00,
  max_candidates_per_lane: 5,
  max_cloud_results: 1000,
  max_buying_power: 100000.0,
  agent_orders_per_page: 10,
  scan_interval_seconds: 300,
  entry_start: '09:45:00',
  entry_cutoff: '14:45:00',
  trading_enabled: true,
  mode_exit_enforcement_enabled: false,
  allow_scale_in: true,
  retention_enabled: false,
  deliberations_retention_days: 14,
  cycles_retention_days: 30,
  keep_order_linked_deliberations: true,
  prune_backup_files: false,
  telegram_configured: false,
  telegram_token_masked: '',
  telegram_chat_id: '',
  telegram_enabled: false,
  telegram_notify_entry: true,
  telegram_notify_exit: true,
};

export const SCREENER_FIELDS = [
  'min_price',
  'min_market_cap',
  'min_volume',
  'min_rvol',
  'max_rvol',
  'max_candidates_per_lane',
  'max_cloud_results',
  'scan_interval_seconds',
];

export const ENTRY_WINDOW_FIELDS = ['entry_start', 'entry_cutoff'];

export const CAPITAL_FIELDS = ['max_buying_power', ...ENTRY_WINDOW_FIELDS];

export const DISPLAY_FIELDS = ['agent_orders_per_page'];

export const RETENTION_FIELDS = [
  'retention_enabled',
  'deliberations_retention_days',
  'cycles_retention_days',
  'keep_order_linked_deliberations',
  'prune_backup_files',
];

export const CARD_TITLE_SX = {
  fontSize: { xs: '16px', sm: '18px' },
  fontWeight: 600,
  lineHeight: 1.3,
};

export const SUBHEADER_SX = {
  fontSize: '13px',
  fontWeight: 600,
};

export const HELPER_LABEL_SX = {
  fontSize: '13px',
};

export const ACTION_BUTTON_SX = {
  height: '44px',
  minHeight: '44px',
  px: 2.5,
  py: 0,
  fontSize: '14px',
  fontWeight: 600,
  whiteSpace: 'nowrap',
  borderRadius: 2,
  textTransform: 'none',
};

export const PRESET_GROUP_SX = {
  display: 'flex',
  alignItems: 'center',
  gap: '8px',
  flexWrap: 'wrap',
};

export const PRESET_CHIP_SX = {
  height: '38px',
  fontSize: '13px',
  fontWeight: 600,
  borderRadius: 2,
  '& .MuiChip-label': { px: 1.5 },
};

export const FIELD_LABELS = {
  min_price: 'Min Price',
  min_market_cap: 'Min Market Cap',
  min_volume: 'ADV20 Volume',
  min_rvol: 'Min RVOL',
  max_rvol: 'Max RVOL',
  max_candidates_per_lane: 'Candidates/Lane',
  max_cloud_results: 'Cloud Scan Cap',
  scan_interval_seconds: 'Scan Interval',
  entry_start: 'Entry Start (NY)',
  entry_cutoff: 'Entry Cutoff (NY)',
  max_buying_power: 'Capital Ceiling',
  trading_enabled: 'Master Trading',
  trading_mode: 'Trading Mode',
  mode_exit_enforcement_enabled: 'Mode Exit Enforcement',
  allow_scale_in: 'Allow Scale-In',
  agent_orders_per_page: 'Orders/Page',
  retention_enabled: 'Scheduled Cleanup',
  deliberations_retention_days: 'Deliberations Retention',
  cycles_retention_days: 'Cycles Retention',
  keep_order_linked_deliberations: 'Keep Order-Linked Logs',
  prune_backup_files: 'Prune Backups',
  finnhub_api_key: 'Finnhub API Key',
  finnhub_configured: 'Finnhub API Key',
  telegram_bot_token: 'Telegram Bot Token',
  telegram_configured: 'Telegram Bot Token',
  telegram_chat_id: 'Telegram Chat ID',
  telegram_enabled: 'Telegram Alerts',
  telegram_notify_entry: 'Telegram Entry Alerts',
  telegram_notify_exit: 'Telegram Exit Alerts',
};

export function normalizeEntryTimeNy(value) {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  const match = trimmed.match(/^(\d{2}):(\d{2})(?::(\d{2}))?$/);
  if (!match) return null;
  const hh = Number(match[1]);
  const mm = Number(match[2]);
  const ss = Number(match[3] || '0');
  if (hh > 23 || mm > 59 || ss > 59) return null;
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
}

export function validateField(field, value) {
  if (value === '' || value === null || value === undefined || (typeof value === 'string' && value.trim() === '')) {
    return 'Value cannot be empty.';
  }
  if (field === 'entry_start' || field === 'entry_cutoff') {
    const normalized = normalizeEntryTimeNy(String(value));
    if (!normalized) {
      return 'Time must be in HH:MM or HH:MM:SS format (24-hour NY time).';
    }
    if (normalized < '09:30:00' || normalized > '15:50:00') {
      return 'Time must be between 09:30:00 and 15:50:00 NY.';
    }
    return null;
  }
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return 'Value must be a valid number';
  }

  if (field === 'min_price') {
    if (num < 1.0) return 'Minimum price cannot be less than $1.00 (Safety Limit).';
    if (num > 10000.0) return 'Minimum price cannot exceed $10,000.00.';
  }

  if (field === 'min_market_cap') {
    if (num < 10000000.0) return 'Minimum market cap cannot be less than $10,000,000 ($10M).';
    if (num > 10000000000000.0) return 'Minimum market cap cannot exceed $10,000,000,000,000 ($10T).';
  }

  if (field === 'min_volume') {
    if (num < 50000.0) return 'Minimum ADV20 volume cannot be less than 50,000 shares.';
    if (num > 1000000000.0) return 'Minimum ADV20 volume cannot exceed 1,000,000,000 shares.';
  }

  if (field === 'min_rvol') {
    if (num < 0.0 || num > 50.0) return 'Minimum RVOL must be between 0.0 and 50.0.';
  }

  if (field === 'max_rvol') {
    if (num < 0.1 || num > 100.0) return 'Maximum RVOL must be between 0.1 and 100.0.';
  }

  if (field === 'max_candidates_per_lane') {
    if (!Number.isInteger(num)) return 'Candidates per lane must be an integer.';
    if (num < 1 || num > 20) return 'Candidates per lane must be between 1 and 20 stocks (Moomoo OpenAPI Quota Limit).';
  }

  if (field === 'max_cloud_results') {
    if (!Number.isInteger(num)) return 'Cloud scan cap must be an integer.';
    if (num < 100 || num > 10000) return 'Cloud scan cap must be between 100 and 10,000 stocks.';
  }

  if (field === 'scan_interval_seconds') {
    if (!Number.isInteger(num)) return 'Pipeline scan interval must be an integer.';
    if (num < 60 || num > 3600) return 'Pipeline scan interval must be between 60 and 3600 seconds.';
  }

  if (field === 'max_buying_power') {
    if (num < 50.0) return 'Maximum buying power cannot be less than $50.00.';
    if (num > 100000000.0) return 'Maximum buying power cannot exceed $100,000,000.00 ($100M).';
  }

  if (field === 'deliberations_retention_days') {
    if (!Number.isInteger(num) || num < 1 || num > 365) {
      return 'Deliberations retention days must be an integer between 1 and 365.';
    }
  }

  if (field === 'cycles_retention_days') {
    if (!Number.isInteger(num) || num < 1 || num > 365) {
      return 'Cycles retention days must be an integer between 1 and 365.';
    }
  }

  return null;
}

export function formatCurrency(val) {
  if (val === null || val === undefined || val === '' || !Number.isFinite(Number(val))) return 'N/A';
  const num = Number(val);
  if (num >= 1000000000000) return `$${(num / 1000000000000).toFixed(2)}T`;
  if (num >= 1000000000) return `$${(num / 1000000000).toFixed(2)}B`;
  if (num >= 1000000) return `$${(num / 1000000).toFixed(2)}M`;
  if (num >= 1000) return `$${num.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
  return `$${num.toFixed(2)}`;
}

export function formatCompactNumber(val) {
  if (val === null || val === undefined || val === '' || !Number.isFinite(Number(val))) return 'N/A';
  const num = Number(val);
  if (num >= 1000000000) return `${(num / 1000000000).toFixed(2)}B`;
  if (num >= 1000000) return `${(num / 1000000).toFixed(num % 1000000 === 0 ? 1 : 2)}M`;
  if (num >= 1000) return `${(num / 1000).toFixed(num % 1000 === 0 ? 0 : 1)}K`;
  return num.toLocaleString('en-US');
}

export function formatTimestamp(ts) {
  if (!ts) return 'N/A';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return String(ts);
  try {
    return date.toLocaleString('en-US', {
      timeZone: 'Asia/Kuala_Lumpur',
      dateStyle: 'medium',
      timeStyle: 'medium',
    });
  } catch (e) {
    return String(ts);
  }
}

export function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  return `${(n / Math.pow(1024, idx)).toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
}

export function formatFieldValue(key, val) {
  if (val === undefined || val === null || val === '') return '—';
  if (typeof val === 'boolean') return val ? 'ON' : 'OFF';
  if (key === 'min_price') {
    const n = Number(val);
    return Number.isFinite(n) ? `$${n.toFixed(2)}` : String(val);
  }
  if (key === 'min_market_cap' || key === 'max_buying_power') {
    return formatCurrency(val);
  }
  if (key === 'min_volume' || key === 'max_cloud_results') {
    const n = Number(val);
    return Number.isFinite(n) ? n.toLocaleString('en-US') : String(val);
  }
  if (key === 'entry_start' || key === 'entry_cutoff') {
    return normalizeEntryTimeNy(String(val)) || String(val);
  }
  if (key === 'scan_interval_seconds') {
    return `${val}s`;
  }
  if (key === 'deliberations_retention_days' || key === 'cycles_retention_days') {
    return `${val}d`;
  }
  if (key === 'finnhub_api_key' || key === 'telegram_bot_token') {
    return val ? 'updated' : 'cleared';
  }
  if (key === 'telegram_enabled' || key === 'telegram_notify_entry' || key === 'telegram_notify_exit') {
    return Number(val) !== 0 && val !== false ? 'ON' : 'OFF';
  }
  return String(val);
}

function normalizeForCompare(val) {
  if (typeof val === 'boolean') return val;
  if (val === '' || val === null || val === undefined) return '';
  if (typeof val === 'string') {
    const normalizedTime = normalizeEntryTimeNy(val);
    if (normalizedTime !== null) return normalizedTime;
  }
  const n = Number(val);
  if (Number.isFinite(n)) return n;
  return String(val);
}

export function computeConfigDiff(originalConfig, currentConfig, fields) {
  const diffs = [];
  if (!originalConfig || !currentConfig || !Array.isArray(fields)) return diffs;

  for (const field of fields) {
    const before = originalConfig[field];
    const after = currentConfig[field];
    if (normalizeForCompare(before) !== normalizeForCompare(after)) {
      diffs.push({
        field,
        label: FIELD_LABELS[field] || field,
        from: formatFieldValue(field, before),
        to: formatFieldValue(field, after),
      });
    }
  }
  return diffs;
}

function safeParseJson(raw) {
  if (!raw) return null;
  if (typeof raw === 'object') return raw;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (e) {
    return null;
  }
}

export function formatAuditDiff(oldValuesRaw, newValuesRaw) {
  const oldObj = safeParseJson(oldValuesRaw) || {};
  const newObj = safeParseJson(newValuesRaw);
  if (!newObj) return [];

  const items = [];
  for (const key of Object.keys(newObj)) {
    if (key === 'updated_at' || key === 'updated_by') continue;
    const hasOld = Object.prototype.hasOwnProperty.call(oldObj, key);
    const oldVal = hasOld ? oldObj[key] : undefined;
    const newVal = newObj[key];

    if (hasOld && normalizeForCompare(oldVal) === normalizeForCompare(newVal)) {
      continue;
    }

    const label = FIELD_LABELS[key] || key;
    const toText = formatFieldValue(key, newVal);
    if (hasOld && oldVal !== undefined && oldVal !== null && key !== 'finnhub_api_key' && key !== 'telegram_bot_token') {
      items.push({
        field: key,
        label,
        from: formatFieldValue(key, oldVal),
        to: toText,
        text: `${label}: ${formatFieldValue(key, oldVal)} → ${toText}`,
      });
    } else {
      items.push({
        field: key,
        label,
        from: null,
        to: toText,
        text: `${label}: ${toText}`,
      });
    }
  }
  return items;
}

export function getAuditCategory(log) {
  const newObj = safeParseJson(log?.new_values);
  if (!newObj) return 'other';
  const keys = Object.keys(newObj).filter((k) => k !== 'updated_at' && k !== 'updated_by');
  if (keys.some((k) => k === 'finnhub_api_key' || k === 'finnhub_configured' || k.startsWith('telegram_'))) return 'api';
  if (keys.some((k) => RETENTION_FIELDS.includes(k))) return 'retention';
  if (keys.some((k) => ['max_buying_power', 'trading_enabled', 'trading_mode', 'mode_exit_enforcement_enabled', 'allow_scale_in', 'entry_start', 'entry_cutoff'].includes(k))) return 'risk';
  if (keys.some((k) => SCREENER_FIELDS.includes(k))) return 'screener';
  if (keys.some((k) => DISPLAY_FIELDS.includes(k))) return 'display';
  return 'other';
}
