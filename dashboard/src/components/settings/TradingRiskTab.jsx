import React from 'react';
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
  Paper,
  Switch,
  FormControlLabel,
  Card,
  CardContent,
} from '@mui/material';
import PowerSettingsNewIcon from '@mui/icons-material/PowerSettingsNew';
import SaveIcon from '@mui/icons-material/Save';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import SecurityIcon from '@mui/icons-material/Security';
import SpeedIcon from '@mui/icons-material/Speed';
import ScheduleIcon from '@mui/icons-material/Schedule';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import { sneatTokens } from '../../theme';
import { formatIntervalLabel } from '../../utils/timeFormat';
import {
  CARD_TITLE_SX,
  SUBHEADER_SX,
  HELPER_LABEL_SX,
  ACTION_BUTTON_SX,
  PRESET_GROUP_SX,
  PRESET_CHIP_SX,
  formatCurrency,
  formatTimestamp,
  normalizeEntryTimeNy,
} from './settingsUtils';

export function TradingRiskTab({
  config,
  originalConfig,
  errors,
  dirtyDiffs = [],
  loading,
  saving,
  updatedAt,
  updatedBy,
  tradingEnabled,
  togglingTrading,
  togglingModeExit,
  togglingScaleIn,
  currentTradingMode,
  isTogglingTradingMode,
  onFieldChange,
  onToggleTradingEnabled,
  onToggleTradingMode,
  onToggleModeExitEnforcement,
  onToggleAllowScaleIn,
  onSaveCapital,
  onResetCapitalDefaults,
}) {
  const isDirty = dirtyDiffs.length > 0;
  const maxBuyingPowerNum = Number(config.max_buying_power ?? 100000);
  const maxRiskPerTrade = Number.isFinite(maxBuyingPowerNum) ? maxBuyingPowerNum * 0.01 : 0;
  const savedRiskLimit = formatCurrency(Number(originalConfig.max_buying_power ?? 100000) * 0.01);

  return (
    <Box id="tab-panel-capital" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
      <Grid container spacing={2.5}>
        <Grid item xs={12} lg={8}>
          <Box component="form" noValidate onSubmit={onSaveCapital} sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
            {/* Master Trading On/Off Control */}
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
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, minWidth: 0 }}>
                    <Box
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '10px',
                        backgroundColor: tradingEnabled ? 'rgba(40, 199, 111, 0.16)' : 'rgba(133, 146, 163, 0.18)',
                        color: tradingEnabled ? 'var(--mm-gain)' : 'var(--mm-text-secondary)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        flexShrink: 0,
                      }}
                    >
                      <PowerSettingsNewIcon sx={{ fontSize: 22 }} />
                    </Box>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', minWidth: 0 }}>
                      <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                        Master Trading Switch (L0–L4)
                      </Typography>
                      <Chip
                        id="chip-trading-enabled-status"
                        size="small"
                        label={tradingEnabled ? 'TRADING: ON (ACTIVE)' : 'TRADING: OFF (DISABLED)'}
                        sx={{
                          fontWeight: 700,
                          fontSize: '0.72rem',
                          backgroundColor: tradingEnabled ? 'rgba(40, 199, 111, 0.18)' : 'rgba(133, 146, 163, 0.22)',
                          color: tradingEnabled ? '#1f9d57' : '#5f6b7a',
                        }}
                      />
                      <Chip size="small" variant="outlined" label="Auto-Save · Immediate" sx={{ height: 22, fontSize: '0.68rem', fontWeight: 600 }} />
                    </Box>
                  </Box>

                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexShrink: 0 }}>
                    <Typography variant="body2" sx={{ fontWeight: 700, color: tradingEnabled ? 'var(--mm-gain)' : 'var(--mm-text-secondary)' }}>
                      {tradingEnabled ? 'ON' : 'OFF'}
                    </Typography>
                    <Switch
                      id="switch-trading-enabled"
                      checked={tradingEnabled}
                      disabled={loading || togglingTrading}
                      onChange={onToggleTradingEnabled}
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
                        '& .MuiSwitch-thumb': { width: 26, height: 26, backgroundColor: '#ffffff' },
                        '& .MuiSwitch-track': { borderRadius: 17, backgroundColor: 'var(--mm-text-secondary)', opacity: 1 },
                      }}
                    />
                  </Box>
                </Box>

                <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: tradingEnabled ? 'success.main' : 'text.secondary', display: 'block', mt: 1 }}>
                  {tradingEnabled
                    ? 'Active: L0 screener, L1–L4 agent pipeline, buy orders, and exit orders run normally.'
                    : 'Paused: All L0–L4 screening, buy, sell, and automated trading activities are halted.'}
                </Typography>

                {!tradingEnabled && (
                  <Alert id="alert-trading-disabled" severity="warning" sx={{ mt: 1.5, borderRadius: 2 }}>
                    Trading is currently OFF until switched back ON.
                  </Alert>
                )}
              </CardContent>
            </Card>

            {/* Active Trading Mode */}
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 1.5, mb: 2 }}>
                  <Box sx={{ display: 'flex', gap: 1.25, alignItems: 'center' }}>
                    <Box
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '10px',
                        backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.16)' : 'rgba(3, 195, 236, 0.16)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: currentTradingMode === 'SWING' ? sneatTokens.primary.main : sneatTokens.info.main,
                        flexShrink: 0,
                      }}
                    >
                      <SpeedIcon sx={{ fontSize: 22 }} />
                    </Box>
                    <Box>
                      <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                        Active Trading Mode
                      </Typography>
                      <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                        Switch between Intraday (DAY) and Multi-Day (SWING)
                      </Typography>
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                    <Chip size="small" variant="outlined" label="Auto-Save · Immediate" sx={{ height: 22, fontSize: '0.68rem', fontWeight: 600 }} />
                    <Chip
                      id="chip-settings-trading-mode"
                      label={currentTradingMode === 'SWING' ? 'MODE: SWING (MULTI-DAY)' : 'MODE: DAY (INTRADAY)'}
                      sx={{
                        backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.16)' : 'rgba(3, 195, 236, 0.16)',
                        color: currentTradingMode === 'SWING' ? sneatTokens.primary.main : sneatTokens.info.main,
                        fontWeight: 700,
                        fontSize: '0.74rem',
                        height: 26,
                      }}
                    />
                  </Box>
                </Box>

                <Grid container spacing={1.5} sx={{ mb: 2 }}>
                  <Grid item xs={12} sm={6}>
                    <Paper
                      variant="outlined"
                      sx={{
                        p: 1.75,
                        borderRadius: 2,
                        borderColor: currentTradingMode === 'DAY' ? sneatTokens.info.main : 'divider',
                        backgroundColor: currentTradingMode === 'DAY' ? 'rgba(3, 195, 236, 0.04)' : 'transparent',
                      }}
                    >
                      <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, color: sneatTokens.info.main, mb: 0.5 }}>
                        DAY Mode (Intraday)
                      </Typography>
                      <Typography variant="body2" sx={{ fontSize: '0.78rem', color: 'text.secondary' }}>
                        &bull; Risk: 1.0% equity per trade (Max {savedRiskLimit})<br />
                        &bull; Cycle: Every {formatIntervalLabel(Number(originalConfig.scan_interval_seconds) || 300)} during active market<br />
                        &bull; Close: 15:50 NY square-off (when enforcement ON)
                      </Typography>
                    </Paper>
                  </Grid>
                  <Grid item xs={12} sm={6}>
                    <Paper
                      variant="outlined"
                      sx={{
                        p: 1.75,
                        borderRadius: 2,
                        borderColor: currentTradingMode === 'SWING' ? sneatTokens.primary.main : 'divider',
                        backgroundColor: currentTradingMode === 'SWING' ? 'rgba(105, 108, 255, 0.04)' : 'transparent',
                      }}
                    >
                      <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, color: sneatTokens.primary.main, mb: 0.5 }}>
                        SWING Mode (Multi-Day)
                      </Typography>
                      <Typography variant="body2" sx={{ fontSize: '0.78rem', color: 'text.secondary' }}>
                        &bull; Risk: 1.0% equity per trade (Max {savedRiskLimit})<br />
                        &bull; Cycle: 4H / Daily (09:00, 13:00, 16:30 NY) + 1H check<br />
                        &bull; Hold: Multi-day holding with trailing stop
                      </Typography>
                    </Paper>
                  </Grid>
                </Grid>

                <Divider sx={{ my: 1.5 }} />

                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 2 }}>
                  <Box>
                    <FormControlLabel
                      control={
                        <Switch
                          id="switch-mode-exit-enforcement"
                          checked={Boolean(config.mode_exit_enforcement_enabled)}
                          onChange={onToggleModeExitEnforcement}
                          disabled={togglingModeExit || saving}
                          color="primary"
                        />
                      }
                      label={<Typography variant="body2" sx={SUBHEADER_SX}>Enforce Mode-Specific Exit Rules (DAY / SWING)</Typography>}
                    />
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block', pl: 6 }}>
                      {config.mode_exit_enforcement_enabled
                        ? 'Enabled: DAY 15:50 NY EOD close (2.0x R:R); SWING overnight hold & 3.0x R:R.'
                        : 'Disabled: Legacy mode-agnostic exit behavior (no 15:50 NY time-exit).'}
                    </Typography>

                    <FormControlLabel
                      sx={{ mt: 1 }}
                      control={
                        <Switch
                          id="switch-allow-scale-in"
                          checked={config.allow_scale_in !== false}
                          onChange={onToggleAllowScaleIn}
                          disabled={togglingScaleIn || saving}
                          color="primary"
                        />
                      }
                      label={<Typography variant="body2" sx={SUBHEADER_SX}>Allow Scale-In on Held Positions</Typography>}
                    />
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block', pl: 6 }}>
                      {config.allow_scale_in !== false
                        ? 'Enabled: Pipeline may add shares to an already held position.'
                        : 'Disabled: Blocks scale-in BUY signals for held symbols.'}
                    </Typography>
                  </Box>

                  <Button
                    id="btn-settings-toggle-trading-mode"
                    type="button"
                    variant="contained"
                    disabled={isTogglingTradingMode || saving}
                    onClick={onToggleTradingMode}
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

            {/* Maximum Capital Ceiling */}
            <Card sx={{ border: '1px solid', borderColor: isDirty ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
              <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
                  <Box sx={{ display: 'flex', gap: 1.25, alignItems: 'center' }}>
                    <Box
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '10px',
                        backgroundColor: sneatTokens.success.soft,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: sneatTokens.success.main,
                        flexShrink: 0,
                      }}
                    >
                      <AccountBalanceWalletIcon sx={{ fontSize: 22 }} />
                    </Box>
                    <Box>
                      <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                        Maximum Capital Ceiling (Limit Buying Power)
                      </Typography>
                      <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                        Effective capital cap for Haziq (L2) sizing and Danial (L3) risk audit
                      </Typography>
                    </Box>
                  </Box>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                    {isDirty && (
                      <Chip size="small" color="warning" label="Unsaved" sx={{ fontWeight: 700, height: 22, fontSize: '0.7rem' }} />
                    )}
                    <Chip size="small" variant="outlined" label="Immediate" sx={{ height: 22, fontSize: '0.68rem', fontWeight: 600 }} />
                    <Chip
                      size="small"
                      label={formatCurrency(config.max_buying_power ?? 100000)}
                      sx={{ fontWeight: 700, height: 22, fontSize: '0.72rem', backgroundColor: 'action.hover', borderRadius: 1.5 }}
                    />
                  </Box>
                </Box>

                <TextField
                  id="inputMaxBuyingPower"
                  name="max_buying_power"
                  fullWidth
                  size="small"
                  type="number"
                  value={config.max_buying_power ?? 100000}
                  onChange={(e) => onFieldChange('max_buying_power', e.target.value)}
                  error={Boolean(errors.max_buying_power)}
                  helperText={
                    errors.max_buying_power ||
                    `1% max risk / trade ≈ ${formatCurrency(maxRiskPerTrade)} · Range: $50.00 – $100M.`
                  }
                  FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                  InputProps={{
                    startAdornment: <InputAdornment position="start">$</InputAdornment>,
                    endAdornment: <InputAdornment position="end">USD</InputAdornment>,
                    inputProps: { min: 50.0, max: 100000000.0, step: 50.0 },
                  }}
                />

                <Box sx={{ ...PRESET_GROUP_SX, mt: 1.25 }}>
                  <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.25 }}>
                    Presets:
                  </Typography>
                  {[
                    { label: '$10,000', val: 10000 },
                    { label: '$25,000 (PDT)', val: 25000 },
                    { label: '$50,000', val: 50000 },
                    { label: '$100,000 (Default)', val: 100000 },
                    { label: '$500,000', val: 500000 },
                  ].map((p) => {
                    const active = Number(config.max_buying_power) === p.val;
                    return (
                      <Chip
                        key={p.label}
                        label={p.label}
                        clickable
                        variant={active ? 'filled' : 'outlined'}
                        color={active ? 'primary' : 'default'}
                        onClick={() => onFieldChange('max_buying_power', p.val)}
                        sx={PRESET_CHIP_SX}
                      />
                    );
                  })}
                </Box>
              </CardContent>
            </Card>

            {/* DAY Entry Window (NY) */}
            <Card
              id="card-entry-window"
              sx={{
                border: '1px solid',
                borderColor: (errors.entry_start || errors.entry_cutoff || errors.entry_window_cross) ? 'error.main' : isDirty ? 'warning.main' : 'divider',
                borderRadius: 2.5,
              }}
            >
              <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 1.5, mb: 1.5 }}>
                  <Box sx={{ display: 'flex', gap: 1.25, alignItems: 'center' }}>
                    <Box
                      sx={{
                        width: 40,
                        height: 40,
                        borderRadius: '10px',
                        backgroundColor: 'rgba(3, 195, 236, 0.16)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        color: sneatTokens.info.main,
                        flexShrink: 0,
                      }}
                    >
                      <ScheduleIcon sx={{ fontSize: 22 }} />
                    </Box>
                    <Box>
                      <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                        DAY Entry Window (NY Time)
                      </Typography>
                      <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                        Live Rule 6 DAY BUY window &amp; default Backtest window (half-days clamped to EOD − 60m)
                      </Typography>
                    </Box>
                  </Box>
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`${config.entry_start || '09:45:00'} – ${config.entry_cutoff || '14:45:00'} NY`}
                    sx={{ fontWeight: 700, height: 22, fontSize: '0.72rem' }}
                  />
                </Box>

                <Grid container spacing={1.5}>
                  <Grid item xs={12} sm={6}>
                    <TextField
                      id="inputEntryStart"
                      name="entry_start"
                      label="Entry Start (NY)"
                      fullWidth
                      size="small"
                      placeholder="09:45:00"
                      value={config.entry_start ?? '09:45:00'}
                      onChange={(e) => onFieldChange('entry_start', e.target.value)}
                      error={Boolean(errors.entry_start || errors.entry_window_cross)}
                      helperText={errors.entry_start || 'HH:MM or HH:MM:SS (09:30:00 – 15:50:00 NY)'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                    />
                  </Grid>
                  <Grid item xs={12} sm={6}>
                    <TextField
                      id="inputEntryCutoff"
                      name="entry_cutoff"
                      label="Entry Cutoff (NY)"
                      fullWidth
                      size="small"
                      placeholder="14:45:00"
                      value={config.entry_cutoff ?? '14:45:00'}
                      onChange={(e) => onFieldChange('entry_cutoff', e.target.value)}
                      error={Boolean(errors.entry_cutoff || errors.entry_window_cross)}
                      helperText={errors.entry_cutoff || errors.entry_window_cross || 'Live DAY capped at min(cutoff, EOD − 60m)'}
                      FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                    />
                  </Grid>
                </Grid>

                <Box sx={{ ...PRESET_GROUP_SX, mt: 1.25 }}>
                  <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.25 }}>
                    Presets:
                  </Typography>
                  {[
                    { label: '09:45 – 14:45 (Default)', start: '09:45:00', cutoff: '14:45:00' },
                    { label: '09:45 – 12:00 (Morning)', start: '09:45:00', cutoff: '12:00:00' },
                    { label: '10:00 – 14:30 (Avoid Open)', start: '10:00:00', cutoff: '14:30:00' },
                  ].map((p) => {
                    const curStart = normalizeEntryTimeNy(String(config.entry_start || '')) || String(config.entry_start || '');
                    const curCutoff = normalizeEntryTimeNy(String(config.entry_cutoff || '')) || String(config.entry_cutoff || '');
                    const active = curStart === p.start && curCutoff === p.cutoff;
                    return (
                      <Chip
                        key={p.label}
                        label={p.label}
                        clickable
                        variant={active ? 'filled' : 'outlined'}
                        color={active ? 'primary' : 'default'}
                        onClick={() => {
                          onFieldChange('entry_start', p.start);
                          onFieldChange('entry_cutoff', p.cutoff);
                        }}
                        sx={PRESET_CHIP_SX}
                      />
                    );
                  })}
                </Box>
              </CardContent>
            </Card>

            {/* Action Bar */}
            <Card
              id="card-capital-actions"
              sx={{
                position: { xs: 'sticky', md: 'static' },
                bottom: 0,
                zIndex: 1050,
                border: '1px solid',
                borderColor: isDirty ? 'warning.main' : 'divider',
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
                  <Box>
                    {isDirty ? (
                      <Typography id="capital-diff-summary" variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'warning.main', fontWeight: 600 }}>
                        Unsaved: {dirtyDiffs.map((d) => `${d.label} ${d.from} → ${d.to}`).join(' · ')}
                      </Typography>
                    ) : (
                      <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        Saved ceiling: <strong>{formatCurrency(originalConfig.max_buying_power ?? 100000)}</strong> &middot; Window: <strong>{originalConfig.entry_start || '09:45:00'}–{originalConfig.entry_cutoff || '14:45:00'} NY</strong>
                      </Typography>
                    )}
                  </Box>
                  <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
                    <Button
                      id="btnSaveCapitalConfig"
                      type="submit"
                      variant="contained"
                      color="primary"
                      disabled={saving || !isDirty}
                      startIcon={saving ? <CircularProgress size={18} color="inherit" /> : <SaveIcon />}
                      sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
                    >
                      {saving ? 'Saving...' : 'Save Capital & Window'}
                    </Button>
                    <Button
                      id="btnResetCapitalDefaults"
                      type="button"
                      variant="outlined"
                      color="secondary"
                      disabled={saving}
                      startIcon={<RestartAltIcon />}
                      onClick={onResetCapitalDefaults}
                      sx={ACTION_BUTTON_SX}
                    >
                      Reset Defaults
                    </Button>
                  </Box>
                </Box>
              </CardContent>
            </Card>
          </Box>
        </Grid>

        {/* Right Summary Sidebar */}
        <Grid item xs={12} lg={4}>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
              <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 2 }}>
                  <Box
                    sx={{
                      width: 36,
                      height: 36,
                      borderRadius: '8px',
                      backgroundColor: sneatTokens.success.soft,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: sneatTokens.success.main,
                    }}
                  >
                    <AccountBalanceWalletIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Box>
                    <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                      Capital &amp; Risk Status
                    </Typography>
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                      Live allocation guardrails
                    </Typography>
                  </Box>
                </Box>

                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 1.25, py: 1, borderRadius: 1.5, backgroundColor: 'action.hover' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>Capital Ceiling:</Typography>
                    <Typography id="displayMaxBuyingPower" variant="body2" sx={{ fontWeight: 700, color: 'success.main' }}>
                      {formatCurrency(originalConfig.max_buying_power ?? 100000)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 1.25, py: 1, borderRadius: 1.5, backgroundColor: 'action.hover' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>1% Max Risk / Trade:</Typography>
                    <Typography variant="body2" sx={{ fontWeight: 700 }}>
                      {formatCurrency((Number(originalConfig.max_buying_power ?? 100000)) * 0.01)}
                    </Typography>
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 1.25, py: 1, borderRadius: 1.5, backgroundColor: 'action.hover' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>Enforcement:</Typography>
                    <Chip
                      size="small"
                      label="Active (Live WAL Sync)"
                      sx={{ height: 22, fontSize: '0.7rem', fontWeight: 700, backgroundColor: sneatTokens.success.soft, color: sneatTokens.success.main }}
                    />
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 1.25, py: 1, borderRadius: 1.5, backgroundColor: 'action.hover' }}>
                    <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.8rem' }}>Bounds (BVA):</Typography>
                    <Typography variant="body2" sx={{ fontWeight: 600, fontSize: '0.8rem' }}>$50 – $100M</Typography>
                  </Box>

                  <Divider sx={{ my: 0.5 }} />

                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary' }}>Last Updated:</Typography>
                    <Typography variant="caption" sx={{ fontWeight: 600 }}>{formatTimestamp(updatedAt)}</Typography>
                  </Box>
                  <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', px: 0.5 }}>
                    <Typography variant="caption" sx={{ color: 'text.secondary' }}>Updated By:</Typography>
                    <Chip
                      size="small"
                      label={updatedBy || 'system'}
                      sx={{ height: 20, fontSize: '0.7rem', fontWeight: 600, backgroundColor: sneatTokens.primary.soft, color: sneatTokens.primary.main }}
                    />
                  </Box>
                </Box>
              </CardContent>
            </Card>

            <Card sx={{ border: '1px solid', borderColor: sneatTokens.info.main, borderRadius: 2.5, backgroundColor: sneatTokens.info.soft }}>
              <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
                  <SecurityIcon sx={{ color: sneatTokens.info.main, fontSize: 18 }} />
                  <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.info.main }}>
                    Broker Account Air Gap
                  </Typography>
                </Box>
                <Typography variant="caption" sx={{ color: 'text.primary', lineHeight: 1.5, display: 'block' }}>
                  Caps bot exposure independent of real cash or margin balances on Moomoo OpenAPI.
                </Typography>
              </CardContent>
            </Card>
          </Box>
        </Grid>
      </Grid>
    </Box>
  );
}
