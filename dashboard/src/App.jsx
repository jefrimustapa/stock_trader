import React, { useState, useEffect, useCallback } from 'react';
import { ThemeProvider, CssBaseline, Box, CircularProgress, Typography, Alert, Button } from '@mui/material';
import { getTheme } from './theme';
import { apiFetch } from './utils/apiFetch';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Layout } from './components/Layout';
import { OverviewPage } from './pages/OverviewPage';
import { OpendPage } from './pages/OpendPage';
import { FunnelPage } from './pages/FunnelPage';
import { WatchlistPage } from './pages/WatchlistPage';
import { L0Page } from './pages/L0Page';
import { SettingsPage } from './pages/SettingsPage';
import { QuotaPage } from './pages/QuotaPage';
import { AgentsPage } from './pages/AgentsPage';
import { PortfolioPage } from './pages/PortfolioPage';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { LogsPage } from './pages/LogsPage';
import { DocumentationPage } from './pages/DocumentationPage';
import { NewsPage } from './pages/NewsPage';
import { RetrospectivePage } from './pages/RetrospectivePage';
import { BacktestPage } from './pages/BacktestPage';

const VALID_PAGES = ['overview', 'portfolio', 'analytics', 'retrospective', 'backtest', 'l0', 'agents', 'news', 'opend', 'funnel', 'watchlist', 'settings', 'quota', 'logs', 'docs'];

export const THEME_STORAGE_KEY = 'stock_trader_theme_mode';

export function resolveThemeMode(stored) {
  return stored === 'light' || stored === 'dark' ? stored : 'dark';
}

export function applyThemeClass(mode) {
  if (typeof document === 'undefined' || !document.documentElement) return;
  const resolved = resolveThemeMode(mode);
  document.documentElement.classList.remove('dark', 'light');
  document.documentElement.classList.add(resolved);
  document.documentElement.dataset.theme = resolved;
}

