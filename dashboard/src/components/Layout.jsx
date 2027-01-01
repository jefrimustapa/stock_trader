import React, { useState } from 'react';
import {
  Box,
  Typography,
  Chip,
  IconButton,
  Drawer,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  ListSubheader,
  Container,
  Paper,
  Divider,
  Button,
  useTheme,
  Tooltip,
} from '@mui/material';
import MenuIcon from '@mui/icons-material/Menu';
import DashboardIcon from '@mui/icons-material/Dashboard';
import TuneIcon from '@mui/icons-material/Tune';
import FilterAltIcon from '@mui/icons-material/FilterAlt';
import ViewListIcon from '@mui/icons-material/ViewList';
import DarkModeOutlinedIcon from '@mui/icons-material/DarkModeOutlined';
import LightModeOutlinedIcon from '@mui/icons-material/LightModeOutlined';
import LogoutIcon from '@mui/icons-material/Logout';
import ShowChartIcon from '@mui/icons-material/ShowChart';
import SecurityIcon from '@mui/icons-material/Security';
import SettingsIcon from '@mui/icons-material/Settings';
import QueryStatsIcon from '@mui/icons-material/QueryStats';
import PsychologyIcon from '@mui/icons-material/Psychology';
import AccountBalanceWalletIcon from '@mui/icons-material/AccountBalanceWallet';
import TerminalIcon from '@mui/icons-material/Terminal';
import { formatDualDateTime } from '../utils/timeFormat';
import MenuBookIcon from '@mui/icons-material/MenuBook';
import NewspaperIcon from '@mui/icons-material/Newspaper';
import AssessmentIcon from '@mui/icons-material/Assessment';
import ScienceIcon from '@mui/icons-material/Science';
import { getMoomooTokens } from '../theme';
import { isOpendConnectedStatus } from './KpiCards';

const SIDEBAR_WIDTH = 260;

export const navGroups = [
  { label: 'Trading', ids: ['overview', 'portfolio', 'analytics', 'retrospective'] },
  { label: 'Strategy & Research', ids: ['l0', 'agents', 'news', 'backtest'] },
  { label: 'System', ids: ['quota', 'settings', 'logs', 'docs'] },
];

export const navItems = [
  { id: 'overview', label: 'Overview & Metrics', shortLabel: 'Overview', subtitle: 'KPI & System Status', icon: <DashboardIcon sx={{ fontSize: 20 }} /> },
  { id: 'portfolio', label: 'Portfolio Holdings', shortLabel: 'Portfolio', subtitle: 'Buy Price & Current', icon: <AccountBalanceWalletIcon sx={{ fontSize: 20 }} /> },
  { id: 'analytics', label: 'P/L Analytics', shortLabel: 'Analytics', subtitle: 'Realized, Charts & Ledger', icon: <ShowChartIcon sx={{ fontSize: 20 }} /> },
  { id: 'retrospective', label: 'Retrospective', shortLabel: 'Retro', subtitle: 'Gross vs Net & Fee Drag', icon: <AssessmentIcon sx={{ fontSize: 20 }} /> },
  { id: 'backtest', label: 'Backtest Replay', shortLabel: 'Backtest', subtitle: 'Read-Only Simulation', icon: <ScienceIcon sx={{ fontSize: 20 }} /> },
  { id: 'l0', label: 'L0: Screening & Watchlist', shortLabel: 'L0 Screener', subtitle: 'Funnel & Watchlist', icon: <FilterAltIcon sx={{ fontSize: 20 }} /> },
  { id: 'agents', label: 'L1–L4: Agent Team Activity', shortLabel: 'L1–L4 Agents', subtitle: 'Pipeline & Paper Trading', icon: <PsychologyIcon sx={{ fontSize: 20 }} /> },
  { id: 'news', label: 'News Explorer', shortLabel: 'News', subtitle: 'Multi-Source Search', icon: <NewspaperIcon sx={{ fontSize: 20 }} /> },
  { id: 'quota', label: 'K-Line Quota', shortLabel: 'Quota', subtitle: '30-Day History & Expiry', icon: <QueryStatsIcon sx={{ fontSize: 20 }} /> },
  { id: 'settings', label: 'Settings & Gateway', shortLabel: 'Settings', subtitle: 'L0, Capital & OpenD', icon: <SettingsIcon sx={{ fontSize: 20 }} /> },
  { id: 'logs', label: 'Container Logs', shortLabel: 'Logs', subtitle: 'Multi-Service Log Viewer', icon: <TerminalIcon sx={{ fontSize: 20 }} /> },
  { id: 'docs', label: 'Documentation', shortLabel: 'Docs', subtitle: 'Rules, Pipeline & Exit Guide', icon: <MenuBookIcon sx={{ fontSize: 20 }} /> },
];

