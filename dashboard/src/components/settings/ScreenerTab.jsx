import React from 'react';
import {
  Box,
  Typography,
  Grid,
  TextField,
  Button,
  Chip,
  CircularProgress,
  Divider,
  InputAdornment,
  Card,
  CardContent,
} from '@mui/material';
import SaveIcon from '@mui/icons-material/Save';
import RestartAltIcon from '@mui/icons-material/RestartAlt';
import SecurityIcon from '@mui/icons-material/Security';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import AttachMoneyIcon from '@mui/icons-material/AttachMoney';
import AccountBalanceIcon from '@mui/icons-material/AccountBalance';
import BarChartIcon from '@mui/icons-material/BarChart';
import SpeedIcon from '@mui/icons-material/Speed';
import LayersIcon from '@mui/icons-material/Layers';
import TuneIcon from '@mui/icons-material/Tune';
import ScheduleIcon from '@mui/icons-material/Schedule';
import { sneatTokens } from '../../theme';
import {
  CARD_TITLE_SX,
  SUBHEADER_SX,
  HELPER_LABEL_SX,
  ACTION_BUTTON_SX,
  PRESET_GROUP_SX,
  PRESET_CHIP_SX,
  formatCurrency,
  formatCompactNumber,
  formatTimestamp,
} from './settingsUtils';

function ParamCardHeader({ icon, title, subtitle, valueLabel, isDirty, timing = 'Next Scan' }) {
  return (
    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', mb: 1.5, gap: 1.25, flexWrap: 'wrap' }}>
      <Box sx={{ display: 'flex', gap: 1.25, alignItems: 'center', minWidth: 0 }}>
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
          {icon}
        </Box>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, color: 'text.primary' }}>
            {title}
          </Typography>
          <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
            {subtitle}
          </Typography>
        </Box>
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
        {isDirty && (
          <Chip size="small" color="warning" label="Unsaved" sx={{ fontWeight: 700, height: 22, fontSize: '0.7rem' }} />
        )}
        <Chip
          size="small"
          variant="outlined"
          label={timing}
          sx={{ fontWeight: 600, height: 22, fontSize: '0.68rem' }}
        />
        <Chip
          size="small"
          label={valueLabel}
          sx={{ fontWeight: 700, height: 22, fontSize: '0.72rem', backgroundColor: 'action.hover', borderRadius: 1.5 }}
        />
      </Box>
    </Box>
  );
}

function PresetRow({ label, presets, isMatch, onSelect }) {
  return (
    <Box sx={{ ...PRESET_GROUP_SX, mt: 1.25 }}>
      <Typography variant="caption" sx={{ ...SUBHEADER_SX, color: 'text.secondary', mr: 0.25 }}>
        {label}:
      </Typography>
      {presets.map((p) => {
        const active = isMatch(p);
        return (
          <Chip
            key={p.id || p.label}
            id={p.id}
            label={p.label}
            clickable
            variant={active ? 'filled' : 'outlined'}
            color={active ? 'primary' : 'default'}
            onClick={() => onSelect(p)}
            sx={PRESET_CHIP_SX}
          />
        );
      })}
    </Box>
  );
}

