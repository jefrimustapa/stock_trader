import React, { useState, useEffect, useCallback } from 'react';
import {
  Box,
  Typography,
  Grid,
  TextField,
  Button,
  Chip,
  Alert,
  CircularProgress,
  Divider,
  InputAdornment,
  Card,
  CardContent,
  Tabs,
  Tab,
  Paper,
  Switch,
  FormControlLabel,
  IconButton,
  Select,
  MenuItem,
  FormControl,
  Tooltip,
} from '@mui/material';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import SettingsIcon from '@mui/icons-material/Settings';
import SaveIcon from '@mui/icons-material/Save';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import SecurityIcon from '@mui/icons-material/Security';
import HistoryIcon from '@mui/icons-material/History';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import TuneIcon from '@mui/icons-material/Tune';
import AttachMoneyIcon from '@mui/icons-material/AttachMoney';
import AccountBalanceIcon from '@mui/icons-material/AccountBalance';
import BarChartIcon from '@mui/icons-material/BarChart';
import SpeedIcon from '@mui/icons-material/Speed';
import LayersIcon from '@mui/icons-material/Layers';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import ShieldIcon from '@mui/icons-material/Shield';
import PsychologyIcon from '@mui/icons-material/Psychology';
import GavelIcon from '@mui/icons-material/Gavel';
import SyncIcon from '@mui/icons-material/Sync';
import ViewListIcon from '@mui/icons-material/ViewList';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import { OpendControlPanel } from '../components/OpendControlPanel';
import { formatIntervalLabel } from '../utils/timeFormat';

const DEFAULT_CONFIG = {
  min_price: 5.0,
  min_market_cap: 1000000000.0,
  min_volume: 1000000.0,
  min_rvol: 0.50,
  max_rvol: 30.00,
  max_candidates_per_lane: 10,
  max_cloud_results: 10000,
  max_buying_power: 100000.0,
  agent_orders_per_page: 10,
  scan_interval_seconds: 300,
  trading_enabled: true,
  mode_exit_enforcement_enabled: false,
};

// Standardized typography, button, chip, and action bar styles (HOM-709)
const CARD_TITLE_SX = {
  fontSize: { xs: '16px', sm: '18px' },
  fontWeight: 600,
  lineHeight: 1.3,
};

const SUBHEADER_SX = {
  fontSize: '13px',
  fontWeight: 600,
};

const HELPER_LABEL_SX = {
  fontSize: '13px',
};

