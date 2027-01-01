import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Box,
  Typography,
  Chip,
  Alert,
  Tabs,
  Tab,
  IconButton,
  Select,
  MenuItem,
  FormControl,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogContentText,
  DialogActions,
  Button,
} from '@mui/material';
import TuneIcon from '@mui/icons-material/Tune';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import SettingsIcon from '@mui/icons-material/Settings';
import ViewListIcon from '@mui/icons-material/ViewList';
import HistoryIcon from '@mui/icons-material/History';
import SecurityIcon from '@mui/icons-material/Security';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import SpeedIcon from '@mui/icons-material/Speed';
import VpnKeyIcon from '@mui/icons-material/VpnKey';
import NotificationsActiveIcon from '@mui/icons-material/NotificationsActive';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import { sneatTokens } from '../theme';
import { apiFetch } from '../utils/apiFetch';
import {
  DEFAULT_CONFIG,
  SCREENER_FIELDS,
  CAPITAL_FIELDS,
  DISPLAY_FIELDS,
  RETENTION_FIELDS,
  validateField,
  normalizeEntryTimeNy,
  formatCurrency,
  computeConfigDiff,
} from '../components/settings/settingsUtils';
import { ScreenerTab } from '../components/settings/ScreenerTab';
import { TradingRiskTab } from '../components/settings/TradingRiskTab';
import { GatewayApiTab } from '../components/settings/GatewayApiTab';
import { DisplayTab } from '../components/settings/DisplayTab';
import { DataAuditTab } from '../components/settings/DataAuditTab';

const TAB_HASHES = {
  0: '#/settings?tab=screener',
  1: '#/settings?tab=capital',
  2: '#/settings?tab=opend',
  3: '#/settings?tab=display',
  4: '#/settings?tab=audit',
};

function resolveTabFromHash(hash) {
  const h = String(hash || '');
  if (h.includes('tab=audit') || h.includes('tab=retention') || h.includes('tab=data')) return 4;
  if (h.includes('tab=display') || h.includes('tab=pagination') || h.includes('tab=agent')) return 3;
  if (h.includes('tab=opend') || h.includes('tab=gateway') || h.includes('tab=api') || h.includes('opend')) return 2;
  if (h.includes('tab=capital') || h.includes('tab=risk') || h.includes('tab=modal') || h.includes('capital') || h.includes('risk')) return 1;
  return 0;
}