export function App() {
  const [mode, setMode] = useState(() => {
    const stored = typeof localStorage !== 'undefined' ? localStorage.getItem(THEME_STORAGE_KEY) : null;
    return resolveThemeMode(stored);
  });

  useEffect(() => {
    applyThemeClass(mode);
  }, [mode]);

  const getPageFromHash = () => {
    if (typeof window === 'undefined') return 'overview';
    const cleanHash = (window.location.hash || '').replace(/^#\/?/, '').trim().toLowerCase();
    if (cleanHash === 'opend' || cleanHash.startsWith('opend')) {
      if (typeof window !== 'undefined') {
        window.location.hash = '#/settings?tab=opend';
      }
      return 'settings';
    }
    const pageOnly = cleanHash.split('?')[0];
    if (pageOnly === 'funnel' || pageOnly === 'watchlist') {
      return 'l0';
    }
    return VALID_PAGES.includes(pageOnly) ? pageOnly : 'overview';
  };

  const [currentPage, setCurrentPage] = useState(getPageFromHash);
  const [statusData, setStatusData] = useState(null);
  const [dataPayload, setDataPayload] = useState(null);
  const [portfolioData, setPortfolioData] = useState(null);
  const [screenerConfig, setScreenerConfig] = useState(null);
  const [configLoading, setConfigLoading] = useState(true);
  const [configError, setConfigError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [togglingMode, setTogglingMode] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);

  const handleToggleTradingMode = async (targetMode) => {
    const modeArg = typeof targetMode === 'string' ? targetMode.trim().toUpperCase() : null;
    const current = String(statusData?.trading_mode || screenerConfig?.trading_mode || 'DAY').toUpperCase();
    const nextMode = (modeArg === 'DAY' || modeArg === 'SWING') ? modeArg : (current === 'SWING' ? 'DAY' : 'SWING');
    setTogglingMode(true);
    try {
      const res = await apiFetch('/api/trading-mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: nextMode })
      });
      if (res.ok) {
        await fetchDashboardData();
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new Event('screener-config-updated'));
        }
      }
    } catch (e) {
      console.error('Failed to toggle trading mode:', e);
    } finally {
      setTogglingMode(false);
    }
  };

  const toggleMode = () => {
    const nextMode = mode === 'dark' ? 'light' : 'dark';
    setMode(nextMode);
    applyThemeClass(nextMode);
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(THEME_STORAGE_KEY, nextMode);
    }
  };

  const navigateTo = (pageId, tab) => {
    if (pageId === 'opend') {
      setCurrentPage('settings');
      if (typeof window !== 'undefined') {
        window.location.hash = '#/settings?tab=opend';
      }
      return;
    }
    let pageOnly = pageId ? pageId.split('?')[0] : 'overview';
    if (pageOnly === 'funnel' || pageOnly === 'watchlist') {
      pageOnly = 'l0';
    }
    if (VALID_PAGES.includes(pageOnly)) {
      setCurrentPage(pageOnly);
      if (typeof window !== 'undefined') {
        const hasQuery = pageId && pageId.includes('?');
        window.location.hash = hasQuery ? `#/${pageId}` : (tab ? `#/${pageOnly}?tab=${tab}` : `#/${pageOnly}`);
      }
    }
  };

  useEffect(() => {
    const handleHashChange = () => {
      const page = getPageFromHash();
      setCurrentPage(page);
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('hashchange', handleHashChange);
      return () => window.removeEventListener('hashchange', handleHashChange);
    }
  }, []);

  const theme = getTheme(mode);

  const fetchDashboardData = useCallback(async () => {
    try {
      const handleErr = (e) => {
        if (e?.isAuthExpired) setSessionExpired(true);
        return { ok: false, err: e };
      };
      const [statusRes, dataRes, configRes, portfolioRes] = await Promise.all([
        apiFetch('/api/status').catch(handleErr),
        apiFetch('/api/data').catch(handleErr),
        apiFetch('/api/screener/config').catch(handleErr),
        apiFetch('/api/portfolio').catch(handleErr),
      ]);

      if (statusRes.ok) {
        const sJson = await statusRes.json();
        setStatusData(sJson);
      }
      if (dataRes.ok) {
        const dJson = await dataRes.json();
        setDataPayload(dJson);
      }
      if (portfolioRes.ok) {
        const pJson = await portfolioRes.json();
        setPortfolioData(pJson);
      }
      if (configRes.ok) {
        const cJson = await configRes.json();
        if (cJson.config) {
          setScreenerConfig(cJson.config);
          setConfigError(false);
        }
      } else if (configRes.status >= 400 || configRes.err) {
        setConfigError(true);
      }
    } catch (err) {
      console.warn('[Dashboard] Data fetch error:', err);
    } finally {
      setLoading(false);
      setConfigLoading(false);
    }
  }, []);

  useEffect(() => {
    const handleSessionExpired = () => setSessionExpired(true);
    const handleSessionRecovered = () => setSessionExpired(false);
    if (typeof window !== 'undefined') {
      window.addEventListener('auth-session-expired', handleSessionExpired);
      window.addEventListener('auth-session-recovered', handleSessionRecovered);
      return () => {
        window.removeEventListener('auth-session-expired', handleSessionExpired);
        window.removeEventListener('auth-session-recovered', handleSessionRecovered);
      };
    }
  }, []);

  useEffect(() => {
    if (sessionExpired) return undefined;
    fetchDashboardData();
    const interval = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      fetchDashboardData();
    }, 5000);
    return () => clearInterval(interval);
  }, [fetchDashboardData, sessionExpired]);

  useEffect(() => {
    const handleConfigUpdate = () => {
      fetchDashboardData();
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('screener-config-updated', handleConfigUpdate);
      return () => window.removeEventListener('screener-config-updated', handleConfigUpdate);
    }
  }, [fetchDashboardData]);

  const user = statusData?.user || dataPayload?.user || 'jefri';

  const renderCurrentPage = () => {
    switch (currentPage) {
      case 'portfolio':
        return <PortfolioPage onNavigate={navigateTo} screenerConfig={screenerConfig} />;
      case 'analytics':
        return <AnalyticsPage />;
      case 'retrospective':
        return <RetrospectivePage />;
      case 'backtest':
        return (
          <BacktestPage
            statusData={statusData}
            screenerConfig={screenerConfig}
            portfolioData={portfolioData}
          />
        );
      case 'agents':
        return <AgentsPage screenerConfig={screenerConfig} onNavigate={navigateTo} />;
      case 'news':
        return <NewsPage />;
      case 'opend':
        return <OpendPage statusData={statusData} onRefresh={fetchDashboardData} />;
      case 'l0':
      case 'funnel':
      case 'watchlist':
        return (
          <L0Page
            dataPayload={dataPayload}
            screenerConfig={screenerConfig}
            configLoading={configLoading}
            configError={configError}
            onRefresh={fetchDashboardData}
          />
        );
      case 'settings':
        return (
          <SettingsPage
            statusData={statusData}
            screenerConfig={screenerConfig}
            onRefresh={fetchDashboardData}
            onToggleTradingMode={handleToggleTradingMode}
            isTogglingTradingMode={togglingMode}
          />
        );
      case 'quota':
        return (
          <QuotaPage
            onNavigate={navigateTo}
            tradingMode={statusData?.trading_mode || screenerConfig?.trading_mode || 'DAY'}
          />
        );
      case 'logs':
        return <LogsPage />;
      case 'docs':
        return <DocumentationPage />;
      case 'overview':
      default:
        return (
          <OverviewPage
            statusData={statusData}
            dataPayload={dataPayload}
            portfolioData={portfolioData}
            onNavigate={navigateTo}
          />
        );
    }
  };

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <ErrorBoundary>
        <Layout
          currentPage={currentPage}
          onNavigate={navigateTo}
          currentMode={mode}
          onToggleMode={toggleMode}
          user={user}
          statusData={statusData}
          onToggleTradingMode={handleToggleTradingMode}
          isTogglingTradingMode={togglingMode}
        >
          {sessionExpired && (
            <Alert
              severity="warning"
              sx={{ mb: 2.5 }}
              action={
                <Button
                  color="inherit"
                  size="small"
                  variant="outlined"
                  onClick={() => window.location.reload()}
                >
                  Sign in / Reload
                </Button>
              }
            >
              Your SSO session has expired. Please reload to sign in again.
            </Alert>
          )}
          {loading && !statusData ? (
            <Box
              sx={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                py: 10,
              }}
            >
              <CircularProgress size={40} color="primary" />
              <Typography variant="body2" sx={{ mt: 2, color: 'text.secondary' }}>
                Loading dashboard metrics...
              </Typography>
            </Box>
          ) : (
            renderCurrentPage()
          )}
        </Layout>
      </ErrorBoundary>
    </ThemeProvider>
  );
}
