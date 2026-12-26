import React, { useState, useMemo } from 'react';
import {
  Box,
  Typography,
  Grid,
  TextField,
  Button,
  Chip,
  Alert,
  Paper,
  Switch,
  FormControlLabel,
  Tooltip,
  Card,
  CardContent,
} from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import HistoryIcon from '@mui/icons-material/History';
import StorageIcon from '@mui/icons-material/Storage';
import { sneatTokens } from '../../theme';
import {
  CARD_TITLE_SX,
  HELPER_LABEL_SX,
  ACTION_BUTTON_SX,
  formatBytes,
  formatTimestamp,
  formatAuditDiff,
  getAuditCategory,
} from './settingsUtils';

const AUDIT_FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'screener', label: 'Screener' },
  { key: 'risk', label: 'Risk' },
  { key: 'retention', label: 'Retention' },
  { key: 'api', label: 'API' },
];

export function DataAuditTab({
  config,
  setConfig,
  errors = {},
  onFieldChange,
  dirtyRetentionDiffs = [],
  retentionStatus,
  retentionLoading,
  retentionSaving,
  retentionRunning,
  retentionPreview,
  retentionResult,
  onFetchRetentionStatus,
  onSaveRetentionPolicy,
  onPreviewRetention,
  onRunRetentionCleanup,
  auditLogs = [],
}) {
  const [auditFilter, setAuditFilter] = useState('all');
  const isRetentionDirty = dirtyRetentionDiffs.length > 0;

  const filteredLogs = useMemo(() => {
    if (auditFilter === 'all') return auditLogs;
    return auditLogs.filter((log) => getAuditCategory(log) === auditFilter);
  }, [auditLogs, auditFilter]);

  return (
    <Box id="tab-panel-audit" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
      <Grid container spacing={2.5}>
        <Grid item xs={12}>
          <Card id="card-data-retention-policy" sx={{ border: '1px solid', borderColor: isRetentionDirty ? 'warning.main' : 'divider', borderRadius: 2.5 }}>
            <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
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
                      flexShrink: 0,
                    }}
                  >
                    <StorageIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Box>
                    <Typography variant="h6" sx={CARD_TITLE_SX}>
                      Data Retention Policy
                    </Typography>
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                      Manage growth of <code>agent_activity.sqlite</code> and old backups under <code>shared_data</code>. Scheduled cleanup runs off-hours only.
                    </Typography>
                  </Box>
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  {isRetentionDirty && (
                    <Chip size="small" color="warning" label="Unsaved" sx={{ fontWeight: 700, height: 24 }} />
                  )}
                  <Button
                    id="btn-retention-refresh"
                    variant="outlined"
                    size="small"
                    disabled={retentionLoading}
                    onClick={onFetchRetentionStatus}
                    sx={ACTION_BUTTON_SX}
                  >
                    {retentionLoading ? 'Refreshing...' : 'Refresh Sizes'}
                  </Button>
                </Box>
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
                    error={Boolean(errors.deliberations_retention_days)}
                    helperText={errors.deliberations_retention_days || 'Deletes agent_deliberations reasoning rows older than N days (1–365). Order-linked rows stay protected when enabled below.'}
                    inputProps={{ min: 1, max: 365 }}
                    value={config.deliberations_retention_days ?? 14}
                    onChange={(e) => onFieldChange ? onFieldChange('deliberations_retention_days', e.target.value) : setConfig((prev) => ({ ...prev, deliberations_retention_days: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12} sm={6}>
                  <TextField
                    id="input-cycles-retention-days"
                    fullWidth
                    size="small"
                    type="number"
                    label="Cycles & Backups Retention (days)"
                    error={Boolean(errors.cycles_retention_days)}
                    helperText={errors.cycles_retention_days || 'Deletes simulation_cycles with no remaining deliberations, and expired .bak/.backup files (if pruning is enabled), older than N days (1–365).'}
                    inputProps={{ min: 1, max: 365 }}
                    value={config.cycles_retention_days ?? 30}
                    onChange={(e) => onFieldChange ? onFieldChange('cycles_retention_days', e.target.value) : setConfig((prev) => ({ ...prev, cycles_retention_days: e.target.value }))}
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
                <Button
                  id="btn-save-retention-policy"
                  variant="contained"
                  disabled={retentionSaving || retentionRunning || !isRetentionDirty}
                  onClick={onSaveRetentionPolicy}
                  sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
                >
                  {retentionSaving ? 'Saving...' : 'Save Policy'}
                </Button>
                <Button
                  id="btn-preview-retention"
                  variant="outlined"
                  disabled={retentionRunning}
                  onClick={onPreviewRetention}
                  sx={ACTION_BUTTON_SX}
                >
                  Preview
                </Button>
                <Button
                  id="btn-run-retention-now"
                  variant="contained"
                  color="warning"
                  disabled={retentionRunning}
                  onClick={onRunRetentionCleanup}
                  sx={{ ...ACTION_BUTTON_SX, fontWeight: 700 }}
                >
                  {retentionRunning ? 'Running...' : 'Run Cleanup Now'}
                </Button>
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

        <Grid item xs={12}>
          <Card id="card-audit-log" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
            <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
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
                      flexShrink: 0,
                    }}
                  >
                    <HistoryIcon sx={{ fontSize: 20 }} />
                  </Box>
                  <Box>
                    <Typography variant="h6" sx={CARD_TITLE_SX}>
                      Change Audit Log
                    </Typography>
                    <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                      Unified SQLite WAL configuration modification history (diff view)
                    </Typography>
                  </Box>
                </Box>

                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
                  {AUDIT_FILTERS.map((f) => {
                    const isActive = auditFilter === f.key;
                    return (
                      <Chip
                        key={f.key}
                        id={`chip-audit-filter-${f.key}`}
                        size="small"
                        label={f.label}
                        clickable
                        color={isActive ? 'primary' : 'default'}
                        variant={isActive ? 'filled' : 'outlined'}
                        onClick={() => setAuditFilter(f.key)}
                        sx={{ fontWeight: 600 }}
                      />
                    );
                  })}
                </Box>
              </Box>

              {filteredLogs.length === 0 ? (
                <Typography id="audit-log-empty" variant="body2" sx={{ color: 'text.secondary', fontSize: '0.85rem' }}>
                  No configuration changes recorded for this filter.
                </Typography>
              ) : (
                <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.25, maxHeight: 420, overflowY: 'auto' }}>
                  {filteredLogs.slice(0, 30).map((log) => {
                    const diffs = formatAuditDiff(log.old_values, log.new_values);
                    const category = getAuditCategory(log);
                    return (
                      <Box
                        key={log.id}
                        data-testid="audit-log-entry"
                        sx={{
                          p: 1.25,
                          borderRadius: '0 6px 6px 0',
                          backgroundColor: 'action.hover',
                          fontSize: '0.75rem',
                          borderLeft: '3px solid',
                          borderLeftColor: sneatTokens.primary.main,
                        }}
                      >
                        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 0.5 }}>
                          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                            <Typography variant="caption" sx={{ fontWeight: 700, color: 'primary.main' }}>
                              {log.user || 'system'}
                            </Typography>
                            <Chip
                              size="small"
                              label={category.toUpperCase()}
                              sx={{ height: 18, fontSize: '0.65rem', fontWeight: 700 }}
                            />
                          </Box>
                          <Typography variant="caption" sx={{ color: 'text.secondary', fontSize: '0.7rem' }}>
                            {formatTimestamp(log.timestamp)}
                          </Typography>
                        </Box>
                        <Typography variant="caption" sx={{ color: 'text.primary', display: 'block', lineHeight: 1.5 }}>
                          {diffs.length > 0 ? diffs.map((d) => d.text).join(' · ') : 'No value changes'}
                        </Typography>
                      </Box>
                    );
                  })}
                </Box>
              )}
            </CardContent>
          </Card>
        </Grid>
      </Grid>
    </Box>
  );
}
