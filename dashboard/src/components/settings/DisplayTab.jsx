import React from 'react';
import {
  Box,
  Typography,
  Grid,
  Button,
  Chip,
  CircularProgress,
  Divider,
  Card,
  CardContent,
} from '@mui/material';
import SaveIcon from '@mui/icons-material/Save';
import ViewListIcon from '@mui/icons-material/ViewList';
import { sneatTokens } from '../../theme';
import {
  CARD_TITLE_SX,
  SUBHEADER_SX,
  HELPER_LABEL_SX,
  ACTION_BUTTON_SX,
  PRESET_GROUP_SX,
  PRESET_CHIP_SX,
} from './settingsUtils';

export function DisplayTab({
  config,
  setConfig,
  dirtyDiffs = [],
  saving,
  onSaveDisplay,
}) {
  const isDirty = dirtyDiffs.length > 0;
  const currentValue = Number(config.agent_orders_per_page || 10);

  return (
    <Box id="tab-panel-display" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
      <Grid container spacing={2.5}>
        <Grid item xs={12} md={8}>
          <Card sx={{ borderRadius: 2.5, border: '1px solid', borderColor: isDirty ? 'warning.main' : 'divider' }}>
            <CardContent sx={{ p: { xs: 2, sm: 3 } }}>
              <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, mb: 2 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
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
                    <ViewListIcon sx={{ fontSize: 22 }} />
                  </Box>
                  <Box>
                    <Typography variant="h6" sx={CARD_TITLE_SX}>
                      Agent Activity Table Pagination
                    </Typography>
                    <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                      Default row count for the order transaction table on the Agent Team Activity page.
                    </Typography>
                  </Box>
                </Box>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
                  {isDirty && (
                    <Chip size="small" color="warning" label="Unsaved" sx={{ fontWeight: 700, height: 24 }} />
                  )}
                  <Chip
                    size="small"
                    variant="outlined"
                    label="Immediate"
                    sx={{ fontWeight: 600, height: 24, fontSize: '0.72rem' }}
                  />
                </Box>
              </Box>

              <Divider sx={{ my: 2 }} />

              <Typography variant="subtitle2" sx={{ ...SUBHEADER_SX, mb: 1.5 }}>
                Entries Per Page:
              </Typography>

              <Box sx={{ ...PRESET_GROUP_SX, mb: 3 }}>
                {[5, 10, 25, 50].map((pageSize) => {
                  const isSelected = currentValue === pageSize;
                  return (
                    <Chip
                      key={pageSize}
                      id={`chip-orders-page-${pageSize}`}
                      label={`${pageSize} entries / page`}
                      clickable
                      onClick={() => setConfig((prev) => ({ ...prev, agent_orders_per_page: pageSize }))}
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

              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1.5, pt: 1, borderTop: '1px solid', borderColor: 'divider' }}>
                <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary' }}>
                  Current value: <strong id="displayAgentOrdersPerPage">{currentValue}</strong> rows per page
                  {isDirty ? ` (${dirtyDiffs.map((d) => `${d.from} → ${d.to}`).join(', ')})` : ''}
                </Typography>

                <Button
                  id="btnSaveAgentDisplayConfig"
                  variant="contained"
                  color="primary"
                  startIcon={saving ? <CircularProgress size={16} color="inherit" /> : <SaveIcon />}
                  disabled={saving || !isDirty}
                  onClick={onSaveDisplay}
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
          <Card sx={{ borderRadius: 2.5, border: '1px solid', borderColor: 'divider' }}>
            <CardContent sx={{ p: 2.5 }}>
              <Typography variant="subtitle1" sx={{ ...CARD_TITLE_SX, mb: 1 }}>
                Display Guidance
              </Typography>
              <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', lineHeight: 1.6 }}>
                Synced to <code>screener_config.sqlite</code> as the default row count on <strong>L1 → L4: Agent Team Activity</strong>.
              </Typography>
              <Typography variant="body2" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', lineHeight: 1.6, mt: 1.25 }}>
                Database storage cleanup and audit history have moved to the <strong>Data &amp; Audit</strong> tab.
              </Typography>
            </CardContent>
          </Card>
        </Grid>
      </Grid>
    </Box>
  );
}