export function Layout({
  currentPage = 'overview',
  onNavigate,
  currentMode,
  onToggleMode,
  user,
  statusData,
  onToggleTradingMode,
  isTogglingTradingMode = false,
  children,
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const theme = useTheme();
  const tokens = getMoomooTokens(theme.palette.mode);

  const handleDrawerToggle = () => {
    setMobileOpen(!mobileOpen);
  };

  const handleItemClick = (id) => {
    if (onNavigate) {
      onNavigate(id);
    }
    setMobileOpen(false);
  };

  const opendStatus = statusData?.bridge?.opend_status || statusData?.bridge?.status || 'UNKNOWN';

  const getStatusChip = (st) => {
    const s = String(st).toUpperCase();
    if (isOpendConnectedStatus(s)) {
      return {
        label: 'CONNECTED',
        color: 'success',
        bg: tokens.success.soft,
        text: tokens.success.main,
      };
    }
    if (s.includes('OTP') || s.includes('LOGIN')) {
      return {
        label: s,
        color: 'warning',
        bg: tokens.warning.soft,
        text: tokens.warning.main,
      };
    }
    if (s.includes('ERROR') || s.includes('UNREACHABLE') || s.includes('FAIL')) {
      return {
        label: s,
        color: 'error',
        bg: tokens.error.soft,
        text: tokens.error.main,
      };
    }
    return {
      label: s,
      color: 'default',
      bg: tokens.secondary.soft,
      text: tokens.secondary.main,
    };
  };

  const statusChip = getStatusChip(opendStatus);

  const marketStatus = statusData?.market_status || statusData?.bridge?.market_status || null;
  const marketStatusStyles = {
    regular: {
      bgcolor: tokens.success.soft,
      color: tokens.success.main,
      borderColor: tokens.success.main,
    },
    extended: {
      bgcolor: tokens.warning.soft,
      color: tokens.warning.main,
      borderColor: tokens.warning.main,
    },
    waiting: {
      bgcolor: tokens.info.soft,
      color: tokens.info.main,
      borderColor: tokens.info.main,
    },
    closed: {
      bgcolor: tokens.secondary.soft,
      color: tokens.secondary.main,
      borderColor: tokens.secondary.main,
    },
    unavailable: {
      bgcolor: tokens.secondary.soft,
      color: tokens.secondary.main,
      borderColor: tokens.secondary.main,
    },
  };
  const marketPillStyle = marketStatusStyles[marketStatus?.category] || marketStatusStyles.unavailable;
  const marketLabel = marketStatus?.label || 'Unavailable';
  const marketPillTooltip = `Moomoo US Market State: ${marketStatus?.raw_state || 'UNAVAILABLE'}${
    marketStatus?.updated_at
      ? ` • Updated: ${formatDualDateTime(marketStatus.updated_at, { includeSeconds: true, naiveTimezone: 'UTC', fallback: String(marketStatus.updated_at) })}`
      : ''
  }`;

  const activeItem =
    navItems.find((n) => n.id === currentPage) ||
    (currentPage === 'funnel' || currentPage === 'watchlist'
      ? navItems.find((n) => n.id === 'l0')
      : null) ||
    navItems[0];

  const drawerContent = (
    <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
      {/* Brand Header */}
      <Box sx={{ p: 2, display: 'flex', alignItems: 'center', gap: 1.5 }}>
        <Box
          sx={{
            width: 38,
            height: 38,
            borderRadius: '8px',
            backgroundColor: tokens.primary.main,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: '#FFFFFF',
            boxShadow: '0 2px 6px 0 rgba(255, 107, 0, 0.35)',
          }}
        >
          <ShowChartIcon sx={{ fontSize: 22 }} />
        </Box>
        <Box>
          <Typography variant="h6" sx={{ fontWeight: 700, lineHeight: 1.2 }}>
            Stock Trader
          </Typography>
          <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 500 }}>
            US Equity Automation
          </Typography>
        </Box>
      </Box>

      <Divider />

      {/* Nav List (Grouped into 3 Sections) */}
      <Box sx={{ px: 1.25, py: 1, flex: 1, overflowY: 'auto' }}>
        {navGroups.map((group, groupIdx) => {
          const groupItems = group.ids
            .map((id) => navItems.find((item) => item.id === id))
            .filter(Boolean);
          return (
            <List
              key={group.label}
              disablePadding
              sx={{ mt: groupIdx === 0 ? 0 : 1 }}
              subheader={
                <ListSubheader
                  disableSticky
                  sx={{
                    px: 1.4,
                    py: 0.25,
                    lineHeight: 1.5,
                    fontSize: '0.65rem',
                    fontWeight: 700,
                    letterSpacing: '0.06em',
                    textTransform: 'uppercase',
                    color: 'text.secondary',
                    backgroundColor: 'transparent',
                  }}
                >
                  {group.label}
                </ListSubheader>
              }
            >
              {groupItems.map((item) => {
                const isActive =
                  currentPage === item.id ||
                  (item.id === 'l0' && (currentPage === 'funnel' || currentPage === 'watchlist'));
                return (
                  <ListItem key={item.id} disablePadding sx={{ mb: 0.2 }}>
                    <ListItemButton
                      id={`nav-item-${item.id}`}
                      onClick={() => handleItemClick(item.id)}
                      sx={{
                        borderRadius: '8px',
                        py: 0.65,
                        px: 1.4,
                        backgroundColor: isActive ? tokens.primary.soft : 'transparent',
                        color: isActive ? tokens.primary.main : 'text.primary',
                        '&:hover': {
                          backgroundColor: isActive ? tokens.primary.soft : 'action.hover',
                        },
                      }}
                    >
                      <ListItemIcon
                        sx={{
                          minWidth: 32,
                          color: isActive ? tokens.primary.main : 'text.secondary',
                        }}
                      >
                        {item.icon}
                      </ListItemIcon>
                      <ListItemText
                        primary={item.label}
                        secondary={item.subtitle}
                        primaryTypographyProps={{
                          fontSize: '0.82rem',
                          fontWeight: isActive ? 600 : 500,
                          lineHeight: 1.25,
                          noWrap: true,
                        }}
                        secondaryTypographyProps={{
                          fontSize: '0.68rem',
                          lineHeight: 1.2,
                          color: isActive ? tokens.primary.main : 'text.secondary',
                          noWrap: true,
                        }}
                      />
                    </ListItemButton>
                  </ListItem>
                );
              })}
            </List>
          );
        })}
      </Box>
    </Box>
  );

  return (
    <Box sx={{ display: 'flex', minHeight: '100vh', backgroundColor: 'background.default' }}>
      {/* Responsive Navigation Sidebars */}
      <Box
        component="nav"
        sx={{ width: { md: SIDEBAR_WIDTH }, flexShrink: { md: 0 } }}
        aria-label="main navigation"
      >
        {/* Mobile temporary drawer */}
        <Drawer
          variant="temporary"
          open={mobileOpen}
          onClose={handleDrawerToggle}
          ModalProps={{ keepMounted: true }}
          sx={{
            display: { xs: 'block', md: 'none' },
            '& .MuiDrawer-paper': {
              boxSizing: 'border-box',
              width: SIDEBAR_WIDTH,
              backgroundColor: 'background.paper',
            },
          }}
        >
          {drawerContent}
        </Drawer>

        {/* Desktop permanent drawer */}
        <Drawer
          variant="permanent"
          sx={{
            display: { xs: 'none', md: 'block' },
            '& .MuiDrawer-paper': {
              boxSizing: 'border-box',
              width: SIDEBAR_WIDTH,
              borderRight: `1px solid ${theme.palette.divider}`,
              backgroundColor: 'background.paper',
            },
          }}
          open
        >
          {drawerContent}
        </Drawer>
      </Box>

      {/* Main Content Area */}
      <Box sx={{ flex: 1, flexGrow: 1, display: 'flex', flexDirection: 'column', minWidth: 0, overflowX: 'hidden' }}>
        {/* Top Header / AppBar */}
        <Paper
          elevation={0}
          sx={{
            py: 1,
            px: { xs: 1.5, sm: 2.5 },
            display: 'flex',
            flexWrap: { xs: 'wrap', lg: 'nowrap' },
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 1,
            borderBottom: `1px solid ${theme.palette.divider}`,
            position: 'sticky',
            top: 0,
            zIndex: 1100,
            borderRadius: 0,
            backdropFilter: 'blur(8px)',
            backgroundColor: 'var(--mm-bg-topbar)',
          }}
        >
          {/* Brand / Page Title */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: { xs: 1, sm: 1.5 }, minWidth: 0, flexGrow: 1, order: 1 }}>
            <IconButton
              onClick={handleDrawerToggle}
              size="small"
              id="btn-mobile-menu"
              sx={{
                display: { md: 'none' },
                minWidth: { xs: 44, sm: 'auto' },
                minHeight: { xs: 44, sm: 'auto' },
                mr: { xs: 0, sm: 1 },
              }}
              aria-label="open menu"
            >
              <MenuIcon />
            </IconButton>
            <Tooltip title={`US Stock Control & Trading Dashboard • ${activeItem.label}`} arrow>
              <Typography
                variant="subtitle1"
                noWrap
                sx={{
                  fontWeight: 600,
                  display: { xs: 'none', sm: 'block' },
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  minWidth: 0,
                }}
              >
                US Stock Control &bull; {activeItem.label}
              </Typography>
            </Tooltip>
            <Typography
              variant="subtitle2"
              noWrap
              sx={{
                fontWeight: 700,
                display: { xs: 'block', sm: 'none' },
                fontSize: '0.95rem',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {activeItem.shortLabel || activeItem.label}
            </Typography>
          </Box>

          {/* System Status Strip (Row 2 on narrow/medium viewports, inline on lg+) */}
          <Box
            id="header-status-strip"
            sx={{
              display: 'flex',
              alignItems: 'center',
              flexWrap: { xs: 'nowrap', sm: 'wrap', lg: 'nowrap' },
              gap: { xs: 0.75, sm: 1 },
              order: { xs: 3, sm: 3, lg: 2 },
              width: { xs: '100%', sm: '100%', lg: 'auto' },
              minWidth: 0,
              overflowX: { xs: 'auto', sm: 'visible' },
              whiteSpace: { xs: 'nowrap', sm: 'normal' },
              pt: { xs: 0.75, lg: 0 },
              mt: { xs: 0.25, lg: 0 },
              borderTop: { xs: `1px solid ${theme.palette.divider}`, lg: 'none' },
              flexShrink: { xs: 0, sm: 1 },
            }}
          >
            {/* Trading Mode Badge (Read-Only Status, HOM-351 Rev 5) */}
            <Chip
              size="small"
              id="chip-trading-mode"
              clickable={false}
              label={
                <>
                  <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>
                    {String(statusData?.trading_mode || statusData?.bridge?.trading_mode || 'DAY').toUpperCase() === 'SWING'
                      ? 'MODE: SWING (MULTI-DAY)'
                      : 'MODE: DAY (INTRADAY)'}
                  </Box>
                  <Box component="span" sx={{ display: { xs: 'inline', sm: 'none' } }}>
                    {String(statusData?.trading_mode || statusData?.bridge?.trading_mode || 'DAY').toUpperCase() === 'SWING'
                      ? 'MODE: SWING'
                      : 'MODE: DAY'}
                  </Box>
                </>
              }
                sx={{
                backgroundColor: String(statusData?.trading_mode || statusData?.bridge?.trading_mode || 'DAY').toUpperCase() === 'SWING'
                  ? tokens.primary.soft
                  : tokens.info.soft,
                color: String(statusData?.trading_mode || statusData?.bridge?.trading_mode || 'DAY').toUpperCase() === 'SWING'
                  ? tokens.primary.main
                  : tokens.info.main,
                fontWeight: 700,
                fontSize: { xs: '0.68rem', sm: '0.75rem' },
                height: { xs: 24, sm: 26 },
                cursor: 'default',
                userSelect: 'none',
                '& .MuiChip-label': { px: { xs: 0.8, sm: 1.2 } },
              }}
            />

            {/* Moomoo US Market Status Pill */}
            <Tooltip title={marketPillTooltip}>
              <Chip
                size="small"
                id="chip-moomoo-market-status"
                variant="outlined"
                icon={
                  <Box
                    component="span"
                    sx={{
                      width: 7,
                      height: 7,
                      borderRadius: '50%',
                      bgcolor: marketPillStyle.color,
                      display: 'inline-block',
                      ml: { xs: '6px !important', sm: '8px !important' },
                    }}
                  />
                }
                label={
                  <>
                    <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>
                      {`US Market: ${marketLabel}`}
                    </Box>
                    <Box component="span" sx={{ display: { xs: 'inline', sm: 'none' } }}>
                      {`US: ${marketLabel}`}
                    </Box>
                  </>
                }
                sx={{
                  backgroundColor: marketPillStyle.bgcolor,
                  color: marketPillStyle.color,
                  borderColor: marketPillStyle.borderColor,
                  fontWeight: 700,
                  fontSize: { xs: '0.68rem', sm: '0.75rem' },
                  height: { xs: 24, sm: 26 },
                  cursor: 'default',
                  userSelect: 'none',
                  '& .MuiChip-label': { px: { xs: 0.8, sm: 1.2 } },
                }}
              />
            </Tooltip>

            {/* OpenD Status Chip */}
            <Chip
              size="small"
              id="chip-opend-status"
              label={`OpenD: ${statusChip.label}`}
              sx={{
                backgroundColor: statusChip.bg,
                color: statusChip.text,
                fontWeight: 700,
                fontSize: { xs: '0.68rem', sm: '0.75rem' },
                height: { xs: 24, sm: 26 },
                '& .MuiChip-label': { px: { xs: 0.8, sm: 1.2 } },
              }}
            />

            {/* User Chip */}
            {user && (
              <Chip
                size="small"
                id="chip-user-info"
                label={typeof user === 'string' ? user : (user.username || user.email || 'User')}
                sx={{
                  backgroundColor: tokens.primary.soft,
                  color: tokens.primary.main,
                  fontWeight: 600,
                  fontSize: '0.75rem',
                  display: { xs: 'none', sm: 'inline-flex' },
                }}
              />
            )}
          </Box>

          {/* Right Action Controls (Theme Toggle & Logout) */}
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: { xs: 1, sm: 1 },
              order: { xs: 2, lg: 3 },
              ml: { xs: 0.5, sm: 1 },
              flexShrink: 0,
            }}
          >
            {/* Dark/Light Mode Switch */}
            <Tooltip title={currentMode === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode'}>
              <IconButton
                onClick={onToggleMode}
                size="small"
                color="inherit"
                id="btn-theme-toggle"
                sx={{
                  minWidth: { xs: 44, sm: 'auto' },
                  minHeight: { xs: 44, sm: 'auto' },
                  p: { xs: 1, sm: 1 },
                }}
              >
                {currentMode === 'dark' ? (
                  <LightModeOutlinedIcon sx={{ fontSize: { xs: 18, sm: 20 }, color: tokens.primary.main }} />
                ) : (
                  <DarkModeOutlinedIcon sx={{ fontSize: { xs: 18, sm: 20 }, color: 'text.secondary' }} />
                )}
              </IconButton>
            </Tooltip>

            {/* Logout Button */}
            <Button
              id="btn-logout"
              variant="outlined"
              size="small"
              color="secondary"
              href="/logout"
              aria-label="Sign Out"
              sx={{
                borderRadius: '8px',
                borderColor: theme.palette.divider,
                fontSize: '0.75rem',
                minWidth: { xs: 44, sm: 'auto' },
                minHeight: { xs: 44, sm: 'auto' },
                px: { xs: 1, sm: 1.5 },
                py: { xs: 0.5, sm: 0.5 },
              }}
            >
              <LogoutIcon sx={{ fontSize: 16 }} />
              <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' }, ml: 0.5, fontWeight: 600 }}>
                Sign Out
              </Box>
            </Button>
          </Box>
        </Paper>

        {/* Page Container */}
        <Container maxWidth="xl" sx={{ py: { xs: 2, sm: 3 }, px: { xs: 1.5, sm: 3 }, flexGrow: 1, minWidth: 0 }}>
          {children}
        </Container>
      </Box>
    </Box>
  );
}
