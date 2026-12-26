import React from 'react';
import {
  Box,
  Typography,
  TextField,
  Button,
  Chip,
  Card,
  CardContent,
} from '@mui/material';
import VpnKeyIcon from '@mui/icons-material/VpnKey';
import { sneatTokens } from '../../theme';
import { OpendControlPanel } from '../OpendControlPanel';
import { CARD_TITLE_SX, HELPER_LABEL_SX } from './settingsUtils';

export function GatewayApiTab({
  statusData,
  onRefresh,
  config,
  finnhubKeyInput,
  setFinnhubKeyInput,
  finnhubSaving,
  onSaveFinnhubKey,
  onClearFinnhubKey,
}) {
  return (
    <Box id="tab-panel-opend" sx={{ display: 'flex', flexDirection: 'column', gap: 2.5, mt: 0.5 }}>
      <OpendControlPanel statusData={statusData} onRefresh={onRefresh} />

      <Card id="card-finnhub-api-key" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
        <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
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
                <VpnKeyIcon sx={{ fontSize: 20 }} />
              </Box>
              <Box>
                <Typography variant="h6" sx={CARD_TITLE_SX}>
                  Finnhub News API Key
                </Typography>
                <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                  External news feed integration for Bridge &amp; L1 Nawwar
                </Typography>
              </Box>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
              <Chip
                size="small"
                variant="outlined"
                label="Immediate"
                sx={{ fontWeight: 600, height: 24, fontSize: '0.72rem' }}
              />
              <Chip
                size="small"
                data-testid="finnhub-status-chip"
                color={config.finnhub_configured ? 'success' : 'default'}
                variant="outlined"
                label={config.finnhub_configured ? `Configured (${config.finnhub_key_masked || '••••'})` : 'Not configured'}
                sx={{ fontWeight: 700, height: 24 }}
              />
            </Box>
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
              onClick={onSaveFinnhubKey}
            >
              {finnhubSaving ? 'Saving...' : 'Save Key'}
            </Button>
            <Button
              size="small"
              variant="outlined"
              color="error"
              disabled={finnhubSaving || !config.finnhub_configured}
              data-testid="finnhub-clear-button"
              onClick={onClearFinnhubKey}
            >
              Clear Key
            </Button>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
