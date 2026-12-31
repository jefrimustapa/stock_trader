import React from 'react';
import {
  Box,
  Typography,
  TextField,
  Button,
  Chip,
  Card,
  CardContent,
  Switch,
  FormControlLabel,
  Checkbox,
  Divider,
} from '@mui/material';
import VpnKeyIcon from '@mui/icons-material/VpnKey';
import NotificationsActiveIcon from '@mui/icons-material/NotificationsActive';
import SendIcon from '@mui/icons-material/Send';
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
  telegramTokenInput,
  setTelegramTokenInput,
  telegramChatIdInput,
  setTelegramChatIdInput,
  telegramSaving,
  telegramTesting,
  onToggleTelegramEnabled,
  onToggleTelegramNotifyEntry,
  onToggleTelegramNotifyExit,
  onSaveTelegramSettings,
  onClearTelegramToken,
  onTestTelegram,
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

      <Card id="card-telegram-alerts" sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 2.5 }}>
        <CardContent sx={{ p: { xs: 2, sm: 2.5 } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, mb: 1.5 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
              <Box
                sx={{
                  width: 36,
                  height: 36,
                  borderRadius: '8px',
                  backgroundColor: sneatTokens.info.soft,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: sneatTokens.info.main,
                  flexShrink: 0,
                }}
              >
                <NotificationsActiveIcon sx={{ fontSize: 20 }} />
              </Box>
              <Box>
                <Typography variant="h6" sx={CARD_TITLE_SX}>
                  Telegram Trade Alerts
                </Typography>
                <Typography variant="caption" sx={{ ...HELPER_LABEL_SX, color: 'text.secondary', display: 'block' }}>
                  Real-time Entry and Exit order notifications via Telegram Bot API
                </Typography>
              </Box>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap' }}>
              <FormControlLabel
                sx={{ mr: 0.5 }}
                control={
                  <Switch
                    id="switch-telegram-enabled"
                    checked={Boolean(config.telegram_enabled)}
                    disabled={telegramSaving}
                    onChange={onToggleTelegramEnabled}
                    inputProps={{ 'data-testid': 'telegram-enabled-switch' }}
                  />
                }
                label={
                  <Typography variant="caption" sx={{ fontWeight: 700 }}>
                    {config.telegram_enabled ? 'ON' : 'OFF'}
                  </Typography>
                }
              />
              <Chip
                size="small"
                data-testid="telegram-status-chip"
                color={config.telegram_configured && config.telegram_chat_id ? 'success' : 'default'}
                variant="outlined"
                label={
                  config.telegram_configured
                    ? `Configured (${config.telegram_token_masked || '••••'})`
                    : 'Not configured'
                }
                sx={{ fontWeight: 700, height: 24 }}
              />
            </Box>
          </Box>

          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            <TextField
              id="inputTelegramBotToken"
              name="telegram_bot_token"
              type="password"
              fullWidth
              size="small"
              label="Bot Token"
              placeholder={config.telegram_configured ? 'Enter a new bot token to replace existing...' : 'Enter Telegram bot token (from @BotFather)...'}
              value={telegramTokenInput}
              onChange={(e) => setTelegramTokenInput(e.target.value)}
              inputProps={{ 'data-testid': 'telegram-token-input', autoComplete: 'off' }}
              helperText="Stored server-side and masked. Never returned in full."
              FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
            />

            <TextField
              id="inputTelegramChatId"
              name="telegram_chat_id"
              type="text"
              fullWidth
              size="small"
              label="Chat ID"
              placeholder="e.g. 123456789 or -1001234567890"
              value={telegramChatIdInput}
              onChange={(e) => setTelegramChatIdInput(e.target.value)}
              inputProps={{ 'data-testid': 'telegram-chat-id-input', autoComplete: 'off' }}
              helperText="Numeric user/group/channel ID or @username."
              FormHelperTextProps={{ sx: HELPER_LABEL_SX }}
            />

            <Divider />

            <Box>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, mb: 0.5 }}>
                Notification Types
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2 }}>
                <FormControlLabel
                  control={
                    <Checkbox
                      id="checkbox-telegram-notify-entry"
                      checked={config.telegram_notify_entry !== false}
                      disabled={telegramSaving}
                      onChange={onToggleTelegramNotifyEntry}
                      inputProps={{ 'data-testid': 'telegram-notify-entry-checkbox' }}
                    />
                  }
                  label="Entry (order details inside message)"
                />
                <FormControlLabel
                  control={
                    <Checkbox
                      id="checkbox-telegram-notify-exit"
                      checked={config.telegram_notify_exit !== false}
                      disabled={telegramSaving}
                      onChange={onToggleTelegramNotifyExit}
                      inputProps={{ 'data-testid': 'telegram-notify-exit-checkbox' }}
                    />
                  }
                  label="Exit (SL, TP, trailing & exit reason inside message)"
                />
              </Box>
            </Box>
          </Box>

          <Box sx={{ display: 'flex', gap: 1.25, mt: 1.75, flexWrap: 'wrap' }}>
            <Button
              size="small"
              variant="contained"
              disabled={telegramSaving || (!telegramTokenInput.trim() && telegramChatIdInput.trim() === String(config.telegram_chat_id || '').trim())}
              data-testid="telegram-save-button"
              onClick={onSaveTelegramSettings}
            >
              {telegramSaving ? 'Saving...' : 'Save Telegram'}
            </Button>
            <Button
              size="small"
              variant="outlined"
              startIcon={<SendIcon fontSize="small" />}
              disabled={telegramTesting || telegramSaving || !config.telegram_configured || !config.telegram_chat_id}
              data-testid="telegram-test-button"
              onClick={onTestTelegram}
            >
              {telegramTesting ? 'Sending...' : 'Send Test'}
            </Button>
            <Button
              size="small"
              variant="outlined"
              color="error"
              disabled={telegramSaving || !config.telegram_configured}
              data-testid="telegram-clear-button"
              onClick={onClearTelegramToken}
            >
              Clear Token
            </Button>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