const ACTION_BUTTON_SX = {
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

const PRESET_GROUP_SX = {
  display: 'flex',
  alignItems: 'center',
  gap: '8px',
  flexWrap: 'wrap',
};

const PRESET_CHIP_SX = {
  height: '38px',
  fontSize: '13px',
  fontWeight: 600,
  borderRadius: 2,
  '& .MuiChip-label': { px: 1.5 },
};

export function SettingsPage({
  statusData,
  screenerConfig,
  onRefresh,
  initialTab,
  onToggleTradingMode,
  isTogglingTradingMode = false,
}) {
  const getInitialTab = () => {
    if (typeof initialTab === 'number') return initialTab;
    if (typeof window !== 'undefined') {
      const hash = window.location.hash || '';
      if (hash.includes('tab=display') || hash.includes('tab=pagination') || hash.includes('tab=agent')) return 3;
      if (hash.includes('tab=opend') || hash.includes('opend')) return 2;
      if (hash.includes('tab=capital') || hash.includes('tab=risk') || hash.includes('tab=modal') || hash.includes('capital') || hash.includes('risk')) return 1;
    }
    return 0;
  };

  const [activeTab, setActiveTab] = useState(getInitialTab);
  const [showSubtitle, setShowSubtitle] = useState(false);

  useEffect(() => {
    const checkHashTab = () => {
      if (typeof window !== 'undefined') {
        const hash = window.location.hash || '';
        if (hash.includes('tab=display') || hash.includes('tab=pagination') || hash.includes('tab=agent')) {
          setActiveTab(3);
        } else if (hash.includes('tab=opend') || hash.includes('opend')) {
          setActiveTab(2);
        } else if (hash.includes('tab=capital') || hash.includes('tab=risk') || hash.includes('tab=modal') || hash.includes('capital') || hash.includes('risk')) {
          setActiveTab(1);
        } else if (hash.includes('settings')) {
          setActiveTab(0);
        }
      }
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', checkHashTab);
      return () => window.removeEventListener('hashchange', checkHashTab);
    }
  }, []);

  const handleTabChange = (event, newValue) => {
    setActiveTab(newValue);
    if (typeof window !== 'undefined') {
      if (newValue === 3) {
        window.location.hash = '#/settings?tab=display';
      } else if (newValue === 2) {
        window.location.hash = '#/settings?tab=opend';
      } else if (newValue === 1) {
        window.location.hash = '#/settings?tab=capital';
      } else {
        window.location.hash = '#/settings?tab=screener';
      }
    }
  };

  const [config, setConfig] = useState(DEFAULT_CONFIG);
  const [originalConfig, setOriginalConfig] = useState(DEFAULT_CONFIG);
  const [limits, setLimits] = useState(null);
  const [updatedAt, setUpdatedAt] = useState(null);
  const [updatedBy, setUpdatedBy] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [togglingTrading, setTogglingTrading] = useState(false);
  const [togglingModeExit, setTogglingModeExit] = useState(false);
  const [togglingScaleIn, setTogglingScaleIn] = useState(false);
  const [retentionStatus, setRetentionStatus] = useState(null);
  const [retentionLoading, setRetentionLoading] = useState(false);
  const [retentionSaving, setRetentionSaving] = useState(false);
  const [retentionRunning, setRetentionRunning] = useState(false);
  const [retentionPreview, setRetentionPreview] = useState(null);
  const [retentionResult, setRetentionResult] = useState(null);
  const [tradingEnabled, setTradingEnabled] = useState(true);
  const [successMsg, setSuccessMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [finnhubKeyInput, setFinnhubKeyInput] = useState('');
  const [finnhubSaving, setFinnhubSaving] = useState(false);

  const handleSaveFinnhubKey = async () => {
    setFinnhubSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ finnhub_api_key: finnhubKeyInput.trim() }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data?.error || 'Failed to save Finnhub API key');
      } else {
        setConfig((prev) => ({ ...prev, ...data.config }));
        setFinnhubKeyInput('');
        setSuccessMsg('Finnhub API key saved.');
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to save Finnhub API key');
    } finally {
      setFinnhubSaving(false);
    }
  };

  const handleClearFinnhubKey = async () => {
    setFinnhubSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ finnhub_api_key: '' }),
      });
      const data = await res.json();
      if (!res.ok) {
        setErrorMsg(data?.error || 'Failed to clear Finnhub API key');
      } else {
        setConfig((prev) => ({ ...prev, ...data.config }));
        setFinnhubKeyInput('');
        setSuccessMsg('Finnhub API key cleared.');
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to clear Finnhub API key');
    } finally {
      setFinnhubSaving(false);
    }
  };

  const renderFinnhubApiKeyCard = () => (
    <Card id="card-finnhub-api-key" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
      <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
          <Typography variant="h6" sx={CARD_TITLE_SX}>
            Finnhub News API Key
          </Typography>
          <Chip
            size="small"
            data-testid="finnhub-status-chip"
            color={config.finnhub_configured ? 'success' : 'default'}
            variant="outlined"
            label={config.finnhub_configured ? `Configured (${config.finnhub_key_masked || '••••'})` : 'Not configured'}
          />
        </Box>

        <TextField
          id="inputFinnhubApiKey"
          name="finnhub_api_key"
          type="password"
          fullWidth
          size="small"
          placeholder={config.finnhub_configured ? 'Enter a new key to replace existing...' : 'Enter Finnhub API key...'}
          value={finnhubKeyInput}
          onChange={(e) => setFinnhubKeyInput(e.target.value)}
          inputProps={{ 'data-testid': 'finnhub-api-key-input', autoComplete: 'off' }}
          helperText={
            <span>
              Used by Bridge news search &amp; L1 Nawwar. Get a free key at{' '}
              <a href="https://finnhub.io/register" target="_blank" rel="noopener noreferrer" style={{ color: 'inherit', textDecoration: 'underline' }}>
                finnhub.io/register
              </a>.
            </span>
          }
          FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
        />

        <Box sx={{ display: 'flex', gap: 1.25, mt: 1.5, flexWrap: 'wrap' }}>
          <Button
            size="small"
            variant="contained"
            disabled={finnhubSaving || !finnhubKeyInput.trim()}
            data-testid="finnhub-save-button"
            onClick={handleSaveFinnhubKey}
          >
            {finnhubSaving ? 'Saving...' : 'Save Key'}
          </Button>
          <Button
            size="small"
            variant="outlined"
            color="error"
            disabled={finnhubSaving || !config.finnhub_configured}
            data-testid="finnhub-clear-button"
            onClick={handleClearFinnhubKey}
          >
            Clear Key
          </Button>
        </Box>
      </CardContent>
    </Card>
  );

  // Field validation errors
  const [errors, setErrors] = useState({});

  const fetchConfig = useCallback(async () => {
    try {
      setLoading(true);
      setErrorMsg('');
      const [cfgRes, auditRes] = await Promise.all([
        apiFetch('/api/screener/config'),
        apiFetch('/api/screener/config/audit'),
      ]);

      if (cfgRes.ok) {
        const data = await cfgRes.json();
        if (data.config) {
          setConfig(data.config);
          setOriginalConfig(data.config);
          setTradingEnabled(data.config.trading_enabled !== false);
          setLimits(data.limits);
          setUpdatedAt(data.updated_at);
          setUpdatedBy(data.updated_by);
        }
      } else {
        const errData = await cfgRes.json().catch(() => ({}));
        setErrorMsg(errData.error || 'Failed to load screener configuration.');
      }

      if (auditRes.ok) {
        const aData = await auditRes.json();
        setAuditLogs(aData.audit || []);
      }
    } catch (err) {
      console.error('[SettingsPage] Error fetching config:', err);
      setErrorMsg('Network error while loading screener settings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchConfig();
  }, [fetchConfig]);

  const validateField = (field, value) => {
    if (value === '' || value === null || value === undefined || (typeof value === 'string' && value.trim() === '')) {
      return 'Value cannot be empty.';
    }
    const num = Number(value);
    if (!Number.isFinite(num)) {
      return 'Value must be a valid number';
    }

    if (field === 'min_price') {
      if (num < 1.0) {
        return 'Minimum price cannot be less than $1.00 (Safety Limit).';
      }
      if (num > 10000.0) {
        return 'Minimum price cannot exceed $10,000.00.';
      }
    }

    if (field === 'min_market_cap') {
      if (num < 10000000.0) {
        return 'Minimum market cap cannot be less than $10,000,000 ($10M).';
      }
      if (num > 10000000000000.0) {
        return 'Minimum market cap cannot exceed $10,000,000,000,000 ($10T).';
      }
    }

    if (field === 'min_volume') {
      if (num < 50000.0) {
        return 'Minimum ADV20 volume cannot be less than 50,000 shares.';
      }
      if (num > 1000000000.0) {
        return 'Minimum ADV20 volume cannot exceed 1,000,000,000 shares.';
      }
    }

    if (field === 'min_rvol') {
      if (num < 0.0 || num > 50.0) {
        return 'Minimum RVOL must be between 0.0 and 50.0.';
      }
    }

    if (field === 'max_rvol') {
      if (num < 0.1 || num > 100.0) {
        return 'Maximum RVOL must be between 0.1 and 100.0.';
      }
    }

    if (field === 'max_candidates_per_lane') {
      if (!Number.isInteger(num)) {
        return 'Candidates per lane must be an integer.';
      }
      if (num < 1 || num > 20) {
        return 'Candidates per lane must be between 1 and 20 stocks (Moomoo OpenAPI Quota Limit).';
      }
    }

    if (field === 'max_cloud_results') {
      if (!Number.isInteger(num)) {
        return 'Cloud scan cap must be an integer.';
      }
      if (num < 100 || num > 10000) {
        return 'Cloud scan cap must be between 100 and 10,000 stocks.';
      }
    }

    if (field === 'scan_interval_seconds') {
      if (!Number.isInteger(num)) {
        return 'Pipeline scan interval must be an integer.';
      }
      if (num < 60 || num > 3600) {
        return 'Pipeline scan interval must be between 60 and 3600 seconds.';
      }
    }

    if (field === 'max_buying_power') {
      if (num < 50.0) {
        return 'Maximum buying power cannot be less than $50.00.';
      }
      if (num > 100000000.0) {
        return 'Maximum buying power cannot exceed $100,000,000.00 ($100M).';
      }
    }

    return null;
  };

  const handleFieldChange = (field, value) => {
    setConfig((prev) => ({ ...prev, [field]: value }));
    const err = validateField(field, value);
    setErrors((prev) => ({ ...prev, [field]: err }));
    setSuccessMsg('');
  };

  const handlePresetPrice = (priceVal) => {
    handleFieldChange('min_price', priceVal);
  };

  const handlePresetCap = (capVal) => {
    handleFieldChange('min_market_cap', capVal);
  };

  const handlePresetVol = (volVal) => {
    handleFieldChange('min_volume', volVal);
  };

  const handlePresetRvol = (minR, maxR) => {
    setConfig((prev) => ({ ...prev, min_rvol: minR, max_rvol: maxR }));
    setErrors((prev) => ({
      ...prev,
      min_rvol: validateField('min_rvol', minR),
      max_rvol: validateField('max_rvol', maxR),
      rvol_cross: minR > maxR ? 'Minimum RVOL cannot exceed maximum RVOL' : null,
    }));
  };

  const handlePresetLane = (val) => {
    handleFieldChange('max_candidates_per_lane', val);
  };

  const handlePresetCloudCap = (val) => {
    handleFieldChange('max_cloud_results', val);
  };

  const handlePresetBuyingPower = (val) => {
    handleFieldChange('max_buying_power', val);
  };

  const handleResetScreenerDefaults = () => {
    setConfig((prev) => ({
      ...prev,
      min_price: DEFAULT_CONFIG.min_price,
      min_market_cap: DEFAULT_CONFIG.min_market_cap,
      min_volume: DEFAULT_CONFIG.min_volume,
      min_rvol: DEFAULT_CONFIG.min_rvol,
      max_rvol: DEFAULT_CONFIG.max_rvol,
      max_candidates_per_lane: DEFAULT_CONFIG.max_candidates_per_lane,
      max_cloud_results: DEFAULT_CONFIG.max_cloud_results,
      scan_interval_seconds: DEFAULT_CONFIG.scan_interval_seconds,
    }));
    setSuccessMsg('Screener parameters reset to default recommended values. Click Save to apply.');
    setErrorMsg('');
  };

  const handleResetCapitalDefaults = () => {
    setConfig((prev) => ({
      ...prev,
      max_buying_power: DEFAULT_CONFIG.max_buying_power,
    }));
    setSuccessMsg('Capital ceiling reset to $100,000 (Default). Click Save to apply.');
    setErrorMsg('');
  };

  const handleSaveScreener = async (e) => {
    if (e) e.preventDefault();
    setSuccessMsg('');
    setErrorMsg('');

    const screenerFields = ['min_price', 'min_market_cap', 'min_volume', 'min_rvol', 'max_rvol', 'max_candidates_per_lane', 'max_cloud_results', 'scan_interval_seconds'];
    const newErrors = {};
    screenerFields.forEach((k) => {
      const err = validateField(k, config[k]);
      if (err) newErrors[k] = err;
    });

    if (Number(config.min_rvol) > Number(config.max_rvol)) {
      newErrors.rvol_cross = 'Minimum RVOL cannot exceed maximum RVOL.';
    }

    if (Object.keys(newErrors).length > 0) {
      setErrors((prev) => ({ ...prev, ...newErrors }));
      setErrorMsg(newErrors.min_price || newErrors.max_candidates_per_lane || newErrors.max_cloud_results || newErrors.scan_interval_seconds || newErrors.rvol_cross || 'Please fix invalid values before saving.');
      return;
    }

    try {
      setSaving(true);
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          min_price: Number(config.min_price),
          min_market_cap: Number(config.min_market_cap),
          min_volume: Number(config.min_volume),
          min_rvol: Number(config.min_rvol),
          max_rvol: Number(config.max_rvol),
          max_candidates_per_lane: Number(config.max_candidates_per_lane),
          max_cloud_results: Number(config.max_cloud_results),
          scan_interval_seconds: Number(config.scan_interval_seconds ?? 300),
        }),
      });

      const data = await res.json();
      if (res.ok) {
        setConfig((prev) => ({ ...prev, ...data.config }));
        setOriginalConfig((prev) => ({ ...prev, ...data.config }));
        setUpdatedAt(data.updated_at);
        setUpdatedBy(data.updated_by);
        setSuccessMsg('Screener settings updated successfully! Next cycle will use these parameters dynamically.');
        setErrors({});

        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('screener-config-updated', { detail: data.config }));
        }

        const auditRes = await apiFetch('/api/screener/config/audit');
        if (auditRes.ok) {
          const aData = await auditRes.json();
          setAuditLogs(aData.audit || []);
        }
      } else {
        setErrorMsg(data.error || 'Failed to update screener configuration.');
      }
    } catch (err) {
      console.error('[SettingsPage] Error saving screener config:', err);
      setErrorMsg('Server communication error while saving settings.');
    } finally {
      setSaving(false);
    }
  };

  const currentTradingMode = String(statusData?.trading_mode || config?.trading_mode || 'DAY').toUpperCase();

  const handleToggleTradingEnabled = async (event) => {
    const nextEnabled = Boolean(event?.target?.checked);
    try {
      setTogglingTrading(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/trading-enabled', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setTradingEnabled(Boolean(data.trading_enabled));
        setConfig((prev) => ({ ...prev, trading_enabled: Boolean(data.trading_enabled) }));
        setSuccessMsg(
          data.message ||
            (nextEnabled
              ? 'Trading enabled. L0-L4 pipeline and order execution are active.'
              : 'Trading disabled. All L0-L4 screening, buy, and sell activities are halted.')
        );
        if (onRefresh) onRefresh();
      } else {
        setErrorMsg(data.error || 'Failed to update trading status.');
      }
    } catch (err) {
      setErrorMsg('Network error while updating trading status.');
    } finally {
      setTogglingTrading(false);
    }
  };

  const handleToggleModeExitEnforcement = async (event) => {
    const nextEnabled = Boolean(event?.target?.checked);
    try {
      setTogglingModeExit(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode_exit_enforcement_enabled: nextEnabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.config) {
        setConfig(data.config);
        setOriginalConfig(data.config);
        setSuccessMsg(
          nextEnabled
            ? 'Mode-specific exit enforcement enabled (DAY 15:45 NY close / SWING >2.5x ATR surge & 3.0x R:R).'
            : 'Mode-specific exit enforcement disabled. Exit Sentinel uses mode-agnostic exit rules.'
        );
        if (onRefresh) onRefresh();
      } else {
        setErrorMsg(data.error || 'Failed to update mode exit enforcement setting.');
      }
    } catch (err) {
      setErrorMsg('Network error while updating mode exit enforcement setting.');
    } finally {
      setTogglingModeExit(false);
    }
  };

  const handleToggleAllowScaleIn = async (event) => {
    const nextEnabled = Boolean(event?.target?.checked);
    try {
      setTogglingScaleIn(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ allow_scale_in: nextEnabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.config) {
        setConfig(data.config);
        setOriginalConfig(data.config);
        setSuccessMsg(
          nextEnabled
            ? 'Scale-in enabled: pipeline may add to existing held positions.'
            : 'Scale-in disabled: pipeline will not add to existing held positions.'
        );
        if (onRefresh) onRefresh();
      } else {
        setErrorMsg(data.error || 'Failed to update allow_scale_in setting.');
      }
    } catch (err) {
      setErrorMsg('Network error while updating allow_scale_in setting.');
    } finally {
      setTogglingScaleIn(false);
    }
  };

  const formatBytes = (bytes) => {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    const idx = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
    return `${(n / Math.pow(1024, idx)).toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
  };

  const fetchRetentionStatus = useCallback(async () => {
    try {
      setRetentionLoading(true);
      const res = await apiFetch('/api/agents/retention/status');
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setRetentionStatus(data);
      } else {
        setErrorMsg(data.error || 'Failed to load data retention status.');
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Network error while loading data retention status.');
    } finally {
      setRetentionLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === 3) {
      fetchRetentionStatus();
    }
  }, [activeTab, fetchRetentionStatus]);

  const handleSaveRetentionPolicy = async () => {
    const delibDays = Number(config.deliberations_retention_days ?? 14);
    const cyclesDays = Number(config.cycles_retention_days ?? 30);
    if (!Number.isInteger(delibDays) || delibDays < 1 || delibDays > 365) {
      setErrorMsg('Deliberations retention days must be an integer between 1 and 365.');
      return;
    }
    if (!Number.isInteger(cyclesDays) || cyclesDays < 1 || cyclesDays > 365) {
      setErrorMsg('Cycles retention days must be an integer between 1 and 365.');
      return;
    }
    try {
      setRetentionSaving(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          retention_enabled: Boolean(config.retention_enabled),
          deliberations_retention_days: delibDays,
          cycles_retention_days: cyclesDays,
          keep_order_linked_deliberations: config.keep_order_linked_deliberations !== false,
          prune_backup_files: Boolean(config.prune_backup_files),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      if (data.config) {
        setConfig(data.config);
        setOriginalConfig(data.config);
      }
      setSuccessMsg('Data retention policy saved.');
      fetchRetentionStatus();
      if (onRefresh) onRefresh();
    } catch (err) {
      setErrorMsg('Failed to save data retention policy: ' + err.message);
    } finally {
      setRetentionSaving(false);
    }
  };

  const handlePreviewRetention = async () => {
    try {
      setRetentionRunning(true);
      setErrorMsg('');
      setRetentionResult(null);
      const res = await apiFetch('/api/agents/retention/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          deliberations_retention_days: Number(config.deliberations_retention_days ?? 14),
          cycles_retention_days: Number(config.cycles_retention_days ?? 30),
          keep_order_linked_deliberations: config.keep_order_linked_deliberations !== false,
          prune_backup_files: Boolean(config.prune_backup_files),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setRetentionPreview(data);
    } catch (err) {
      setErrorMsg('Failed to preview retention cleanup: ' + err.message);
    } finally {
      setRetentionRunning(false);
    }
  };

  const handleRunRetentionCleanup = async () => {
    try {
      setRetentionRunning(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/agents/retention/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          deliberations_retention_days: Number(config.deliberations_retention_days ?? 14),
          cycles_retention_days: Number(config.cycles_retention_days ?? 30),
          keep_order_linked_deliberations: config.keep_order_linked_deliberations !== false,
          prune_backup_files: Boolean(config.prune_backup_files),
          run_vacuum: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setRetentionResult(data);
      setRetentionPreview(null);
      setSuccessMsg(
        `Cleanup finished: ${data?.deleted?.deliberations ?? 0} deliberations, ${data?.deleted?.cycles ?? 0} cycles, ${data?.deleted?.backup_files ?? 0} backups removed (VACUUM: ${data?.vacuum_status || 'n/a'}).`
      );
      fetchRetentionStatus();
    } catch (err) {
      setErrorMsg('Failed to run retention cleanup: ' + err.message);
    } finally {
      setRetentionRunning(false);
    }
  };

  const handleSettingsToggleTradingMode = async (e) => {
    if (e && e.preventDefault) e.preventDefault();
    const nextMode = currentTradingMode === 'SWING' ? 'DAY' : 'SWING';
    if (onToggleTradingMode) {
      await onToggleTradingMode(nextMode);
      setSuccessMsg(`Trading mode successfully switched to ${nextMode}.`);
    } else {
      try {
        setSaving(true);
        const res = await apiFetch('/api/trading-mode', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: nextMode }),
        });
        const data = await res.json();
        if (res.ok) {
          setSuccessMsg(data.message || `Trading mode successfully switched to ${nextMode}.`);
          if (onRefresh) onRefresh();
          fetchConfig();
        } else {
          setErrorMsg(data.error || 'Failed to switch trading mode.');
        }
      } catch (err) {
        setErrorMsg('Network error while switching trading mode.');
      } finally {
        setSaving(false);
      }
    }
  };

  const handleSaveCapital = async (e) => {
    if (e) e.preventDefault();
    setSuccessMsg('');
    setErrorMsg('');

    const err = validateField('max_buying_power', config.max_buying_power);
    if (err) {
      setErrors((prev) => ({ ...prev, max_buying_power: err }));
      setErrorMsg(err);
      return;
    }

    try {
      setSaving(true);
      const res = await apiFetch('/api/screener/config', {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          max_buying_power: Number(config.max_buying_power),
        }),
      });

      const data = await res.json();
      if (res.ok) {
        setConfig((prev) => ({ ...prev, ...data.config }));
        setOriginalConfig((prev) => ({ ...prev, ...data.config }));
        setUpdatedAt(data.updated_at);
        setUpdatedBy(data.updated_by);
        setSuccessMsg('Capital ceiling updated successfully! Position sizing and risk audit enforced immediately.');
        setErrors({});

        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('screener-config-updated', { detail: data.config }));
        }

        const auditRes = await apiFetch('/api/screener/config/audit');
        if (auditRes.ok) {
          const aData = await auditRes.json();
          setAuditLogs(aData.audit || []);
        }
      } else {
        setErrorMsg(data.error || 'Failed to update capital ceiling.');
      }
    } catch (err) {
      console.error('[SettingsPage] Error saving capital config:', err);
      setErrorMsg('Server communication error while saving capital settings.');
    } finally {
      setSaving(false);
    }
  };

  const formatTimestamp = (ts) => {
    if (!ts) return 'N/A';
    try {
      return new Date(ts).toLocaleString('ms-MY', {
        timeZone: 'Asia/Kuala_Lumpur',
        dateStyle: 'medium',
        timeStyle: 'medium',
      });
    } catch (e) {
      return ts;
    }
  };

  const formatCurrency = (val) => {
    if (!Number.isFinite(Number(val))) return 'N/A';
    const num = Number(val);
    if (num >= 1000000000000) return `$${(num / 1000000000000).toFixed(2)}T`;
    if (num >= 1000000000) return `$${(num / 1000000000).toFixed(2)}B`;
    if (num >= 1000000) return `$${(num / 1000000).toFixed(2)}M`;
    return `$${num.toLocaleString()}`;
  };

  return (
    <Box id="page-settings" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      {/* Page Header */}
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
        <Box sx={{ width: { xs: '100%', sm: 'auto' } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
            <Typography
              variant="h5"
              sx={{
                fontWeight: 700,
                fontSize: { xs: '1.05rem', sm: '1.4rem' },
                display: 'flex',
                alignItems: 'center',
                gap: 1.25,
                minWidth: 0,
              }}
            >
              <Box
                sx={{
                  width: 36,
                  height: 36,
                  borderRadius: '8px',
                  backgroundColor: sneatTokens.primary.soft,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: sneatTokens.primary.main,
                  flexShrink: 0,
                }}
              >
                <TuneIcon sx={{ fontSize: 22 }} />
              </Box>
              <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>
                System Settings &amp; Gateway Management
              </Box>
              <Box component="span" sx={{ display: { xs: 'inline', sm: 'none' } }}>
                System Settings
              </Box>
            </Typography>
            <IconButton
              id="btn-settings-subtitle-info"
              size="small"
              aria-label="Toggle settings description"
              onClick={() => setShowSubtitle((prev) => !prev)}
              sx={{
                display: { xs: 'inline-flex', sm: 'none' },
                minWidth: 44,
                minHeight: 44,
                color: showSubtitle ? sneatTokens.primary.main : 'text.secondary',
              }}
            >
              <InfoOutlinedIcon fontSize="small" />
            </IconButton>
          </Box>
          <Typography
            id="text-settings-subtitle"
            variant="body2"
            sx={{
              display: { xs: showSubtitle ? 'block' : 'none', sm: 'block' },
              color: 'text.secondary',
              mt: 0.5,
              fontSize: { xs: '0.8rem', sm: '0.875rem' },
            }}
          >
            Configure L0 stock screening parameters, capital &amp; risk ceiling, and OpenD gateway session.
          </Typography>
        </Box>

        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Chip
            size="small"
            icon={<SecurityIcon sx={{ fontSize: '14px !important' }} />}
            label="Boundary Limit: >= $1.00"
            sx={{
              fontWeight: 700,
              backgroundColor: sneatTokens.primary.soft,
              color: sneatTokens.primary.main,
              borderRadius: 1.5,
            }}
          />
          <Chip
            id="badgeModalCeilingHeader"
            size="small"
            icon={<AccountBalanceWalletIcon sx={{ fontSize: '14px !important' }} />}
            label={`Capital Ceiling: ${formatCurrency(originalConfig.max_buying_power ?? 100000)}`}
            clickable
            onClick={() => handleTabChange(null, 1)}
            sx={{
              fontWeight: 700,
              backgroundColor: sneatTokens.success.soft,
              color: sneatTokens.success.main,
              borderRadius: 1.5,
            }}
          />
        </Box>
      </Box>

      {/* Master Trading On/Off Control (HOM-523) */}
      <Card
        id="card-master-trading-toggle"
        sx={{
          border: '1px solid',
          borderColor: tradingEnabled ? 'rgba(40, 199, 111, 0.45)' : 'rgba(133, 146, 163, 0.45)',
          borderRadius: 2.5,
          backgroundColor: tradingEnabled ? 'rgba(40, 199, 111, 0.04)' : 'rgba(133, 146, 163, 0.06)',
        }}
      >
        <CardContent sx={{ p: { xs: 2, sm: 2.5 }, '&:last-child': { pb: { xs: 2, sm: 2.5 } } }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: { xs: 1, sm: 1.5 }, minWidth: 0 }}>
              <Box
                sx={{
                  width: { xs: 36, sm: 44 },
                  height: { xs: 36, sm: 44 },
                  borderRadius: '10px',
                  backgroundColor: tradingEnabled ? 'rgba(40, 199, 111, 0.16)' : 'rgba(133, 146, 163, 0.18)',
                  color: tradingEnabled ? 'var(--mm-gain)' : 'var(--mm-text-secondary)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  flexShrink: 0,
                }}
              >
                <PowerSettingsNewIcon sx={{ fontSize: { xs: 20, sm: 24 } }} />
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', minWidth: 0 }}>
                <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, lineHeight: 1.2 }}>
                  Master Trading Switch (L0–L4)
                </Typography>
                <Chip
                  id="chip-trading-enabled-status"
                  size="small"
                  label={tradingEnabled ? 'TRADING: ON (ACTIVE)' : 'TRADING: OFF (DISABLED)'}
                  sx={{
                    fontWeight: 700,
                    fontSize: { xs: '0.7rem', sm: '0.75rem' },
                    backgroundColor: tradingEnabled ? 'rgba(40, 199, 111, 0.18)' : 'rgba(133, 146, 163, 0.22)',
                    color: tradingEnabled ? '#1f9d57' : '#5f6b7a',
                  }}
                />
              </Box>
            </Box>

            <Box sx={{ display: 'flex', alignItems: 'center', gap: { xs: 1, sm: 1.5 }, flexShrink: 0 }}>
              <Typography
                variant="body2"
                sx={{
                  fontWeight: 700,
                  color: tradingEnabled ? 'var(--mm-gain)' : 'var(--mm-text-secondary)',
                }}
              >
                {tradingEnabled ? 'ON' : 'OFF'}
              </Typography>
              <Switch
                id="switch-trading-enabled"
                checked={tradingEnabled}
                disabled={loading || togglingTrading}
                onChange={handleToggleTradingEnabled}
                inputProps={{ 'aria-label': 'Master Trading On Off Toggle' }}
                sx={{
                  width: 58,
                  height: 34,
                  padding: 0,
                  '& .MuiSwitch-switchBase': {
                    padding: '4px',
                    transitionDuration: '200ms',
                    '&.Mui-checked': {
                      transform: 'translateX(24px)',
                      color: '#fff',
                      '& + .MuiSwitch-track': {
                        backgroundColor: 'var(--mm-gain)',
                        opacity: 1,
                        border: 0,
                      },
                    },
                  },
                  '& .MuiSwitch-thumb': {
                    width: 26,
                    height: 26,
                    backgroundColor: '#ffffff',
                  },
                  '& .MuiSwitch-track': {
                    borderRadius: 17,
                    backgroundColor: 'var(--mm-text-secondary)',
                    opacity: 1,
                  },
                }}
              />
            </Box>
          </Box>

          <Typography
            variant="caption"
            sx={{
              ...HELPER_LABEL_SX,
              color: tradingEnabled ? 'success.main' : 'text.secondary',
              fontWeight: 500,
              display: 'block',
              mt: 1,
              width: '100%',
            }}
          >
            {tradingEnabled
              ? 'Green (ON): L0 screener, L1–L4 agent pipeline, buy orders, and sell/exit orders are running normally.'
              : 'Gray (OFF): All L0–L4 screening, buy, sell, and automated trading activities are halted.'}
          </Typography>

          {!tradingEnabled && (
            <Alert id="alert-trading-disabled" severity="warning" sx={{ mt: 2, borderRadius: 2 }}>
              Trading is currently OFF. L0 market scans, L1–L4 agent deliberations, buy orders, and sell/exit orders are all disabled until switched back ON.
            </Alert>
          )}
        </CardContent>
      </Card>

      {/* Mobile Section Selector (< 768px) */}
      <FormControl fullWidth size="small" sx={{ display: { xs: 'flex', md: 'none' } }}>
        <Select
          id="select-settings-section"
          value={activeTab}
          onChange={(e) => handleTabChange(e, Number(e.target.value))}
          inputProps={{ 'aria-label': 'Settings Section' }}
          sx={{
            width: '100%',
            fontWeight: 700,
            borderRadius: 2,
            backgroundColor: 'background.paper',
          }}
        >
          <MenuItem value={0}>L0 Screener Parameters</MenuItem>
          <MenuItem value={1}>Capital &amp; Risk Management</MenuItem>
          <MenuItem value={2}>OpenD Gateway Management</MenuItem>
          <MenuItem value={3}>Agent Activity Display</MenuItem>
        </Select>
      </FormControl>

      {/* Navigation Tabs between Screener Config, Capital & Risk, and OpenD Gateway (Desktop >= 768px) */}
      <Box sx={{ borderBottom: 1, borderColor: 'divider', display: { xs: 'none', md: 'block' } }}>
        <Tabs
          value={activeTab}
          onChange={handleTabChange}
          aria-label="Settings, Capital Risk, and OpenD Gateway tabs"
          textColor="primary"
          indicatorColor="primary"
          sx={{
            '& .MuiTab-root': {
              textTransform: 'none',
              fontWeight: 700,
              fontSize: '0.9rem',
              minHeight: 48,
            },
          }}
        >
          <Tab
            id="tab-screener-config"
            icon={<TuneIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label="L0 Screener Parameters"
          />
          <Tab
            id="tab-capital-risk"
            icon={<AccountBalanceWalletIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label="Capital &amp; Risk Management"
          />
          <Tab
            id="tab-opend-gateway"
            icon={<SettingsIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label="OpenD Gateway Management"
          />
          <Tab
            id="tab-agent-display"
            icon={<ViewListIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label="Agent Activity Display"
          />
        </Tabs>
      </Box>

      {/* Tab 3: Agent Activity Display (Pagination) */}
      {activeTab === 3 && (
        <Box id="tab-panel-display" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
          {successMsg && (
            <Alert
              id="displayAlertSuccess"
              severity="success"
              icon={<CheckCircleOutlineIcon fontSize="inherit" />}
              onClose={() => setSuccessMsg('')}
              sx={{ borderRadius: 2 }}
            >
              {successMsg}
            </Alert>
          )}
          {errorMsg && (
            <Alert
              id="displayAlertError"
              severity="error"
              onClose={() => setErrorMsg('')}
              sx={{ borderRadius: 2 }}
            >
              {errorMsg}
            </Alert>
          )}

          <Grid container spacing={3}>
            <Grid item xs={12} md={8}>
              <Card sx={{ borderRadius: 2, border: '1px solid', borderColor: 'divider' }}>
                <CardContent sx={{ p: 3 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
                    <Box
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '8px',
                        backgroundColor: sneatTokens.primary.soft,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: sneatTokens.primary.main,
                      }}
                    >
                      <ViewListIcon sx={{ fontSize: 24 }} />
                    </Box>
                    <Box>
                      <Typography variant="h6" sx={CARD_TITLE_SX}>
                        Agent Activity Table Pagination Configuration
                      </Typography>
                      <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        Set default row count for the order transaction table in Agent Team Activity page.
                      </Typography>
                    </Box>
                  </Box>

                  <Divider sx={{ my: 2 }} />

                  <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, mb: 1.5 }}>
                    Entries Per Page (Options: 5, 10, 25, 50):
                  </Typography>

                  <Box sx={{ ...PRESET_GROUP_SX, mb: 3 }}>
                    {[5, 10, 25, 50].map((pageSize) => {
                      const isSelected = Number(config.agent_orders_per_page || 10) === pageSize;
                      return (
                        <Chip
                          key={pageSize}
                          id={`chip-orders-page-${pageSize}`}
                          label={`${pageSize} entries / page`}
                          clickable
                          onClick={() => setConfig({ ...config, agent_orders_per_page: pageSize })}
                          sx={{
                            ...PRESET_CHIP_SX,
                            backgroundColor: isSelected ? sneatTokens.primary.main : 'action.hover',
                            color: isSelected ? '#FFFFFF' : 'text.primary',
                            border: isSelected ? 'none' : '1px solid',
                            borderColor: 'divider',
                            '&:hover': {
                              backgroundColor: isSelected ? sneatTokens.primary.main : sneatTokens.primary.soft,
                            },
                          }}
                        />
                      );
                    })}
                  </Box>

                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, mt: 4 }}>
                    <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                      Current value: <strong id="displayAgentOrdersPerPage">{config.agent_orders_per_page || 10}</strong> rows per page
                    </Typography>

                    <Button
                      id="btnSaveAgentDisplayConfig"
                      variant="contained"
                      color="primary"
                      startIcon={saving ? <CircularProgress size={16} color="inherit" /> : <SaveIcon />}
                      disabled={saving}
                      onClick={async () => {
                        try {
                          setSaving(true);
                          setSuccessMsg('');
                          setErrorMsg('');
                          const res = await apiFetch('/api/screener/config', {
                            method: 'PATCH',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                              agent_orders_per_page: Number(config.agent_orders_per_page || 10),
                            }),
                          });
                          const data = await res.json();
                          if (!res.ok) {
                            throw new Error(data.error || `HTTP ${res.status}`);
                          }
                          setSuccessMsg('Pagination configuration saved successfully.');
                          if (data.config) {
                            setConfig(data.config);
                            setOriginalConfig(data.config);
                          }
                          if (onRefresh) onRefresh();
                        } catch (err) {
                          setErrorMsg('Error saving pagination configuration: ' + err.message);
                        } finally {
                          setSaving(false);
                        }
                      }}
                      sx={{
                        ...ACTION_BUTTON_SX,
                        fontWeight: 700,
                      }}
                    >
                      Save Pagination Settings
                    </Button>
                  </Box>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12} md={4}>
              <Card sx={{ borderRadius: 2, border: '1px solid', borderColor: 'divider' }}>
                <CardContent sx={{ p: 2.5 }}>
                  <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, mb: 1 }}>
                    Agent Pagination Guidance
                  </Typography>
                  <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', lineHeight: 1.6 }}>
                    This configuration syncs to SQLite database <code>screener_config.sqlite</code>. It serves as default rows in the table for <strong>L1 -&gt; L4: Agent Team Activity</strong>.
                  </Typography>
                </CardContent>
              </Card>
            </Grid>

            <Grid item xs={12}>
              <Card id="card-data-retention-policy" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 2 }}>
                    <Box>
                      <Typography variant="h6" sx={CARD_TITLE_SX}>
                        Data Retention Policy
                      </Typography>
                      <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        Manage growth of <code>agent_activity.sqlite</code> and old backups under <code>shared_data</code>. Scheduled cleanup runs off-hours only.
                      </Typography>
                    </Box>
                    <Button
                      id="btn-retention-refresh"
                      variant="outlined"
                      size="small"
                      disabled={retentionLoading}
                      onClick={fetchRetentionStatus}
                      sx={ACTION_BUTTON_SX}
                    >
                      {retentionLoading ? 'Refreshing...' : 'Refresh Sizes'}
                    </Button>
                  </Box>

                  <Grid container spacing={2} sx={{ mb: 2.5 }}>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 2 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                          <Typography variant="caption" color="text.secondary">Activity DB Size (incl. WAL/SHM)</Typography>
                          <Tooltip title="Combined disk size of agent_activity.sqlite plus its SQLite WAL (-wal) and shared-memory (-shm) files.">
                            <InfoOutlinedIcon sx={{ fontSize: 14, color: 'text.secondary', cursor: 'help' }} />
                          </Tooltip>
                        </Box>
                        <Typography id="retention-db-size" variant="subtitle1" sx={{ fontWeight: 700 }}>
                          {retentionStatus ? formatBytes(retentionStatus.storage?.total_db_bytes) : '—'}
                        </Typography>
                      </Paper>
                    </Grid>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 2 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                          <Typography variant="caption" color="text.secondary">Backup Files ({retentionStatus?.storage?.backup_count ?? 0})</Typography>
                          <Tooltip title="Count and total size of .bak and .backup files stored in shared_data.">
                            <InfoOutlinedIcon sx={{ fontSize: 14, color: 'text.secondary', cursor: 'help' }} />
                          </Tooltip>
                        </Box>
                        <Typography id="retention-backup-size" variant="subtitle1" sx={{ fontWeight: 700 }}>
                          {retentionStatus ? formatBytes(retentionStatus.storage?.backup_total_bytes) : '—'}
                        </Typography>
                      </Paper>
                    </Grid>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 2 }}>
                        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                          <Typography variant="caption" color="text.secondary">Rows (Delib / Cycles / Orders)</Typography>
                          <Tooltip title="Live row counts for agent_deliberations, simulation_cycles, and paper_orders. paper_orders are never deleted by retention cleanup.">
                            <InfoOutlinedIcon sx={{ fontSize: 14, color: 'text.secondary', cursor: 'help' }} />
                          </Tooltip>
                        </Box>
                        <Typography id="retention-row-counts" variant="subtitle1" sx={{ fontWeight: 700 }}>
                          {retentionStatus
                            ? `${retentionStatus.counts?.deliberations_total ?? 0} / ${retentionStatus.counts?.cycles_total ?? 0} / ${retentionStatus.counts?.paper_orders_total ?? 0}`
                            : '—'}
                        </Typography>
                      </Paper>
                    </Grid>
                  </Grid>

                  <Grid container spacing={2} sx={{ mb: 2 }}>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        id="input-deliberations-retention-days"
                        fullWidth
                        size="small"
                        type="number"
                        label="Deliberations Retention (days)"
                        helperText="Deletes agent_deliberations reasoning rows older than N days (1–365). Order-linked rows stay protected when enabled below."
                        inputProps={{ min: 1, max: 365 }}
                        value={config.deliberations_retention_days ?? 14}
                        onChange={(e) => setConfig((prev) => ({ ...prev, deliberations_retention_days: e.target.value }))}
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        id="input-cycles-retention-days"
                        fullWidth
                        size="small"
                        type="number"
                        label="Cycles & Backups Retention (days)"
                        helperText="Deletes simulation_cycles with no remaining deliberations, and expired .bak/.backup files (if pruning is enabled), older than N days (1–365)."
                        inputProps={{ min: 1, max: 365 }}
                        value={config.cycles_retention_days ?? 30}
                        onChange={(e) => setConfig((prev) => ({ ...prev, cycles_retention_days: e.target.value }))}
                      />
                    </Grid>
                  </Grid>

                  <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1, mb: 2 }}>
                    <Box>
                      <FormControlLabel
                        control={
                          <Switch
                            id="switch-retention-enabled"
                            checked={Boolean(config.retention_enabled)}
                            onChange={(e) => setConfig((prev) => ({ ...prev, retention_enabled: e.target.checked }))}
                            color="primary"
                          />
                        }
                        label={
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                            <Typography variant="body2">Enable scheduled off-hours cleanup</Typography>
                            <Tooltip title="When ON, Bridge runs retention cleanup automatically once per UTC day outside US regular market hours (09:30–16:00 NY).">
                              <InfoOutlinedIcon sx={{ fontSize: 15, color: 'text.secondary', cursor: 'help' }} />
                            </Tooltip>
                          </Box>
                        }
                      />
                      <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', pl: 6.5 }}>
                        Runs automatically once daily outside US market hours (09:30–16:00 NY). When OFF, cleanup runs manually only.
                      </Typography>
                    </Box>
                    <Box>
                      <FormControlLabel
                        control={
                          <Switch
                            id="switch-keep-order-linked"
                            checked={config.keep_order_linked_deliberations !== false}
                            onChange={(e) => setConfig((prev) => ({ ...prev, keep_order_linked_deliberations: e.target.checked }))}
                            color="primary"
                          />
                        }
                        label={
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                            <Typography variant="body2">Always preserve deliberations linked to orders (order_id)</Typography>
                            <Tooltip title="Recommended ON. Protects any deliberation row that resulted in an order (non-empty order_id) so trade audit trails remain intact.">
                              <InfoOutlinedIcon sx={{ fontSize: 15, color: 'text.secondary', cursor: 'help' }} />
                            </Tooltip>
                          </Box>
                        }
                      />
                      <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', pl: 6.5 }}>
                        Keeps reasoning logs attached to executed orders even after the retention window expires.
                      </Typography>
                    </Box>
                    <Box>
                      <FormControlLabel
                        control={
                          <Switch
                            id="switch-prune-backup-files"
                            checked={Boolean(config.prune_backup_files)}
                            onChange={(e) => setConfig((prev) => ({ ...prev, prune_backup_files: e.target.checked }))}
                            color="warning"
                          />
                        }
                        label={
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                            <Typography variant="body2">Prune expired backup files (.bak / .backup)</Typography>
                            <Tooltip title="Default OFF for safety. When ON, permanently deletes .bak and .backup files in shared_data older than Cycles & Backups Retention (days).">
                              <InfoOutlinedIcon sx={{ fontSize: 15, color: 'text.secondary', cursor: 'help' }} />
                            </Tooltip>
                          </Box>
                        }
                      />
                      <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block', pl: 6.5 }}>
                        Permanently removes old <code>.bak</code> / <code>.backup</code> files in <code>shared_data</code> past the Cycles &amp; Backups retention age.
                      </Typography>
                    </Box>
                  </Box>

                  <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5, alignItems: 'center' }}>
                    <Tooltip title="Save the retention days and toggle settings to screener_config.sqlite for future scheduled runs.">
                      <span>
                        <Button
                          id="btn-save-retention-policy"
                          variant="contained"
                          disabled={retentionSaving || retentionRunning}
                          onClick={handleSaveRetentionPolicy}
                          sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
                        >
                          {retentionSaving ? 'Saving...' : 'Save Policy'}
                        </Button>
                      </span>
                    </Tooltip>
                    <Tooltip title="Dry-run only: shows what would be deleted and preserved without modifying data.">
                      <span>
                        <Button
                          id="btn-preview-retention"
                          variant="outlined"
                          disabled={retentionRunning}
                          onClick={handlePreviewRetention}
                          sx={ACTION_BUTTON_SX}
                        >
                          Preview
                        </Button>
                      </span>
                    </Tooltip>
                    <Tooltip title="Deletes expired rows immediately and runs a guarded SQLite VACUUM if rows were deleted and no cycle is active.">
                      <span>
                        <Button
                          id="btn-run-retention-now"
                          variant="contained"
                          color="warning"
                          disabled={retentionRunning}
                          onClick={handleRunRetentionCleanup}
                          sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
                        >
                          {retentionRunning ? 'Running...' : 'Run Cleanup Now'}
                        </Button>
                      </span>
                    </Tooltip>
                  </Box>

                  {retentionPreview && (
                    <Alert id="alert-retention-preview" severity="info" sx={{ mt: 2 }}>
                      Dry-run preview: would delete <strong>{retentionPreview.would_delete?.deliberations ?? 0}</strong> deliberations,{' '}
                      <strong>{retentionPreview.would_delete?.cycles ?? 0}</strong> cycles, and{' '}
                      <strong>{retentionPreview.would_delete?.backup_files ?? 0}</strong> backup files ({formatBytes(retentionPreview.would_delete?.backup_bytes)}).
                      Preserving <strong>{retentionPreview.preserved_order_linked_deliberations ?? 0}</strong> order-linked deliberations.
                    </Alert>
                  )}

                  {retentionResult && (
                    <Alert id="alert-retention-result" severity="success" sx={{ mt: 2 }}>
                      Cleanup complete: deleted <strong>{retentionResult.deleted?.deliberations ?? 0}</strong> deliberations,{' '}
                      <strong>{retentionResult.deleted?.cycles ?? 0}</strong> cycles, and{' '}
                      <strong>{retentionResult.deleted?.backup_files ?? 0}</strong> backups.
                      VACUUM: <strong>{retentionResult.vacuum_status}</strong> | Reclaimed DB: <strong>{formatBytes(retentionResult.reclaimed_db_bytes)}</strong>.
                    </Alert>
                  )}
                </CardContent>
              </Card>
            </Grid>
          </Grid>
        </Box>
      )}

      {/* Tab 2: OpenD Gateway Control Panel */}
      {activeTab === 2 && (
        <Box id="tab-panel-opend" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 1 }}>
          <OpendControlPanel statusData={statusData} onRefresh={onRefresh} />
        </Box>
      )}

      {/* Tab 1: Capital & Risk Management */}
      {activeTab === 1 && (
        <Box id="tab-panel-capital" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
          {/* Alert Notifications */}
          {successMsg && (
            <Alert
              id="configAlertSuccess"
              severity="success"
              icon={<CheckCircleOutlineIcon fontSize="inherit" />}
              onClose={() => setSuccessMsg('')}
              sx={{
                borderRadius: 2,
                border: '1px solid',
                borderColor: sneatTokens.success.main,
                fontWeight: 500,
              }}
            >
              {successMsg}
            </Alert>
          )}

          {errorMsg && (
            <Alert
              id="configAlertError"
              severity="error"
              onClose={() => setErrorMsg('')}
              sx={{
                borderRadius: 2,
                border: '1px solid',
                borderColor: sneatTokens.danger.main,
                fontWeight: 500,
              }}
            >
              {errorMsg}
            </Alert>
          )}

          <Grid container spacing={2.5}>
            {/* Main Form Column (Left - 7.5 col) */}
            <Grid item xs={12} md={7} lg={7.5}>
              <Box component="form" onSubmit={handleSaveCapital} sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
                {/* Card 0: Active Trading Mode (TRADING_MODE: DAY vs SWING) - HOM-351 */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 44,
                            height: 44,
                            borderRadius: '10px',
                            backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.16)' : 'rgba(3, 195, 236, 0.16)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: currentTradingMode === 'SWING' ? sneatTokens.primary.main : sneatTokens.info.main,
                            flexShrink: 0,
                          }}
                        >
                          <SpeedIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, lineHeight: 1.2 }}>
                            Active Trading Mode (TRADING_MODE)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', fontWeight: 500, display: 'block' }}>
                            Instant switch between Intraday (DAY) and Multi-Day (SWING)
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        id="chip-settings-trading-mode"
                        label={currentTradingMode === 'SWING' ? 'MODE: SWING (MULTI-DAY)' : 'MODE: DAY (INTRADAY)'}
                        sx={{
                          backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.16)' : 'rgba(3, 195, 236, 0.16)',
                          color: currentTradingMode === 'SWING' ? sneatTokens.primary.main : sneatTokens.info.main,
                          fontWeight: 700,
                          fontSize: '0.78rem',
                          height: 28,
                        }}
                      />
                    </Box>

                    <Divider sx={{ my: 2 }} />

                    {/* Comparison Guide */}
                    <Grid container spacing={2} sx={{ mb: 2.5 }}>
                      <Grid item xs={12} sm={6}>
                        <Paper
                          variant="outlined"
                          sx={{
                            p: 2,
                            borderRadius: 2,
                            borderColor: currentTradingMode === 'DAY' ? sneatTokens.info.main : 'divider',
                            backgroundColor: currentTradingMode === 'DAY' ? 'rgba(3, 195, 236, 0.04)' : 'transparent',
                          }}
                        >
                          <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, color: sneatTokens.info.main, mb: 0.5 }}>
                            DAY Mode (Intraday)
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Risk Limit:</strong> 2.0% equity per trade (Max $2,000)
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Monitoring Interval:</strong> Every {formatIntervalLabel(Number(config.scan_interval_seconds) || 300)} during active market
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Screening:</strong> Momentum &amp; VCP Intraday (5-min/15-min)
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary' }}>
                            &bull; <strong>Close:</strong> Mandatory square-off at 15:45 NY (No overnight holding)
                          </Typography>
                        </Paper>
                      </Grid>
                      <Grid item xs={12} sm={6}>
                        <Paper
                          variant="outlined"
                          sx={{
                            p: 2,
                            borderRadius: 2,
                            borderColor: currentTradingMode === 'SWING' ? sneatTokens.primary.main : 'divider',
                            backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.04)' : 'transparent',
                          }}
                        >
                          <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, color: sneatTokens.primary.main, mb: 0.5 }}>
                            SWING Mode (Multi-Day)
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Risk Limit:</strong> 1.0% equity per trade (Max $1,000)
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Monitoring Interval:</strong> 4H / Daily Cycle (09:00, 13:00, 16:30 NY) + 1H adaptive check
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary', mb: 0.5 }}>
                            &bull; <strong>Screening:</strong> Daily EMA20 / 50-day SMA trend tracking
                          </Typography>
                          <Typography variant="body2" sx={{ fontSize: '0.8rem', color: 'text.secondary' }}>
                            &bull; <strong>Holding:</strong> Multi-day holding allowed with trailing stop
                          </Typography>
                        </Paper>
                      </Grid>
                    </Grid>

                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2, pt: 1, borderTop: '1px solid', borderColor: 'divider' }}>
                      <Box>
                        <FormControlLabel
                          control={
                            <Switch
                              id="switch-mode-exit-enforcement"
                              checked={Boolean(config.mode_exit_enforcement_enabled)}
                              onChange={handleToggleModeExitEnforcement}
                              disabled={togglingModeExit || saving}
                              color="primary"
                            />
                          }
                          label={
                            <Typography variant="body2" sx={SUBHEADER_SX}>
                              Enforce Mode-Specific Exit Rules (DAY / SWING)
                            </Typography>
                          }
                        />
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block', pl: 6.5 }}>
                          {config.mode_exit_enforcement_enabled
                            ? 'Enabled: DAY enforces 15:50 NY EOD close & 2.0x R:R; SWING permits overnight hold, >2.5x ATR surge exit & 3.0x R:R.'
                            : 'Disabled: Exit Sentinel uses legacy mode-agnostic exit behavior (2.0x R:R fallback, no 15:50 NY time-exit).'}
                        </Typography>
                        <FormControlLabel
                          sx={{ mt: 1 }}
                          control={
                            <Switch
                              id="switch-allow-scale-in"
                              checked={config.allow_scale_in !== false}
                              onChange={handleToggleAllowScaleIn}
                              disabled={togglingScaleIn || saving}
                              color="primary"
                            />
                          }
                          label={
                            <Typography variant="body2" sx={SUBHEADER_SX}>
                              Allow Scale-In on Held Positions
                            </Typography>
                          }
                        />
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block', pl: 6.5 }}>
                          {config.allow_scale_in !== false
                            ? 'Enabled: Pipeline may add shares to an existing held position when a fresh BUY signal arrives.'
                            : 'Disabled: Pipeline blocks scale-in BUY signals for already held symbols.'}
                        </Typography>
                      </Box>
                      <Button
                        id="btn-settings-toggle-trading-mode"
                        type="button"
                        variant="contained"
                        disabled={isTogglingTradingMode || saving}
                        onClick={handleSettingsToggleTradingMode}
                        sx={{
                          ...ACTION_BUTTON_SX,
                          fontWeight: 700,
                          backgroundColor: currentTradingMode === 'SWING' ? sneatTokens.info.main : sneatTokens.primary.main,
                          '&:hover': {
                            backgroundColor: currentTradingMode === 'SWING' ? sneatTokens.info.dark : sneatTokens.primary.dark,
                          },
                        }}
                      >
                        {isTogglingTradingMode || saving
                          ? 'Switching Mode...'
                          : (currentTradingMode === 'SWING' ? 'Switch to DAY Mode' : 'Switch to SWING Mode')}
                      </Button>
                    </Box>
                  </CardContent>
                </Card>

                {/* Card 1: Maximum Capital Ceiling (Limit Buying Power) */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 44,
                            height: 44,
                            borderRadius: '10px',
                            backgroundColor: sneatTokens.success.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.success.main,
                            flexShrink: 0,
                          }}
                        >
                          <AccountBalanceWalletIcon sx={{ fontSize: 26 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            Maximum Capital Ceiling (Limit Buying Power)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Effective capital ceiling for Haziq (L2) position sizing and Danial (L3) risk audit
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${formatCurrency(config.max_buying_power ?? 100000)}`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMaxBuyingPower"
                      name="max_buying_power"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.max_buying_power ?? 100000}
                      onChange={(e) => handleFieldChange('max_buying_power', e.target.value)}
                      error={Boolean(errors.max_buying_power)}
                      helperText={errors.max_buying_power || 'Safety limit: minimum $50.00. Even if broker account balance is millions of dollars, agent system only uses this ceiling as effective capital.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        startAdornment: <InputAdornment position="start" sx={{ color: 'text.secondary', fontWeight: 600 }}>$</InputAdornment>,
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>USD</InputAdornment>,
                        inputProps: { min: 50.0, max: 100000000.0, step: 50.0 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Capital Ceiling Presets:
                      </Typography>
                      {[
                        { label: '$10,000 (Small Test)', val: 10000 },
                        { label: '$25,000 (PDT Minimum)', val: 25000 },
                        { label: '$50,000 (Conservative)', val: 50000 },
                        { label: '$100,000 (Default)', val: 100000 },
                        { label: '$500,000 (Institutional)', val: 500000 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetBuyingPower(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* Pipeline Scan Interval Card (Unified L0 -> L1 Trigger) */}
                <Card id="card-pipeline-scan-interval" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
                      <Typography variant="h6" sx={CARD_TITLE_SX}>
                        Pipeline Scan Interval (L0 &rarr; L1)
                      </Typography>
                      <Chip
                        size="small"
                        color="primary"
                        variant="outlined"
                        label={`Current: ${Number(config.scan_interval_seconds ?? 300)}s`}
                      />
                    </Box>

                    <TextField
                      id="inputScanIntervalSeconds"
                      name="scan_interval_seconds"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.scan_interval_seconds ?? 300}
                      onChange={(e) => handleFieldChange('scan_interval_seconds', e.target.value)}
                      error={Boolean(errors.scan_interval_seconds)}
                      helperText={errors.scan_interval_seconds || 'Controls how often L0 scans the market and triggers L1–L3 agent analysis (60–3600s). L4 Exit Sentinel remains at 60s.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>sec</InputAdornment>,
                        inputProps: { min: 60, max: 3600, step: 1 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Interval Presets:
                      </Typography>
                      {[
                        { label: '60s', val: 60 },
                        { label: '120s', val: 120 },
                        { label: '300s (Default)', val: 300 },
                        { label: '600s', val: 600 },
                        { label: '900s', val: 900 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          id={`chip-scan-interval-${p.val}`}
                          label={p.label}
                          clickable
                          variant={Number(config.scan_interval_seconds ?? 300) === p.val ? 'filled' : 'outlined'}
                          color={Number(config.scan_interval_seconds ?? 300) === p.val ? 'primary' : 'default'}
                          onClick={() => handleFieldChange('scan_interval_seconds', p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* Finnhub News API Key Card */}
                {renderFinnhubApiKeyCard()}

                {/* Form Action Controls Card */}
                <Card
                  id="card-capital-actions"
                  sx={{
                    position: { xs: 'sticky', md: 'static' },
                    bottom: 0,
                    zIndex: 1050,
                    border: '1px solid',
                    borderColor: 'divider',
                    borderRadius: 2.5,
                    backgroundColor: 'background.paper',
                    boxShadow: { xs: '0 -4px 16px rgba(0, 0, 0, 0.14)', md: 'none' },
                  }}
                >
                  <CardContent
                    sx={{
                      px: { xs: 2, sm: 2.5 },
                      py: { xs: 1.5, sm: 2 },
                      pb: { xs: 'calc(12px + env(safe-area-inset-bottom, 0px))', sm: 2 },
                      '&:last-child': {
                        pb: { xs: 'calc(12px + env(safe-area-inset-bottom, 0px))', sm: 2 },
                      },
                    }}
                  >
                    <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', width: '100%' }}>
                      <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        Current value: <strong>{formatCurrency(config.max_buying_power ?? 100000)}</strong>
                      </Typography>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
                        <Button
                          id="btnSaveCapitalConfig"
                          type="submit"
                          variant="contained"
                          color="primary"
                          onClick={handleSaveCapital}
                          disabled={saving}
                          startIcon={saving ? <CircularProgress size={18} color="inherit" /> : <SaveIcon />}
                          sx={{
                            ...ACTION_BUTTON_SX,
                            fontWeight: 700,
                            boxShadow: '0 4px 12px 0 rgba(105, 108, 255, 0.4)',
                            '&:hover': {
                              boxShadow: '0 6px 16px 0 rgba(105, 108, 255, 0.5)',
                            },
                          }}
                        >
                          {saving ? 'Saving...' : 'Save Capital Limit'}
                        </Button>
                        <Button
                          id="btnResetCapitalDefaults"
                          type="button"
                          variant="outlined"
                          color="secondary"
                          disabled={saving}
                          startIcon={<RestartAltIcon />}
                          onClick={handleResetCapitalDefaults}
                          sx={ACTION_BUTTON_SX}
                        >
                          Reset Default Capital
                        </Button>
                      </Box>
                    </Box>
                  </CardContent>
                </Card>
              </Box>
            </Grid>

            {/* Sidebar Column (Right - 4.5 col) */}
            <Grid item xs={12} md={5} lg={4.5}>
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                {/* Capital Summary Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
                      <Box
                        sx={{
                          width: 38,
                          height: 38,
                          borderRadius: '8px',
                          backgroundColor: sneatTokens.success.soft,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: sneatTokens.success.main,
                        }}
                      >
                        <AccountBalanceWalletIcon sx={{ fontSize: 22 }} />
                      </Box>
                      <Box>
                        <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                          Current Capital Ceiling Status
                        </Typography>
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                          Active allocation ceiling in market runtime
                        </Typography>
                      </Box>
                    </Box>

                    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Capital Ceiling:
                        </Typography>
                        <Typography id="displayMaxBuyingPower" variant="body2" sx={{ fontWeight: 700, color: 'success.main' }}>
                          {formatCurrency(originalConfig.max_buying_power ?? 100000)}
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Penguatkuasaan:
                        </Typography>
                        <Chip
                          size="small"
                          label="Active (Live WAL Sync)"
                          sx={{ height: 22, fontSize: '0.72rem', fontWeight: 700, backgroundColor: sneatTokens.success.soft, color: sneatTokens.success.main, borderRadius: 1 }}
                        />
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Minimum Ceiling (BVA):
                        </Typography>
                        <Typography variant="body2" sx={{ fontWeight: 600 }}>
                          $50.00
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Maximum Ceiling (BVA):
                        </Typography>
                        <Typography variant="body2" sx={{ fontWeight: 600 }}>
                          $100,000,000.00 ($100M)
                        </Typography>
                      </Box>

                      <Divider sx={{ my: 0.5 }} />

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                        <Typography variant="caption" sx={{ color: 'text.secondary' }}>Last Updated:</Typography>
                        <Typography variant="caption" sx={{ fontWeight: 600 }}>
                          {formatTimestamp(updatedAt)}
                        </Typography>
                      </Box>

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                        <Typography variant="caption" sx={{ color: 'text.secondary' }}>Updated By:</Typography>
                        <Chip
                          size="small"
                          label={updatedBy || 'system'}
                          sx={{ height: 20, fontSize: '0.7rem', fontWeight: 600, backgroundColor: sneatTokens.primary.soft, color: sneatTokens.primary.main, borderRadius: 1 }}
                        />
                      </Box>
                    </Box>
                  </CardContent>
                </Card>

                {/* Air Gap Safety Notice */}
                <Card
                  sx={{
                    border: '1px solid',
                    borderColor: sneatTokens.info.main,
                    borderRadius: 2.5,
                    backgroundColor: sneatTokens.info.soft,
                  }}
                >
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 1 }}>
                      <SecurityIcon sx={{ color: sneatTokens.info.main, fontSize: 22 }} />
                      <Typography variant="subtitle2" sx={{ ...CARD_TITLE_SX, color: sneatTokens.info.main }}>
                        Broker Account Air Gap Protection
                      </Typography>
                    </Box>
                    <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.primary', lineHeight: 1.6 }}>
                      This capital ceiling acts as a software safety air gap against real cash or margin balances on Moomoo OpenAPI, bounding overall bot risk exposure.
                    </Typography>
                  </CardContent>
                </Card>

                {/* Audit History Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
                      <Box
                        sx={{
                          width: 38,
                          height: 38,
                          borderRadius: '8px',
                          backgroundColor: sneatTokens.secondary.soft,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: sneatTokens.secondary.main,
                        }}
                      >
                        <HistoryIcon sx={{ fontSize: 22 }} />
                      </Box>
                      <Box>
                        <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                          Change Audit Log
                        </Typography>
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                          SQLite WAL Configuration Modification History
                        </Typography>
                      </Box>
                    </Box>

                    {auditLogs.length === 0 ? (
                      <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.85rem' }}>
                        No configuration changes recorded yet.
                      </Typography>
                    ) : (
                      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, maxHeight: 240, overflowY: 'auto' }}>
                        {auditLogs.slice(0, 6).map((log) => {
                          let parsedNew = {};
                          try {
                            parsedNew = JSON.parse(log.new_values);
                          } catch (e) {}
                          return (
                            <Box
                              key={log.id}
                              sx={{
                                p: 1.25,
                                borderRadius: 1.5,
                                backgroundColor: 'action.hover',
                                fontSize: '0.75rem',
                                borderLeft: '3px solid',
                                borderColor: sneatTokens.primary.main,
                              }}
                            >
                              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                                <Typography variant="caption" sx={{ fontWeight: 700, color: 'primary.main' }}>
                                  {log.user}
                                </Typography>
                                <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                                  {formatTimestamp(log.timestamp)}
                                </Typography>
                              </Box>
                              <Typography variant="caption" sx={{ color: 'text.primary', display: 'block', lineHeight: 1.4 }}>
                                {parsedNew.max_buying_power !== undefined
                                  ? `Capital Limit: ${formatCurrency(parsedNew.max_buying_power)}`
                                  : `Price: $${parsedNew.min_price} | Vol: ${Number(parsedNew.min_volume || 0).toLocaleString()} | Lane: ${parsedNew.max_candidates_per_lane || 5}`}
                              </Typography>
                            </Box>
                          );
                        })}
                      </Box>
                    )}
                  </CardContent>
                </Card>
              </Box>
            </Grid>
          </Grid>
        </Box>
      )}

      {/* Tab 0: Parameter Screener L0 (Pure Physical Screening Parameters) */}
      {activeTab === 0 && (
        <Box id="tab-panel-screener" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
          {/* Alert Notifications */}
          {successMsg && (
            <Alert
              id="configAlertSuccess"
              severity="success"
              icon={<CheckCircleOutlineIcon fontSize="inherit" />}
              onClose={() => setSuccessMsg('')}
              sx={{
                borderRadius: 2,
                border: '1px solid',
                borderColor: sneatTokens.success.main,
                fontWeight: 500,
              }}
            >
              {successMsg}
            </Alert>
          )}

          {errorMsg && (
            <Alert
              id="configAlertError"
              severity="error"
              onClose={() => setErrorMsg('')}
              sx={{
                borderRadius: 2,
                border: '1px solid',
                borderColor: sneatTokens.danger.main,
                fontWeight: 500,
              }}
            >
              {errorMsg}
            </Alert>
          )}

          <Grid container spacing={2.5}>
            {/* Main Form Column (Left - 7.5 col) */}
            <Grid item xs={12} md={7} lg={7.5}>
              <Box component="form" onSubmit={handleSaveScreener} sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
                {/* 1. Min Price Section Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <AttachMoneyIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            1. Minimum Stock Price (MIN_PRICE)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Filter out sub-dollar &amp; high-risk penny stocks
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: $${Number(config.min_price).toFixed(2)}`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMinPrice"
                      name="min_price"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.min_price}
                      onChange={(e) => handleFieldChange('min_price', e.target.value)}
                      error={Boolean(errors.min_price)}
                      helperText={errors.min_price || 'Safety limit: Minimum price locked above $1.00. Valid range: $1.00 - $10,000.00.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        startAdornment: <InputAdornment position="start" sx={{ color: 'text.secondary', fontWeight: 600 }}>$</InputAdornment>,
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>USD</InputAdornment>,
                        inputProps: { min: 1.0, max: 10000.0, step: 0.5 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Quick Presets:
                      </Typography>
                      {[
                        { label: '$1.00 (Boundary)', val: 1.0 },
                        { label: '$2.00 (Small Cap)', val: 2.0 },
                        { label: '$5.00 (Standard)', val: 5.0 },
                        { label: '$10.00 (Default)', val: 10.0 },
                        { label: '$15.00 (Mid/Large)', val: 15.0 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetPrice(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* 2. Min Market Cap Section Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <AccountBalanceIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            2. Minimum Market Capitalization (MIN_MARKET_CAP)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Filter out micro-cap &amp; shell companies lacking liquidity
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${formatCurrency(config.min_market_cap)}`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMinMarketCap"
                      name="min_market_cap"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.min_market_cap}
                      onChange={(e) => handleFieldChange('min_market_cap', e.target.value)}
                      error={Boolean(errors.min_market_cap)}
                      helperText={errors.min_market_cap || 'Full USD value (e.g. $1,000,000,000 = 1B). Valid range: $10,000,000 ($10M) to $10,000,000,000,000 ($10T).'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        startAdornment: <InputAdornment position="start" sx={{ color: 'text.secondary', fontWeight: 600 }}>$</InputAdornment>,
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>USD</InputAdornment>,
                        inputProps: { min: 10000000.0, max: 10000000000000.0, step: 100000000.0 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Cap Presets:
                      </Typography>
                      {[
                        { label: '$100M (Micro)', val: 100000000.0 },
                        { label: '$300M (Small)', val: 300000000.0 },
                        { label: '$1B (Default - Mid)', val: 1000000000.0 },
                        { label: '$2B (Mid Cap)', val: 2000000000.0 },
                        { label: '$10B (Large Cap)', val: 10000000000.0 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetCap(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* 3. Min Volume ADV20 Section Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <BarChartIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            3. Minimum 20-Day Average Daily Volume (MIN_VOLUME ADV20)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Sufficient daily liquidity to prevent execution slippage
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${Number(config.min_volume).toLocaleString()} units`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMinVolume"
                      name="min_volume"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.min_volume}
                      onChange={(e) => handleFieldChange('min_volume', e.target.value)}
                      error={Boolean(errors.min_volume)}
                      helperText={errors.min_volume || 'Average daily trading volume (ADV20). Valid range: 50,000 to 1,000,000,000 shares.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>shares / day</InputAdornment>,
                        inputProps: { min: 50000.0, max: 1000000000.0, step: 50000.0 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Volume Presets:
                      </Typography>
                      {[
                        { label: '100k', val: 100000.0 },
                        { label: '500k', val: 500000.0 },
                        { label: '1M (Default)', val: 1000000.0 },
                        { label: '2M', val: 2000000.0 },
                        { label: '5M (Ultra Liquid)', val: 5000000.0 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetVol(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* 4. Relative Volume Range (RVOL) Section Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <SpeedIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            4. Relative Volume Ratio Range (MIN_RVOL &amp; MAX_RVOL)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Measures institutional activity surge (RVOL &gt; 1.0) versus standard average
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${config.min_rvol} - ${config.max_rvol}`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <Grid container spacing={2}>
                      <Grid item xs={12} sm={6}>
                        <TextField
                          id="inputMinRvol"
                          name="min_rvol"
                          fullWidth
                          size="small"
                          type="number"
                          label="RVOL Minimum"
                          value={config.min_rvol}
                          onChange={(e) => handleFieldChange('min_rvol', e.target.value)}
                          error={Boolean(errors.min_rvol || errors.rvol_cross)}
                          helperText={errors.min_rvol || 'Lower limit (e.g. 0.50). Valid range: 0.0 - 50.0.'}
                          FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                          InputProps={{
                            inputProps: { min: 0.0, max: 50.0, step: 0.1 },
                          }}
                        />
                      </Grid>
                      <Grid item xs={12} sm={6}>
                        <TextField
                          id="inputMaxRvol"
                          name="max_rvol"
                          fullWidth
                          size="small"
                          type="number"
                          label="RVOL Maksimum"
                          value={config.max_rvol}
                          onChange={(e) => handleFieldChange('max_rvol', e.target.value)}
                          error={Boolean(errors.max_rvol || errors.rvol_cross)}
                          helperText={errors.max_rvol || errors.rvol_cross || 'Upper limit (e.g. 20.0). Valid range: 0.1 - 100.0.'}
                          FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                          InputProps={{
                            inputProps: { min: 0.1, max: 100.0, step: 0.5 },
                          }}
                        />
                      </Grid>
                    </Grid>

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Preset RVOL:
                      </Typography>
                      {[
                        { label: 'Standard (0.5 - 20.0)', min: 0.5, max: 20.0 },
                        { label: 'Momentum Kuat (1.2 - 25.0)', min: 1.2, max: 25.0 },
                        { label: 'Breakout Tulen (2.0 - 30.0)', min: 2.0, max: 30.0 },
                        { label: 'Tenang (0.3 - 10.0)', min: 0.3, max: 10.0 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetRvol(p.min, p.max)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* 5. Max Candidates Per Lane (MAX_CANDIDATES_PER_LANE) */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <LayersIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            5. Candidate Limit Per L0 Lane (MAX_CANDIDATES_PER_LANE)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Ceiling for Stage 3 K-line enrichment candidates across MOMENTUM &amp; SETUP lanes
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${config.max_candidates_per_lane ?? 5} stocks/lane`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMaxCandidatesPerLane"
                      name="max_candidates_per_lane"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.max_candidates_per_lane ?? 5}
                      onChange={(e) => handleFieldChange('max_candidates_per_lane', e.target.value)}
                      error={Boolean(errors.max_candidates_per_lane)}
                      helperText={errors.max_candidates_per_lane || 'Moomoo OpenAPI quota protection (100 symbols / 30-day rolling). Dual-lane: 2 x limit = max candidates per scan. Valid range: 1 to 20 stocks.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>stocks / lane</InputAdornment>,
                        inputProps: { min: 1, max: 20, step: 1 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Lane Presets:
                      </Typography>
                      {[
                        { label: 'Conservative (3 stocks / 6 max)', val: 3 },
                        { label: 'Default (5 stocks / 10 max)', val: 5 },
                        { label: 'Aggressive (10 stocks / 20 max)', val: 10 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetLane(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* 6. L0 Cloud Scan Cap (MAX_CLOUD_RESULTS) */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 3, '&:last-child': { pb: 3 } }}>
                    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 2, gap: 2 }}>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                        <Box
                          sx={{
                            width: 40,
                            height: 40,
                            borderRadius: '8px',
                            backgroundColor: sneatTokens.primary.soft,
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: sneatTokens.primary.main,
                            flexShrink: 0,
                          }}
                        >
                          <TuneIcon sx={{ fontSize: 24 }} />
                        </Box>
                        <Box>
                          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
                            6. L0 Cloud Scan Cap (MAX_CLOUD_RESULTS)
                          </Typography>
                          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                            Maximum US stocks fetched by paginated get_stock_screen sorted by 20D avg volume descending
                          </Typography>
                        </Box>
                      </Box>
                      <Chip
                        size="small"
                        label={`Current: ${Number(config.max_cloud_results ?? 1000).toLocaleString()} stocks`}
                        sx={{ fontWeight: 600, backgroundColor: 'action.hover', borderRadius: 1.5, flexShrink: 0, display: { xs: 'none', sm: 'inline-flex' } }}
                      />
                    </Box>

                    <TextField
                      id="inputMaxCloudResults"
                      name="max_cloud_results"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.max_cloud_results ?? 1000}
                      onChange={(e) => handleFieldChange('max_cloud_results', e.target.value)}
                      error={Boolean(errors.max_cloud_results)}
                      helperText={errors.max_cloud_results || 'Controls pagination cutoff for L0 Stage 1 cloud screening. Higher caps fetch more pages (200 stocks/page, 0.5s pacing). Valid range: 100 to 10,000 stocks.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>stocks</InputAdornment>,
                        inputProps: { min: 100, max: 10000, step: 100 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Cap Presets:
                      </Typography>
                      {[
                        { label: '500', val: 500 },
                        { label: '1,000 (Default)', val: 1000 },
                        { label: '2,000', val: 2000 },
                        { label: '5,000', val: 5000 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          label={p.label}
                          clickable
                          variant="outlined"
                          onClick={() => handlePresetCloudCap(p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* Pipeline Scan Interval Card (Unified L0 -> L1 Trigger) */}
                <Card id="card-pipeline-scan-interval" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
                      <Typography variant="h6" sx={CARD_TITLE_SX}>
                        Pipeline Scan Interval (L0 &rarr; L1)
                      </Typography>
                      <Chip
                        size="small"
                        color="primary"
                        variant="outlined"
                        label={`Current: ${Number(config.scan_interval_seconds ?? 300)}s`}
                      />
                    </Box>

                    <TextField
                      id="inputScanIntervalSeconds"
                      name="scan_interval_seconds"
                      fullWidth
                      size="small"
                      type="number"
                      value={config.scan_interval_seconds ?? 300}
                      onChange={(e) => handleFieldChange('scan_interval_seconds', e.target.value)}
                      error={Boolean(errors.scan_interval_seconds)}
                      helperText={errors.scan_interval_seconds || 'Controls how often L0 scans the market and triggers L1–L3 agent analysis (60–3600s). L4 Exit Sentinel remains at 60s.'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                      InputProps={{
                        endAdornment: <InputAdornment position="end" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>sec</InputAdornment>,
                        inputProps: { min: 60, max: 3600, step: 1 },
                      }}
                    />

                    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.5 }}>
                      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.5 }}>
                        Interval Presets:
                      </Typography>
                      {[
                        { label: '60s', val: 60 },
                        { label: '120s', val: 120 },
                        { label: '300s (Default)', val: 300 },
                        { label: '600s', val: 600 },
                        { label: '900s', val: 900 },
                      ].map((p) => (
                        <Chip
                          key={p.label}
                          id={`chip-scan-interval-${p.val}`}
                          label={p.label}
                          clickable
                          variant={Number(config.scan_interval_seconds ?? 300) === p.val ? 'filled' : 'outlined'}
                          color={Number(config.scan_interval_seconds ?? 300) === p.val ? 'primary' : 'default'}
                          onClick={() => handleFieldChange('scan_interval_seconds', p.val)}
                          sx={PRESET_CHIP_SX}
                        />
                      ))}
                    </Box>
                  </CardContent>
                </Card>

                {/* Finnhub News API Key Card */}
                {renderFinnhubApiKeyCard()}

                {/* Form Action Controls Card */}
                <Card
                  id="card-screener-actions"
                  sx={{
                    position: { xs: 'sticky', md: 'static' },
                    bottom: 0,
                    zIndex: 1050,
                    border: '1px solid',
                    borderColor: 'divider',
                    borderRadius: 2.5,
                    backgroundColor: 'background.paper',
                    boxShadow: { xs: '0 -4px 16px rgba(0, 0, 0, 0.14)', md: 'none' },
                  }}
                >
                  <CardContent
                    sx={{
                      px: { xs: 2, sm: 2.5 },
                      py: { xs: 1.5, sm: 2 },
                      pb: { xs: 'calc(12px + env(safe-area-inset-bottom, 0px))', sm: 2 },
                      '&:last-child': {
                        pb: { xs: 'calc(12px + env(safe-area-inset-bottom, 0px))', sm: 2 },
                      },
                    }}
                  >
                    <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', width: '100%' }}>
                      <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        Current value: <strong>${Number(config.min_price).toFixed(2)}</strong> / <strong>{config.max_candidates_per_lane ?? 5}</strong> lane / <strong>{Number(config.max_cloud_results ?? 1000).toLocaleString()}</strong> cap
                      </Typography>
                      <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
                        <Button
                          id="btnSaveConfig"
                          type="submit"
                          variant="contained"
                          color="primary"
                          onClick={handleSaveScreener}
                          disabled={saving}
                          startIcon={saving ? <CircularProgress size={18} color="inherit" /> : <SaveIcon />}
                          sx={{
                            ...ACTION_BUTTON_SX,
                            fontWeight: 700,
                            boxShadow: '0 4px 12px 0 rgba(105, 108, 255, 0.4)',
                            '&:hover': {
                              boxShadow: '0 6px 16px 0 rgba(105, 108, 255, 0.5)',
                            },
                          }}
                        >
                          {saving ? 'Saving...' : 'Save Screener Settings'}
                        </Button>
                        <Button
                          id="btnResetDefaults"
                          type="button"
                          variant="outlined"
                          color="secondary"
                          disabled={saving}
                          startIcon={<RestartAltIcon />}
                          onClick={handleResetScreenerDefaults}
                          sx={ACTION_BUTTON_SX}
                        >
                          Reset Default
                        </Button>
                      </Box>
                    </Box>
                  </CardContent>
                </Card>
              </Box>
            </Grid>

            {/* Sidebar Column (Right - 4.5 col) */}
            <Grid item xs={12} md={5} lg={4.5}>
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                {/* Status Summary Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
                      <Box
                        sx={{
                          width: 38,
                          height: 38,
                          borderRadius: '8px',
                          backgroundColor: sneatTokens.primary.soft,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: sneatTokens.primary.main,
                        }}
                      >
                        <InfoOutlinedIcon sx={{ fontSize: 22 }} />
                      </Box>
                      <Box>
                        <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                          Current Configuration Status
                        </Typography>
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                          Physical stock filtering parameters in L0
                        </Typography>
                      </Box>
                    </Box>

                    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Min Price:
                        </Typography>
                        <Typography id="displayMinPrice" variant="body2" sx={{ fontWeight: 700, color: 'primary.main' }}>
                          ${Number(originalConfig.min_price).toFixed(2)}
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Market Cap Min:
                        </Typography>
                        <Typography id="displayMinMarketCap" variant="body2" sx={{ fontWeight: 700 }}>
                          {formatCurrency(originalConfig.min_market_cap)}
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          ADV20 Min:
                        </Typography>
                        <Typography id="displayMinVolume" variant="body2" sx={{ fontWeight: 700 }}>
                          {Number(originalConfig.min_volume).toLocaleString()} shares
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          RVOL Range:
                        </Typography>
                        <Typography id="displayRvolRange" variant="body2" sx={{ fontWeight: 700 }}>
                          {originalConfig.min_rvol} - {originalConfig.max_rvol}
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Candidates Per Lane:
                        </Typography>
                        <Typography id="displayMaxCandidatesPerLane" variant="body2" sx={{ fontWeight: 700, color: 'primary.main' }}>
                          {originalConfig.max_candidates_per_lane ?? 5} stocks
                        </Typography>
                      </Box>

                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          p: 1.25,
                          borderRadius: 1.5,
                          backgroundColor: 'action.hover',
                        }}
                      >
                        <Typography variant="body2" sx={{ color: 'text.secondary', fontWeight: 500 }}>
                          Cloud Scan Cap:
                        </Typography>
                        <Typography id="displayMaxCloudResults" variant="body2" sx={{ fontWeight: 700, color: 'primary.main' }}>
                          {Number(originalConfig.max_cloud_results ?? 1000).toLocaleString()} stocks
                        </Typography>
                      </Box>

                      <Divider sx={{ my: 0.5 }} />

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                        <Typography variant="caption" sx={{ color: 'text.secondary' }}>Last Updated:</Typography>
                        <Typography variant="caption" sx={{ fontWeight: 600 }}>
                          {formatTimestamp(updatedAt)}
                        </Typography>
                      </Box>

                      <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                        <Typography variant="caption" sx={{ color: 'text.secondary' }}>Updated By:</Typography>
                        <Chip
                          size="small"
                          label={updatedBy || 'system'}
                          sx={{ height: 20, fontSize: '0.7rem', fontWeight: 600, backgroundColor: sneatTokens.primary.soft, color: sneatTokens.primary.main, borderRadius: 1 }}
                        />
                      </Box>
                    </Box>
                  </CardContent>
                </Card>

                {/* Moomoo Quota Safety Notice */}
                <Card
                  sx={{
                    border: '1px solid',
                    borderColor: sneatTokens.primary.main,
                    borderRadius: 2.5,
                    backgroundColor: sneatTokens.primary.soft,
                  }}
                >
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 1 }}>
                      <InfoOutlinedIcon sx={{ color: sneatTokens.primary.main, fontSize: 22 }} />
                      <Typography variant="subtitle2" sx={{ ...CARD_TITLE_SX, color: sneatTokens.primary.main }}>
                        Moomoo OpenAPI K-Line Quota (100 / 30 Days)
                      </Typography>
                    </Box>
                    <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.primary', lineHeight: 1.6 }}>
                      Moomoo broker limits historical K-lines to <strong>100 unique symbols / 30 rolling days</strong>. The maximum ceiling of 20 stocks per lane (40 dual-lane candidates) protects daily quota budget (~4-5 new symbols) against exhaustion.
                    </Typography>
                  </CardContent>
                </Card>

                {/* Hard Bounds Notice */}
                <Card
                  sx={{
                    border: '1px solid',
                    borderColor: sneatTokens.warning.main,
                    borderRadius: 2.5,
                    backgroundColor: sneatTokens.warning.soft,
                  }}
                >
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 1 }}>
                      <SecurityIcon sx={{ color: sneatTokens.warning.main, fontSize: 22 }} />
                      <Typography variant="subtitle2" sx={{ ...CARD_TITLE_SX, color: sneatTokens.warning.main }}>
                        Mandatory Safety Limit ($1.00)
                      </Typography>
                    </Box>
                    <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.primary', lineHeight: 1.6 }}>
                      Based on institutional capital protection standards, the minimum screening price is locked above <strong>$1.00</strong>. Any attempt to set a price &lt; $1.00 will be blocked immediately by backend validation.
                    </Typography>
                  </CardContent>
                </Card>

                {/* Audit History Card */}
                <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
                  <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
                      <Box
                        sx={{
                          width: 38,
                          height: 38,
                          borderRadius: '8px',
                          backgroundColor: sneatTokens.secondary.soft,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: sneatTokens.secondary.main,
                        }}
                      >
                        <HistoryIcon sx={{ fontSize: 22 }} />
                      </Box>
                      <Box>
                        <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                          Change Audit Log
                        </Typography>
                        <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                          SQLite WAL Configuration Modification History
                        </Typography>
                      </Box>
                    </Box>

                    {auditLogs.length === 0 ? (
                      <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.85rem' }}>
                        No configuration changes recorded yet.
                      </Typography>
                    ) : (
                      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, maxHeight: 280, overflowY: 'auto' }}>
                        {auditLogs.slice(0, 8).map((log) => {
                          let parsedNew = {};
                          try {
                            parsedNew = JSON.parse(log.new_values);
                          } catch (e) {}
                          return (
                            <Box
                              key={log.id}
                              sx={{
                                p: 1.25,
                                borderRadius: 1.5,
                                backgroundColor: 'action.hover',
                                fontSize: '0.75rem',
                                borderLeft: '3px solid',
                                borderColor: sneatTokens.primary.main,
                              }}
                            >
                              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 0.5 }}>
                                <Typography variant="caption" sx={{ fontWeight: 700, color: 'primary.main' }}>
                                  {log.user}
                                </Typography>
                                <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                                  {formatTimestamp(log.timestamp)}
                                </Typography>
                              </Box>
                              <Typography variant="caption" sx={{ color: 'text.primary', display: 'block', lineHeight: 1.4 }}>
                                Price: ${parsedNew.min_price} | Cap: {formatCurrency(parsedNew.min_market_cap)} | Vol: {Number(parsedNew.min_volume || 0).toLocaleString()} | RVOL: {parsedNew.min_rvol}-{parsedNew.max_rvol} | Lane: {parsedNew.max_candidates_per_lane || 5} | Cloud Cap: {Number(parsedNew.max_cloud_results ?? 1000).toLocaleString()}
                              </Typography>
                            </Box>
                          );
                        })}
                      </Box>
                    )}
                  </CardContent>
                </Card>
              </Box>
            </Grid>
          </Grid>
        </Box>
      )}
    </Box>
  );
}