export function SettingsPage({
  statusData,
  onRefresh,
  initialTab,
  onToggleTradingMode,
  isTogglingTradingMode = false,
}) {
  const getInitialTab = () => {
    if (typeof initialTab === 'number') return initialTab;
    if (typeof window !== 'undefined') return resolveTabFromHash(window.location.hash);
    return 0;
  };

  const [activeTab, setActiveTab] = useState(getInitialTab);
  const [showSubtitle, setShowSubtitle] = useState(false);
  const [pendingTab, setPendingTab] = useState(null);

  const [config, setConfig] = useState(DEFAULT_CONFIG);
  const [originalConfig, setOriginalConfig] = useState(DEFAULT_CONFIG);
  const [updatedAt, setUpdatedAt] = useState(null);
  const [updatedBy, setUpdatedBy] = useState(null);
  const [auditLogs, setAuditLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [togglingTrading, setTogglingTrading] = useState(false);
  const [togglingModeExit, setTogglingModeExit] = useState(false);
  const [togglingScaleIn, setTogglingScaleIn] = useState(false);
  const [tradingEnabled, setTradingEnabled] = useState(true);
  const [errors, setErrors] = useState({});
  const [successMsg, setSuccessMsg] = useState('');
  const [errorMsg, setErrorMsg] = useState('');

  const [finnhubKeyInput, setFinnhubKeyInput] = useState('');
  const [finnhubSaving, setFinnhubSaving] = useState(false);

  const [telegramTokenInput, setTelegramTokenInput] = useState('');
  const [telegramChatIdInput, setTelegramChatIdInput] = useState('');
  const [telegramSaving, setTelegramSaving] = useState(false);
  const [telegramTesting, setTelegramTesting] = useState(false);

  const [retentionStatus, setRetentionStatus] = useState(null);
  const [retentionLoading, setRetentionLoading] = useState(false);
  const [retentionSaving, setRetentionSaving] = useState(false);
  const [retentionRunning, setRetentionRunning] = useState(false);
  const [retentionPreview, setRetentionPreview] = useState(null);
  const [retentionResult, setRetentionResult] = useState(null);

  const currentTradingMode = String(statusData?.trading_mode || config?.trading_mode || 'DAY').toUpperCase();

  const screenerDiffs = useMemo(
    () => computeConfigDiff(originalConfig, config, SCREENER_FIELDS),
    [originalConfig, config]
  );
  const capitalDiffs = useMemo(
    () => computeConfigDiff(originalConfig, config, CAPITAL_FIELDS),
    [originalConfig, config]
  );
  const displayDiffs = useMemo(
    () => computeConfigDiff(originalConfig, config, DISPLAY_FIELDS),
    [originalConfig, config]
  );
  const retentionDiffs = useMemo(
    () => computeConfigDiff(originalConfig, config, RETENTION_FIELDS),
    [originalConfig, config]
  );

  const isTabDirty = useCallback(
    (tabIdx) => {
      if (tabIdx === 0) return screenerDiffs.length > 0;
      if (tabIdx === 1) return capitalDiffs.length > 0;
      if (tabIdx === 3) return displayDiffs.length > 0;
      if (tabIdx === 4) return retentionDiffs.length > 0;
      return false;
    },
    [screenerDiffs, capitalDiffs, displayDiffs, retentionDiffs]
  );

  const commitTabChange = useCallback((newValue) => {
    setActiveTab(newValue);
    setSuccessMsg('');
    setErrorMsg('');
    if (typeof window !== 'undefined' && TAB_HASHES[newValue]) {
      window.location.hash = TAB_HASHES[newValue];
    }
  }, []);

  const handleTabChange = useCallback(
    (event, newValue) => {
      if (newValue === activeTab) return;
      if (isTabDirty(activeTab)) {
        setPendingTab(newValue);
        return;
      }
      commitTabChange(newValue);
    },
    [activeTab, isTabDirty, commitTabChange]
  );

  const handleConfirmDiscardAndSwitch = () => {
    const next = pendingTab;
    setPendingTab(null);
    if (next === null) return;
    setConfig((prev) => {
      const nextCfg = { ...prev };
      const fields =
        activeTab === 0 ? SCREENER_FIELDS :
        activeTab === 1 ? CAPITAL_FIELDS :
        activeTab === 3 ? DISPLAY_FIELDS :
        activeTab === 4 ? RETENTION_FIELDS : [];
      fields.forEach((f) => {
        nextCfg[f] = originalConfig[f];
      });
      return nextCfg;
    });
    setErrors({});
    commitTabChange(next);
  };

  useEffect(() => {
    const checkHashTab = () => {
      if (typeof window === 'undefined') return;
      const hash = window.location.hash || '';
      if (hash.includes('settings') || hash.includes('opend')) {
        setActiveTab(resolveTabFromHash(hash));
      }
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', checkHashTab);
      return () => window.removeEventListener('hashchange', checkHashTab);
    }
  }, []);

  const fetchAuditLogs = useCallback(async () => {
    try {
      const auditRes = await apiFetch('/api/screener/config/audit');
      if (auditRes.ok) {
        const aData = await auditRes.json();
        setAuditLogs(aData.audit || []);
      } else {
        console.warn('[SettingsPage] Failed to refresh audit logs:', auditRes.status);
      }
    } catch (err) {
      console.warn('[SettingsPage] Error refreshing audit logs:', err?.message || err);
    }
  }, []);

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
          const merged = { ...DEFAULT_CONFIG, ...data.config };
          setConfig(merged);
          setOriginalConfig(merged);
          setTelegramChatIdInput(String(merged.telegram_chat_id || ''));
          setTradingEnabled(merged.trading_enabled !== false);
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
    if (activeTab === 4) {
      fetchRetentionStatus();
    }
  }, [activeTab, fetchRetentionStatus]);

  const handleFieldChange = (field, value) => {
    setConfig((prev) => {
      const next = { ...prev, [field]: value };
      const err = validateField(field, value);
      setErrors((prevErrs) => {
        const updated = { ...prevErrs, [field]: err };
        if (field === 'min_rvol' || field === 'max_rvol') {
          const minR = Number(next.min_rvol);
          const maxR = Number(next.max_rvol);
          updated.rvol_cross =
            Number.isFinite(minR) && Number.isFinite(maxR) && minR > maxR
              ? 'Minimum RVOL cannot exceed maximum RVOL.'
              : null;
        }
        if (field === 'entry_start' || field === 'entry_cutoff') {
          const normStart = normalizeEntryTimeNy(String(next.entry_start ?? ''));
          const normCutoff = normalizeEntryTimeNy(String(next.entry_cutoff ?? ''));
          updated.entry_window_cross =
            normStart && normCutoff && normStart >= normCutoff
              ? 'Entry Start must be earlier than Entry Cutoff.'
              : null;
        }
        return updated;
      });
      return next;
    });
    setSuccessMsg('');
  };

  const handlePresetRvol = (minR, maxR) => {
    setConfig((prev) => ({ ...prev, min_rvol: minR, max_rvol: maxR }));
    setErrors((prev) => ({
      ...prev,
      min_rvol: validateField('min_rvol', minR),
      max_rvol: validateField('max_rvol', maxR),
      rvol_cross: minR > maxR ? 'Minimum RVOL cannot exceed maximum RVOL.' : null,
    }));
    setSuccessMsg('');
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
    setErrors({});
    setSuccessMsg('Screener parameters reset to default values. Click Save to apply.');
    setErrorMsg('');
  };

  const handleResetCapitalDefaults = () => {
    setConfig((prev) => ({
      ...prev,
      max_buying_power: DEFAULT_CONFIG.max_buying_power,
      entry_start: DEFAULT_CONFIG.entry_start,
      entry_cutoff: DEFAULT_CONFIG.entry_cutoff,
    }));
    setErrors((prev) => ({
      ...prev,
      max_buying_power: null,
      entry_start: null,
      entry_cutoff: null,
      entry_window_cross: null,
    }));
    setSuccessMsg('Capital ceiling and DAY entry window reset to defaults. Click Save to apply.');
    setErrorMsg('');
  };

  const patchConfig = async (payload, onSuccessMessage) => {
    const res = await apiFetch('/api/screener/config', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    if (data.config) {
      const serverMerged = { ...DEFAULT_CONFIG, ...data.config };
      const patchedKeys = Object.keys(payload);
      if (patchedKeys.includes('finnhub_api_key')) {
        patchedKeys.push('finnhub_configured', 'finnhub_key_masked');
      }
      if (patchedKeys.includes('telegram_bot_token')) {
        patchedKeys.push('telegram_configured', 'telegram_token_masked');
      }
      // Merge only patched keys so unrelated unsaved edits on other cards are preserved.
      const applyPatchedSubset = (prev) => {
        const next = { ...prev };
        for (const k of patchedKeys) {
          if (k === 'finnhub_api_key' || k === 'telegram_bot_token') continue;
          if (Object.prototype.hasOwnProperty.call(serverMerged, k)) {
            next[k] = serverMerged[k];
          }
        }
        return next;
      };
      setConfig(applyPatchedSubset);
      setOriginalConfig(applyPatchedSubset);
      if (data.updated_at !== undefined) setUpdatedAt(data.updated_at);
      if (data.updated_by !== undefined) setUpdatedBy(data.updated_by);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('screener-config-updated', { detail: serverMerged }));
      }
    }
    if (onSuccessMessage) setSuccessMsg(onSuccessMessage);
    await fetchAuditLogs();
    if (onRefresh) onRefresh();
    return data;
  };

  const handleSaveScreener = async (e) => {
    if (e) e.preventDefault();
    setSuccessMsg('');
    setErrorMsg('');

    const newErrors = {};
    SCREENER_FIELDS.forEach((k) => {
      const err = validateField(k, config[k]);
      if (err) newErrors[k] = err;
    });
    if (Number(config.min_rvol) > Number(config.max_rvol)) {
      newErrors.rvol_cross = 'Minimum RVOL cannot exceed maximum RVOL.';
    }
    if (Object.keys(newErrors).length > 0) {
      setErrors((prev) => ({ ...prev, ...newErrors }));
      setErrorMsg(Object.values(newErrors)[0] || 'Please fix invalid values before saving.');
      return;
    }

    try {
      setSaving(true);
      await patchConfig(
        {
          min_price: Number(config.min_price),
          min_market_cap: Number(config.min_market_cap),
          min_volume: Number(config.min_volume),
          min_rvol: Number(config.min_rvol),
          max_rvol: Number(config.max_rvol),
          max_candidates_per_lane: Number(config.max_candidates_per_lane),
          max_cloud_results: Number(config.max_cloud_results),
          scan_interval_seconds: Number(config.scan_interval_seconds ?? 300),
        },
        'Screener settings updated successfully. Next cycle will use these parameters.'
      );
      setErrors({});
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update screener configuration.');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveCapital = async (e) => {
    if (e) e.preventDefault();
    setSuccessMsg('');
    setErrorMsg('');

    const errBp = validateField('max_buying_power', config.max_buying_power);
    const errStart = validateField('entry_start', config.entry_start);
    const errCutoff = validateField('entry_cutoff', config.entry_cutoff);
    const normStart = normalizeEntryTimeNy(String(config.entry_start ?? ''));
    const normCutoff = normalizeEntryTimeNy(String(config.entry_cutoff ?? ''));
    const errWindowCross =
      !errStart && !errCutoff && normStart && normCutoff && normStart >= normCutoff
        ? 'Entry Start must be earlier than Entry Cutoff.'
        : null;
    if (errBp || errStart || errCutoff || errWindowCross) {
      setErrors((prev) => ({
        ...prev,
        max_buying_power: errBp,
        entry_start: errStart,
        entry_cutoff: errCutoff,
        entry_window_cross: errWindowCross,
      }));
      setErrorMsg(errBp || errStart || errCutoff || errWindowCross);
      return;
    }

    try {
      setSaving(true);
      await patchConfig(
        {
          max_buying_power: Number(config.max_buying_power),
          entry_start: normStart,
          entry_cutoff: normCutoff,
        },
        'Capital ceiling and DAY entry window updated successfully.'
      );
      setErrors((prev) => ({
        ...prev,
        max_buying_power: null,
        entry_start: null,
        entry_cutoff: null,
        entry_window_cross: null,
      }));
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update capital ceiling and entry window.');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveDisplay = async () => {
    try {
      setSaving(true);
      setSuccessMsg('');
      setErrorMsg('');
      await patchConfig(
        { agent_orders_per_page: Number(config.agent_orders_per_page || 10) },
        'Pagination configuration saved successfully.'
      );
    } catch (err) {
      setErrorMsg('Error saving pagination configuration: ' + err.message);
    } finally {
      setSaving(false);
    }
  };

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
        const enabledVal = Boolean(data.trading_enabled);
        setTradingEnabled(enabledVal);
        setConfig((prev) => ({ ...prev, trading_enabled: enabledVal }));
        setOriginalConfig((prev) => ({ ...prev, trading_enabled: enabledVal }));
        setSuccessMsg(
          data.message ||
            (enabledVal
              ? 'Trading enabled. L0–L4 pipeline and order execution are active.'
              : 'Trading disabled. All L0–L4 screening, buy, and sell activities are halted.')
        );
        await fetchAuditLogs();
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
      await patchConfig(
        { mode_exit_enforcement_enabled: nextEnabled },
        nextEnabled
          ? 'Mode-specific exit enforcement enabled.'
          : 'Mode-specific exit enforcement disabled.'
      );
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update mode exit enforcement setting.');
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
      await patchConfig(
        { allow_scale_in: nextEnabled },
        nextEnabled
          ? 'Scale-in enabled: pipeline may add to existing held positions.'
          : 'Scale-in disabled: pipeline will not add to existing held positions.'
      );
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update allow_scale_in setting.');
    } finally {
      setTogglingScaleIn(false);
    }
  };

  const handleSettingsToggleTradingMode = async (e) => {
    if (e && e.preventDefault) e.preventDefault();
    const nextMode = currentTradingMode === 'SWING' ? 'DAY' : 'SWING';
    try {
      setSaving(true);
      setErrorMsg('');
      setSuccessMsg('');
      const res = await apiFetch('/api/trading-mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: nextMode }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setSuccessMsg(data.message || `Trading mode successfully switched to ${nextMode}.`);
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new Event('screener-config-updated'));
        }
        if (onRefresh) await onRefresh();
        await fetchAuditLogs();
      } else {
        setErrorMsg(data.error || `Failed to switch trading mode (HTTP ${res.status}).`);
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Network error while switching trading mode.');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveFinnhubKey = async () => {
    setFinnhubSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await patchConfig({ finnhub_api_key: finnhubKeyInput.trim() }, 'Finnhub API key saved.');
      setFinnhubKeyInput('');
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
      await patchConfig({ finnhub_api_key: '' }, 'Finnhub API key cleared.');
      setFinnhubKeyInput('');
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to clear Finnhub API key');
    } finally {
      setFinnhubSaving(false);
    }
  };

  const handleSaveTelegramSettings = async () => {
    setTelegramSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const payload = { telegram_chat_id: telegramChatIdInput.trim() };
      if (telegramTokenInput.trim()) {
        payload.telegram_bot_token = telegramTokenInput.trim();
      }
      const data = await patchConfig(payload, 'Telegram alert settings saved.');
      setTelegramTokenInput('');
      if (data?.config) {
        setTelegramChatIdInput(String(data.config.telegram_chat_id || ''));
      }
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to save Telegram alert settings.');
    } finally {
      setTelegramSaving(false);
    }
  };

  const handleClearTelegramToken = async () => {
    setTelegramSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await patchConfig({ telegram_bot_token: '' }, 'Telegram bot token cleared.');
      setTelegramTokenInput('');
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to clear Telegram bot token.');
    } finally {
      setTelegramSaving(false);
    }
  };

  const handleToggleTelegramEnabled = async (event) => {
    const nextVal = Boolean(event?.target?.checked);
    setTelegramSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await patchConfig(
        { telegram_enabled: nextVal },
        nextVal ? 'Telegram trade alerts enabled.' : 'Telegram trade alerts disabled.'
      );
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to toggle Telegram alerts.');
    } finally {
      setTelegramSaving(false);
    }
  };

  const handleToggleTelegramNotifyEntry = async (event) => {
    const nextVal = Boolean(event?.target?.checked);
    setTelegramSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await patchConfig(
        { telegram_notify_entry: nextVal },
        nextVal ? 'Telegram Entry alerts enabled.' : 'Telegram Entry alerts disabled.'
      );
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to update Telegram Entry preference.');
    } finally {
      setTelegramSaving(false);
    }
  };

  const handleToggleTelegramNotifyExit = async (event) => {
    const nextVal = Boolean(event?.target?.checked);
    setTelegramSaving(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await patchConfig(
        { telegram_notify_exit: nextVal },
        nextVal ? 'Telegram Exit alerts enabled.' : 'Telegram Exit alerts disabled.'
      );
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to update Telegram Exit preference.');
    } finally {
      setTelegramSaving(false);
    }
  };

  const handleTestTelegram = async () => {
    setTelegramTesting(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const res = await apiFetch('/api/telegram/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setSuccessMsg(data.message || 'Test Telegram message sent successfully.');
    } catch (err) {
      setErrorMsg(err?.message || 'Failed to send test Telegram message.');
    } finally {
      setTelegramTesting(false);
    }
  };

  const validateRetentionDays = () => {
    const delibErr = validateField('deliberations_retention_days', config.deliberations_retention_days ?? 14);
    const cyclesErr = validateField('cycles_retention_days', config.cycles_retention_days ?? 30);
    if (delibErr || cyclesErr) {
      setErrors((prev) => ({
        ...prev,
        deliberations_retention_days: delibErr,
        cycles_retention_days: cyclesErr,
      }));
      setErrorMsg(delibErr || cyclesErr);
      return false;
    }
    return true;
  };

  const handleSaveRetentionPolicy = async () => {
    if (!validateRetentionDays()) return;
    try {
      setRetentionSaving(true);
      setErrorMsg('');
      setSuccessMsg('');
      await patchConfig(
        {
          retention_enabled: Boolean(config.retention_enabled),
          deliberations_retention_days: Number(config.deliberations_retention_days ?? 14),
          cycles_retention_days: Number(config.cycles_retention_days ?? 30),
          keep_order_linked_deliberations: config.keep_order_linked_deliberations !== false,
          prune_backup_files: Boolean(config.prune_backup_files),
        },
        'Data retention policy saved.'
      );
      fetchRetentionStatus();
    } catch (err) {
      setErrorMsg('Failed to save data retention policy: ' + err.message);
    } finally {
      setRetentionSaving(false);
    }
  };

  const handlePreviewRetention = async () => {
    if (!validateRetentionDays()) return;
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
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setRetentionPreview(data);
    } catch (err) {
      setErrorMsg('Failed to preview retention cleanup: ' + err.message);
    } finally {
      setRetentionRunning(false);
    }
  };

  const handleRunRetentionCleanup = async () => {
    if (!validateRetentionDays()) return;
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
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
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

  return (
    <Box id="page-settings" sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      {/* Header + Quick-Glance Status Strip */}
      <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 1.5 }}>
        <Box sx={{ width: { xs: '100%', sm: 'auto' } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
            <Typography
              variant="h5"
              sx={{
                fontWeight: 700,
                fontSize: { xs: '1.05rem', sm: '1.35rem' },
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
                System Settings &amp; Gateway
              </Box>
              <Box component="span" sx={{ display: { xs: 'inline', sm: 'none' } }}>
                Settings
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
              fontSize: { xs: '0.8rem', sm: '0.85rem' },
            }}
          >
            Configure L0 screener filters, trading risk guardrails, gateway credentials, display, and data retention.
          </Typography>
        </Box>

        <Box id="settings-status-strip" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
          <Chip
            id="chip-status-trading"
            size="small"
            icon={<PowerSettingsNewIcon sx={{ fontSize: '14px !important' }} />}
            label={`Trading: ${tradingEnabled ? 'ON' : 'OFF'}`}
            clickable
            onClick={() => handleTabChange(null, 1)}
            sx={{
              fontWeight: 700,
              backgroundColor: tradingEnabled ? sneatTokens.success.soft : 'action.hover',
              color: tradingEnabled ? sneatTokens.success.main : 'text.secondary',
              borderRadius: 1.5,
            }}
          />
          <Chip
            id="chip-status-mode"
            size="small"
            icon={<SpeedIcon sx={{ fontSize: '14px !important' }} />}
            label={`Mode: ${currentTradingMode}`}
            clickable
            onClick={() => handleTabChange(null, 1)}
            sx={{
              fontWeight: 700,
              backgroundColor: currentTradingMode === 'SWING' ? sneatTokens.primary.soft : sneatTokens.info.soft,
              color: currentTradingMode === 'SWING' ? sneatTokens.primary.main : sneatTokens.info.main,
              borderRadius: 1.5,
            }}
          />
          <Chip
            id="badgeModalCeilingHeader"
            size="small"
            icon={<AccountBalanceWalletIcon sx={{ fontSize: '14px !important' }} />}
            label={`Cap: ${formatCurrency(originalConfig.max_buying_power ?? 100000)}`}
            clickable
            onClick={() => handleTabChange(null, 1)}
            sx={{
              fontWeight: 700,
              backgroundColor: sneatTokens.success.soft,
              color: sneatTokens.success.main,
              borderRadius: 1.5,
            }}
          />
          <Chip
            id="chip-status-finnhub"
            size="small"
            icon={<VpnKeyIcon sx={{ fontSize: '14px !important' }} />}
            label={config.finnhub_configured ? 'Finnhub: OK' : 'Finnhub: Not Set'}
            clickable
            onClick={() => handleTabChange(null, 2)}
            sx={{
              fontWeight: 700,
              backgroundColor: config.finnhub_configured ? sneatTokens.success.soft : sneatTokens.warning.soft,
              color: config.finnhub_configured ? sneatTokens.success.main : sneatTokens.warning.main,
              borderRadius: 1.5,
            }}
          />
          <Chip
            id="chip-status-telegram"
            size="small"
            icon={<NotificationsActiveIcon sx={{ fontSize: '14px !important' }} />}
            label={`Telegram: ${config.telegram_enabled ? (config.telegram_configured && config.telegram_chat_id ? 'ON' : 'Setup') : 'OFF'}`}
            clickable
            onClick={() => handleTabChange(null, 2)}
            sx={{
              fontWeight: 700,
              backgroundColor: config.telegram_enabled && config.telegram_configured && config.telegram_chat_id
                ? sneatTokens.success.soft
                : config.telegram_enabled
                  ? sneatTokens.warning.soft
                  : 'action.hover',
              color: config.telegram_enabled && config.telegram_configured && config.telegram_chat_id
                ? sneatTokens.success.main
                : config.telegram_enabled
                  ? sneatTokens.warning.main
                  : 'text.secondary',
              borderRadius: 1.5,
            }}
          />
          <Chip
            size="small"
            icon={<SecurityIcon sx={{ fontSize: '14px !important' }} />}
            label="Min Price >= $1.00"
            clickable
            onClick={() => handleTabChange(null, 0)}
            sx={{
              fontWeight: 700,
              backgroundColor: sneatTokens.primary.soft,
              color: sneatTokens.primary.main,
              borderRadius: 1.5,
            }}
          />
        </Box>
      </Box>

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
          <MenuItem value={0}>L0 Screener{screenerDiffs.length > 0 ? ' •' : ''}</MenuItem>
          <MenuItem value={1}>Trading &amp; Risk{capitalDiffs.length > 0 ? ' •' : ''}</MenuItem>
          <MenuItem value={2}>Gateway &amp; API</MenuItem>
          <MenuItem value={3}>Display{displayDiffs.length > 0 ? ' •' : ''}</MenuItem>
          <MenuItem value={4}>Data &amp; Audit{retentionDiffs.length > 0 ? ' •' : ''}</MenuItem>
        </Select>
      </FormControl>

      {/* Desktop 5-Tab Navigation (>= 768px) */}
      <Box sx={{ borderBottom: 1, borderColor: 'divider', display: { xs: 'none', md: 'block' } }}>
        <Tabs
          value={activeTab}
          onChange={handleTabChange}
          aria-label="System settings navigation tabs"
          textColor="primary"
          indicatorColor="primary"
          variant="scrollable"
          scrollButtons="auto"
          sx={{
            '& .MuiTab-root': {
              textTransform: 'none',
              fontWeight: 700,
              fontSize: '0.88rem',
              minHeight: 48,
            },
          }}
        >
          <Tab
            id="tab-screener-config"
            icon={<TuneIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label={`L0 Screener${screenerDiffs.length > 0 ? ' •' : ''}`}
          />
          <Tab
            id="tab-capital-risk"
            icon={<AccountBalanceWalletIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label={`Trading & Risk${capitalDiffs.length > 0 ? ' •' : ''}`}
          />
          <Tab
            id="tab-opend-gateway"
            icon={<SettingsIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label="Gateway & API"
          />
          <Tab
            id="tab-agent-display"
            icon={<ViewListIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label={`Display${displayDiffs.length > 0 ? ' •' : ''}`}
          />
          <Tab
            id="tab-data-audit"
            icon={<HistoryIcon sx={{ fontSize: 18 }} />}
            iconPosition="start"
            label={`Data & Audit${retentionDiffs.length > 0 ? ' •' : ''}`}
          />
        </Tabs>
      </Box>

      {/* Single Page-Level Alert Banner */}
      {successMsg && (
        <Alert
          id="configAlertSuccess"
          severity="success"
          icon={<CheckCircleOutlineIcon fontSize="inherit" />}
          onClose={() => setSuccessMsg('')}
          sx={{ borderRadius: 2, fontWeight: 500 }}
        >
          {successMsg}
        </Alert>
      )}
      {errorMsg && (
        <Alert
          id="configAlertError"
          severity="error"
          onClose={() => setErrorMsg('')}
          sx={{ borderRadius: 2, fontWeight: 500 }}
        >
          {errorMsg}
        </Alert>
      )}

      {/* Active Tab Content */}
      {activeTab === 0 && (
        <ScreenerTab
          config={config}
          originalConfig={originalConfig}
          errors={errors}
          dirtyDiffs={screenerDiffs}
          saving={saving}
          updatedAt={updatedAt}
          updatedBy={updatedBy}
          onFieldChange={handleFieldChange}
          onPresetRvol={handlePresetRvol}
          onSaveScreener={handleSaveScreener}
          onResetDefaults={handleResetScreenerDefaults}
        />
      )}

      {activeTab === 1 && (
        <TradingRiskTab
          config={config}
          originalConfig={originalConfig}
          errors={errors}
          dirtyDiffs={capitalDiffs}
          loading={loading}
          saving={saving}
          updatedAt={updatedAt}
          updatedBy={updatedBy}
          tradingEnabled={tradingEnabled}
          togglingTrading={togglingTrading}
          togglingModeExit={togglingModeExit}
          togglingScaleIn={togglingScaleIn}
          currentTradingMode={currentTradingMode}
          isTogglingTradingMode={isTogglingTradingMode}
          onFieldChange={handleFieldChange}
          onToggleTradingEnabled={handleToggleTradingEnabled}
          onToggleTradingMode={handleSettingsToggleTradingMode}
          onToggleModeExitEnforcement={handleToggleModeExitEnforcement}
          onToggleAllowScaleIn={handleToggleAllowScaleIn}
          onSaveCapital={handleSaveCapital}
          onResetCapitalDefaults={handleResetCapitalDefaults}
        />
      )}

      {activeTab === 2 && (
        <GatewayApiTab
          statusData={statusData}
          onRefresh={onRefresh}
          config={config}
          finnhubKeyInput={finnhubKeyInput}
          setFinnhubKeyInput={setFinnhubKeyInput}
          finnhubSaving={finnhubSaving}
          onSaveFinnhubKey={handleSaveFinnhubKey}
          onClearFinnhubKey={handleClearFinnhubKey}
          telegramTokenInput={telegramTokenInput}
          setTelegramTokenInput={setTelegramTokenInput}
          telegramChatIdInput={telegramChatIdInput}
          setTelegramChatIdInput={setTelegramChatIdInput}
          telegramSaving={telegramSaving}
          telegramTesting={telegramTesting}
          onToggleTelegramEnabled={handleToggleTelegramEnabled}
          onToggleTelegramNotifyEntry={handleToggleTelegramNotifyEntry}
          onToggleTelegramNotifyExit={handleToggleTelegramNotifyExit}
          onSaveTelegramSettings={handleSaveTelegramSettings}
          onClearTelegramToken={handleClearTelegramToken}
          onTestTelegram={handleTestTelegram}
        />
      )}

      {activeTab === 3 && (
        <DisplayTab
          config={config}
          setConfig={setConfig}
          dirtyDiffs={displayDiffs}
          saving={saving}
          onSaveDisplay={handleSaveDisplay}
        />
      )}

      {activeTab === 4 && (
        <DataAuditTab
          config={config}
          setConfig={setConfig}
          errors={errors}
          onFieldChange={handleFieldChange}
          dirtyRetentionDiffs={retentionDiffs}
          retentionStatus={retentionStatus}
          retentionLoading={retentionLoading}
          retentionSaving={retentionSaving}
          retentionRunning={retentionRunning}
          retentionPreview={retentionPreview}
          retentionResult={retentionResult}
          onFetchRetentionStatus={fetchRetentionStatus}
          onSaveRetentionPolicy={handleSaveRetentionPolicy}
          onPreviewRetention={handlePreviewRetention}
          onRunRetentionCleanup={handleRunRetentionCleanup}
          auditLogs={auditLogs}
        />
      )}

      {/* Unsaved Changes Confirmation Dialog */}
      <Dialog
        id="dialog-unsaved-changes"
        open={pendingTab !== null}
        onClose={() => setPendingTab(null)}
        maxWidth="xs"
        fullWidth
      >
        <DialogTitle sx={{ fontWeight: 700 }}>Discard Unsaved Changes?</DialogTitle>
        <DialogContent>
          <DialogContentText variant="body2">
            You have unsaved edits on this tab. Switching tabs will discard those changes.
          </DialogContentText>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button id="btn-unsaved-stay" onClick={() => setPendingTab(null)} variant="outlined">
            Stay Here
          </Button>
          <Button id="btn-unsaved-discard" onClick={handleConfirmDiscardAndSwitch} variant="contained" color="warning">
            Discard &amp; Switch
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