export function ScreenerTab({
  config,
  originalConfig,
  errors,
  dirtyDiffs = [],
  saving,
  updatedAt,
  updatedBy,
  onFieldChange,
  onPresetRvol,
  onSaveScreener,
  onResetDefaults,
}) {
  const dirtySet = new Set(dirtyDiffs.map((d) => d.field));
  const isDirty = dirtyDiffs.length > 0;
  const maxLane = Number(config.max_candidates_per_lane ?? 5);
  const scanInterval = Number(config.scan_interval_seconds ?? 300);

  const isPricePreset = (v) => Number(config.min_price) === v;
  const isCapPreset = (v) => Number(config.min_market_cap) === v;
  const isVolPreset = (v) => Number(config.min_volume) === v;
  const isRvolPreset = (p) => Number(config.min_rvol) === p.min && Number(config.max_rvol) === p.max;
  const isLanePreset = (v) => Number(config.max_candidates_per_lane) === v;
  const isCloudPreset = (v) => Number(config.max_cloud_results) === v;
  const isIntervalPreset = (v) => Number(config.scan_interval_seconds ?? 300) === v;

  return (
    <Box id="tab-panel-screener" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
      <Grid container spacing={2.5}>
        <Grid item xs={12} lg={8.5}>
          <Box component="form" noValidate onSubmit={onSaveScreener} sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
            {/* Group 1: Price & Liquidity */}
            <Box>
              <Typography variant="overline" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: 0.8, display: 'block', mb: 1 }}>
                Price &amp; Liquidity Filters
              </Typography>
              <Grid container spacing={2}>
                <Grid item xs={12} md={6}>
                  <Card sx={{ height: '100%', border: '1px solid', borderColor: dirtySet.has('min_price') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<AttachMoneyIcon sx={{ fontSize: 20 }} />}
                        title="Min Stock Price"
                        subtitle="Blocks penny stocks below $1.00"
                        valueLabel={`$${Number(config.min_price || 0).toFixed(2)}`}
                        isDirty={dirtySet.has('min_price')}
                      />
                      <TextField
                        id="inputMinPrice"
                        name="min_price"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.min_price}
                        onChange={(e) => onFieldChange('min_price', e.target.value)}
                        error={Boolean(errors.min_price)}
                        helperText={errors.min_price || 'Range: $1.00 – $10,000.00 (Safety lock >= $1.00).'}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          startAdornment: <InputAdornment position="start">$</InputAdornment>,
                          endAdornment: <InputAdornment position="end">USD</InputAdornment>,
                          inputProps: { min: 1.0, max: 10000.0, step: 0.5 },
                        }}
                      />
                      <PresetRow
                        label="Presets"
                        presets={[
                          { label: '$1', val: 1.0 },
                          { label: '$2', val: 2.0 },
                          { label: '$5', val: 5.0 },
                          { label: '$10 (Default)', val: 10.0 },
                          { label: '$15', val: 15.0 },
                        ]}
                        isMatch={(p) => isPricePreset(p.val)}
                        onSelect={(p) => onFieldChange('min_price', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12} md={6}>
                  <Card sx={{ height: '100%', border: '1px solid', borderColor: dirtySet.has('min_market_cap') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<AccountBalanceIcon sx={{ fontSize: 20 }} />}
                        title="Min Market Cap"
                        subtitle="Filters out low-liquidity micro-caps"
                        valueLabel={formatCurrency(config.min_market_cap)}
                        isDirty={dirtySet.has('min_market_cap')}
                      />
                      <TextField
                        id="inputMinMarketCap"
                        name="min_market_cap"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.min_market_cap}
                        onChange={(e) => onFieldChange('min_market_cap', e.target.value)}
                        error={Boolean(errors.min_market_cap)}
                        helperText={errors.min_market_cap || `Formatted: ${formatCurrency(config.min_market_cap)} · Range: $10M – $10T.`}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          startAdornment: <InputAdornment position="start">$</InputAdornment>,
                          endAdornment: <InputAdornment position="end">USD</InputAdornment>,
                          inputProps: { min: 10000000.0, max: 10000000000000.0, step: 100000000.0 },
                        }}
                      />
                      <PresetRow
                        label="Presets"
                        presets={[
                          { label: '$100M', val: 100000000.0 },
                          { label: '$300M', val: 300000000.0 },
                          { label: '$1B (Default)', val: 1000000000.0 },
                          { label: '$2B', val: 2000000000.0 },
                          { label: '$10B', val: 10000000000.0 },
                        ]}
                        isMatch={(p) => isCapPreset(p.val)}
                        onSelect={(p) => onFieldChange('min_market_cap', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12}>
                  <Card sx={{ border: '1px solid', borderColor: dirtySet.has('min_volume') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<BarChartIcon sx={{ fontSize: 20 }} />}
                        title="Min 20-Day Avg Volume (ADV20)"
                        subtitle="Ensures sufficient daily liquidity to minimize slippage"
                        valueLabel={`${formatCompactNumber(config.min_volume)} shares`}
                        isDirty={dirtySet.has('min_volume')}
                      />
                      <TextField
                        id="inputMinVolume"
                        name="min_volume"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.min_volume}
                        onChange={(e) => onFieldChange('min_volume', e.target.value)}
                        error={Boolean(errors.min_volume)}
                        helperText={errors.min_volume || `Formatted: ${Number(config.min_volume || 0).toLocaleString('en-US')} shares/day · Range: 50K – 1B.`}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          endAdornment: <InputAdornment position="end">shares / day</InputAdornment>,
                          inputProps: { min: 50000.0, max: 1000000000.0, step: 50000.0 },
                        }}
                      />
                      <PresetRow
                        label="Presets"
                        presets={[
                          { label: '100K', val: 100000.0 },
                          { label: '500K', val: 500000.0 },
                          { label: '1M (Default)', val: 1000000.0 },
                          { label: '2M', val: 2000000.0 },
                          { label: '5M', val: 5000000.0 },
                        ]}
                        isMatch={(p) => isVolPreset(p.val)}
                        onSelect={(p) => onFieldChange('min_volume', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>
              </Grid>
            </Box>

            {/* Group 2: Volatility & Momentum */}
            <Box>
              <Typography variant="overline" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: 0.8, display: 'block', mb: 1 }}>
                Volatility &amp; Momentum
              </Typography>
              <Card sx={{ border: '1px solid', borderColor: (dirtySet.has('min_rvol') || dirtySet.has('max_rvol')) ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                  <ParamCardHeader
                    icon={<SpeedIcon sx={{ fontSize: 20 }} />}
                    title="Relative Volume Range (RVOL)"
                    subtitle="Tight range selects fewer high-conviction movers; wide range captures broader flow"
                    valueLabel={`${config.min_rvol} – ${config.max_rvol}x`}
                    isDirty={dirtySet.has('min_rvol') || dirtySet.has('max_rvol')}
                  />
                  <Grid container spacing={2}>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        id="inputMinRvol"
                        name="min_rvol"
                        fullWidth
                        size="small"
                        type="number"
                        label="Min RVOL"
                        value={config.min_rvol}
                        onChange={(e) => onFieldChange('min_rvol', e.target.value)}
                        error={Boolean(errors.min_rvol || errors.rvol_cross)}
                        helperText={errors.min_rvol || 'Lower limit (0.0 – 50.0).'}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{ inputProps: { min: 0.0, max: 50.0, step: 0.1 } }}
                      />
                    </Grid>
                    <Grid item xs={12} sm={6}>
                      <TextField
                        id="inputMaxRvol"
                        name="max_rvol"
                        fullWidth
                        size="small"
                        type="number"
                        label="Max RVOL"
                        value={config.max_rvol}
                        onChange={(e) => onFieldChange('max_rvol', e.target.value)}
                        error={Boolean(errors.max_rvol || errors.rvol_cross)}
                        helperText={errors.max_rvol || errors.rvol_cross || 'Upper limit (0.1 – 100.0).'}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{ inputProps: { min: 0.1, max: 100.0, step: 0.5 } }}
                      />
                    </Grid>
                  </Grid>
                  <PresetRow
                    label="Presets"
                    presets={[
                      { label: 'Default (1.3 – 20.0)', min: 1.3, max: 20.0 },
                      { label: 'Standard (0.5 – 20.0)', min: 0.5, max: 20.0 },
                      { label: 'Strong Momentum (1.2 – 25.0)', min: 1.2, max: 25.0 },
                      { label: 'Pure Breakout (2.0 – 30.0)', min: 2.0, max: 30.0 },
                      { label: 'Calm (0.3 – 10.0)', min: 0.3, max: 10.0 },
                    ]}
                    isMatch={isRvolPreset}
                    onSelect={(p) => onPresetRvol(p.min, p.max)}
                  />
                </CardContent>
              </Card>
            </Box>

            {/* Group 3: Pipeline & Quota */}
            <Box>
              <Typography variant="overline" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: 0.8, display: 'block', mb: 1 }}>
                Pipeline &amp; Quota Controls
              </Typography>
              <Grid container spacing={2}>
                <Grid item xs={12} md={6}>
                  <Card sx={{ height: '100%', border: '1px solid', borderColor: dirtySet.has('max_candidates_per_lane') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<LayersIcon sx={{ fontSize: 20 }} />}
                        title="Max Candidates Per Lane"
                        subtitle="Dual-lane Stage 3 K-line enrichment cap"
                        valueLabel={`${maxLane} / lane`}
                        isDirty={dirtySet.has('max_candidates_per_lane')}
                      />
                      <TextField
                        id="inputMaxCandidatesPerLane"
                        name="max_candidates_per_lane"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.max_candidates_per_lane ?? 5}
                        onChange={(e) => onFieldChange('max_candidates_per_lane', e.target.value)}
                        error={Boolean(errors.max_candidates_per_lane)}
                        helperText={
                          errors.max_candidates_per_lane ||
                          `Impact: 2 lanes × ${Number.isFinite(maxLane) ? maxLane : 0} = ${Number.isFinite(maxLane) ? maxLane * 2 : 0} max candidates/scan (Quota: 100 symbols / 30d).`
                        }
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          endAdornment: <InputAdornment position="end">stocks / lane</InputAdornment>,
                          inputProps: { min: 1, max: 20, step: 1 },
                        }}
                      />
                      <PresetRow
                        label="Presets"
                        presets={[
                          { label: 'Conservative (3)', val: 3 },
                          { label: 'Default (5)', val: 5 },
                          { label: 'Aggressive (10)', val: 10 },
                        ]}
                        isMatch={(p) => isLanePreset(p.val)}
                        onSelect={(p) => onFieldChange('max_candidates_per_lane', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12} md={6}>
                  <Card sx={{ height: '100%', border: '1px solid', borderColor: dirtySet.has('max_cloud_results') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<TuneIcon sx={{ fontSize: 20 }} />}
                        title="L0 Cloud Scan Cap"
                        subtitle="Pagination cutoff for Stage 1 stock screen"
                        valueLabel={`${Number(config.max_cloud_results ?? 1000).toLocaleString('en-US')}`}
                        isDirty={dirtySet.has('max_cloud_results')}
                      />
                      <TextField
                        id="inputMaxCloudResults"
                        name="max_cloud_results"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.max_cloud_results ?? 1000}
                        onChange={(e) => onFieldChange('max_cloud_results', e.target.value)}
                        error={Boolean(errors.max_cloud_results)}
                        helperText={errors.max_cloud_results || '200 stocks/page, 0.5s pacing. Range: 100 – 10,000 stocks.'}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          endAdornment: <InputAdornment position="end">stocks</InputAdornment>,
                          inputProps: { min: 100, max: 10000, step: 100 },
                        }}
                      />
                      <PresetRow
                        label="Presets"
                        presets={[
                          { label: '500', val: 500 },
                          { label: '1,000 (Default)', val: 1000 },
                          { label: '2,000', val: 2000 },
                          { label: '5,000', val: 5000 },
                        ]}
                        isMatch={(p) => isCloudPreset(p.val)}
                        onSelect={(p) => onFieldChange('max_cloud_results', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>

                <Grid item xs={12}>
                  <Card id="card-pipeline-scan-interval" sx={{ border: '1px solid', borderColor: dirtySet.has('scan_interval_seconds') ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
                    <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
                      <ParamCardHeader
                        icon={<ScheduleIcon sx={{ fontSize: 20 }} />}
                        title="Pipeline Scan Interval (L0 → L1)"
                        subtitle="Single source of truth for how often L0 scans and triggers L1–L3 analysis"
                        valueLabel={`${scanInterval}s`}
                        isDirty={dirtySet.has('scan_interval_seconds')}
                      />
                      <TextField
                        id="inputScanIntervalSeconds"
                        name="scan_interval_seconds"
                        fullWidth
                        size="small"
                        type="number"
                        value={config.scan_interval_seconds ?? 300}
                        onChange={(e) => onFieldChange('scan_interval_seconds', e.target.value)}
                        error={Boolean(errors.scan_interval_seconds)}
                        helperText={errors.scan_interval_seconds || 'Range: 60 – 3600s. L4 Exit Sentinel stays fixed at 60s.'}
                        FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
                        InputProps={{
                          endAdornment: <InputAdornment position="end">sec</InputAdornment>,
                          inputProps: { min: 60, max: 3600, step: 1 },
                        }}
                      />
                      <PresetRow
                        label="Interval Presets"
                        presets={[
                          { id: 'chip-scan-interval-60', label: '60s', val: 60 },
                          { id: 'chip-scan-interval-120', label: '120s', val: 120 },
                          { id: 'chip-scan-interval-300', label: '300s (Default)', val: 300 },
                          { id: 'chip-scan-interval-600', label: '600s', val: 600 },
                          { id: 'chip-scan-interval-900', label: '900s', val: 900 },
                        ]}
                        isMatch={(p) => isIntervalPreset(p.val)}
                        onSelect={(p) => onFieldChange('scan_interval_seconds', p.val)}
                      />
                    </CardContent>
                  </Card>
                </Grid>
              </Grid>
            </Box>

            {/* Sticky Action Bar */}
            <Card
              id="card-screener-actions"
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
                  <Box sx={{ minWidth: 0 }}>
                    {isDirty ? (
                      <Typography id="screener-diff-summary" variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'warning.main', fontWeight: 600 }}>
                        {dirtyDiffs.length} unsaved change{dirtyDiffs.length > 1 ? 's' : ''}:{' '}
                        {dirtyDiffs.map((d) => `${d.label} ${d.from} → ${d.to}`).join(' · ')}
                      </Typography>
                    ) : (
                      <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                        All screener settings saved · ${Number(config.min_price).toFixed(2)} min · {maxLane}/lane · {scanInterval}s cycle
                      </Typography>
                    )}
                  </Box>
                  <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
                    <Button
                      id="btnSaveConfig"
                      type="submit"
                      variant="contained"
                      color="primary"
                      disabled={saving || !isDirty}
                      startIcon={saving ? <CircularProgress size={18} color="inherit" /> : <SaveIcon />}
                      sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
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
                      onClick={onResetDefaults}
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

        {/* Right Summary Sidebar */}
        <Grid item xs={12} lg={3.5}>
          <Typography variant="overline" sx={{ color: 'text.secondary', fontWeight: 700, letterSpacing: 0.8, display: 'block', mb: 1 }}>
            Runtime Snapshot
          </Typography>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <Card sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
              <CardContent sx={{ p: 2.5, '&:last-child': { pb: 2.5 } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 2 }}>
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
                    }}
                  >
                    <InfoOutlinedIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Box>
                    <Typography variant="subtitle1" sx={CARD_TITLE_SX}>
                      Active L0 Snapshot
                    </Typography>
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                      Saved values in runtime
                    </Typography>
                  </Box>
                </Box>

                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                  {[
                    { id: 'displayMinPrice', label: 'Min Price', val: `$${Number(originalConfig.min_price).toFixed(2)}`, color: 'primary.main' },
                    { id: 'displayMinMarketCap', label: 'Market Cap Min', val: formatCurrency(originalConfig.min_market_cap) },
                    { id: 'displayMinVolume', label: 'ADV20 Min', val: `${formatCompactNumber(originalConfig.min_volume)} shares` },
                    { id: 'displayRvolRange', label: 'RVOL Range', val: `${originalConfig.min_rvol} – ${originalConfig.max_rvol}x` },
                    { id: 'displayMaxCandidatesPerLane', label: 'Candidates / Lane', val: `${originalConfig.max_candidates_per_lane ?? 5} (${(originalConfig.max_candidates_per_lane ?? 5) * 2} max)`, color: 'primary.main' },
                    { id: 'displayMaxCloudResults', label: 'Cloud Scan Cap', val: Number(originalConfig.max_cloud_results ?? 1000).toLocaleString('en-US'), color: 'primary.main' },
                    { id: 'displayScanInterval', label: 'Scan Interval', val: `${originalConfig.scan_interval_seconds ?? 300}s`, color: 'primary.main' },
                  ].map((row) => (
                    <Box
                      key={row.id}
                      sx={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        px: 1.25,
                        py: 1,
                        borderRadius: 1.5,
                        backgroundColor: 'action.hover',
                      }}
                    >
                      <Typography variant="body2" sx={{ color: 'text.secondary', fontSize: '0.8rem', fontWeight: 500 }}>
                        {row.label}
                      </Typography>
                      <Typography id={row.id} variant="body2" sx={{ fontWeight: 700, fontSize: '0.82rem', color: row.color || 'text.primary' }}>
                        {row.val}
                      </Typography>
                    </Box>
                  ))}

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

            <Card sx={{ border: '1px solid', borderColor: sneatTokens.primary.main, borderRadius: 2.5, backgroundColor: sneatTokens.primary.soft }}>
              <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
                  <InfoOutlinedIcon sx={{ color: sneatTokens.primary.main, fontSize: 18 }} />
                  <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.primary.main }}>
                    Moomoo K-Line Quota (100 / 30 Days)
                  </Typography>
                </Box>
                <Typography variant="caption" sx={{ color: 'text.primary', lineHeight: 1.5, display: 'block' }}>
                  Historical K-lines are capped at <strong>100 unique symbols / 30 rolling days</strong>. Dual-lane limit keeps daily usage within budget.
                </Typography>
              </CardContent>
            </Card>

            <Card sx={{ border: '1px solid', borderColor: sneatTokens.warning.main, borderRadius: 2.5, backgroundColor: sneatTokens.warning.soft }}>
              <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.75 }}>
                  <SecurityIcon sx={{ color: sneatTokens.warning.main, fontSize: 18 }} />
                  <Typography variant="subtitle2" sx={{ fontWeight: 700, color: sneatTokens.warning.main }}>
                    Mandatory Safety Limit ($1.00)
                  </Typography>
                </Box>
                <Typography variant="caption" sx={{ color: 'text.primary', lineHeight: 1.5, display: 'block' }}>
                  Prices below <strong>$1.00</strong> are blocked immediately by backend validation to protect capital from penny-stock risk.
                </Typography>
              </CardContent>
            </Card>
          </Box>
        </Grid>
      </Grid>
    </Box>
  );
}
